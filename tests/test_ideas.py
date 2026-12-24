"""Rebalancing arithmetic, growth screen rules, and the AI boundary for Fosun data."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text

from apps.api.services import fosun_sync, growth_screen, rebalance
from apps.api.services import launch_investment as svc
from apps.api.services.valuation import (
    RecommendationUnavailable,
    ai_portfolio_context,
    ai_restricted,
    load_valuation,
)
from tests.test_fosun import Gateway, holding, read
from tests.test_launch_v1 import provider, setup  # noqa: F401

CRITERIA = {
    "min_revenue_musd": D(500),
    "min_annual_growth_pct": D(15),
    "min_quarter_growth_pct": D(10),
    "require_profit": True,
}


def test_split_sells_only_the_excess_and_conserves_money():
    current = {"a": D(700), "b": D(200)}
    out = rebalance.split(current, {"a": D(50), "b": D(50)}, D(1000), D(50), D(5))
    assert out["sells"] == {"a": D("200.00")}
    assert out["buys"] == {"b": D("200.00")}
    assert out["months"] == 8  # 700 is half of 1,400, so 400 more at 50 a month
    assert set(out["out_of_range"]) == {"a", "b"}


def test_split_leaves_small_drift_and_existing_cash_alone():
    out = rebalance.split({"a": D(540), "b": D(460)}, {"a": D(50), "b": D(50)}, D(1000), D(1), D(5))
    assert out == {"sells": {}, "buys": {}, "months": None, "out_of_range": []}
    # Below target because of idle cash: new money or the Owner's cash, never a sale.
    out = rebalance.split({"a": D(100)}, {"a": D(100)}, D(1000), D(0), D(5))
    assert out["sells"] == {} and out["out_of_range"] == ["a"] and out["months"] is None
    empty = rebalance.split({}, {"a": D(100)}, D(0), D(10), D(5))
    assert empty["out_of_range"] == []


def test_holding_without_a_target_is_never_sold():
    current = {"a": D(600), "x": D(300)}
    out = rebalance.split(current, {"a": D(50), "b": D(50)}, D(1000), D(10), D(5))
    assert set(out["sells"]) == {"a"} and set(out["buys"]) == {"b"}


def test_periods_wait_for_filings():
    assert growth_screen.periods(date(2026, 12, 23)) == (2025, (2026, 3))
    assert growth_screen.periods(date(2027, 1, 15)) == (2025, (2026, 3))
    assert growth_screen.periods(date(2027, 3, 1)) == (2025, (2026, 4))
    assert growth_screen.periods(date(2027, 4, 10)) == (2026, (2026, 4))
    assert growth_screen.periods(date(2027, 5, 25)) == (2026, (2027, 1))


def row(cik, val, end):
    return {"cik": cik, "entityName": f"Synthetic {cik}", "val": val, "end": end}


def frames(cik=1, revenue=(900, 700, 500), quarter=(300, 200), income=90, cash=100, **ends):
    m = 1_000_000
    concept = "Revenues"
    values = {
        (concept, "CY2025"): (revenue[0] * m, "2025-12-31"),
        (concept, "CY2024"): (revenue[1] * m, ends.get("previous_end", "2024-12-31")),
        (concept, "CY2023"): (revenue[2] * m, "2023-12-31"),
        (concept, "CY2026Q3"): (quarter[0] * m, "2026-09-30"),
        (concept, "CY2025Q3"): (quarter[1] * m, "2025-09-30"),
        ("NetIncomeLoss", "CY2025"): (income * m, "2025-12-31"),
        ("NetCashProvidedByUsedInOperatingActivities", "CY2025"): (cash * m, "2025-12-31"),
        ("WeightedAverageNumberOfDilutedSharesOutstanding", "CY2026Q3"): (10 * m, "2026-09-30"),
    }
    return {k: {cik: row(cik, *v)} for k, v in values.items()}


def passes(data, **criteria):
    return growth_screen.select(data, 2025, (2026, 3), {**CRITERIA, **criteria})[0]


def test_growth_rules():
    found = passes(frames())
    assert len(found) == 1
    assert found[0]["annual_growth_pct"].quantize(D("0.01")) == D("28.57")
    assert found[0]["slowest_growth_pct"] == found[0]["annual_growth_pct"]
    assert passes(frames(revenue=(400, 300, 200))) == []  # too small
    assert passes(frames(revenue=(900, 850, 500))) == []  # one slow year
    assert passes(frames(quarter=(205, 200))) == []  # slowing now
    assert passes(frames(cash=-1)) == []
    assert passes(frames(income=-5)) == []
    assert len(passes(frames(income=-5), require_profit=False)) == 1
    # A filing in the wrong unit must not look like a margin of zero.
    assert passes(frames(income=0.0001))[0]["net_margin_pct"] is None
    # A changed fiscal year would compare periods of different length.
    assert passes(frames(previous_end="2024-06-30")) == []
    missing = frames()
    del missing[("Revenues", "CY2025Q3")]
    assert passes(missing) == []  # unknown is not a pass


def history(**changes):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    base = {
        "currency": "USD",
        "price": D(90),
        "as_of": now,
        "first": now - timedelta(days=364),
        "closes": [60, 120, None, 60, 90],
        "splits": [],
    }
    return {**base, **changes}


def test_price_facts_drop_what_cannot_be_trusted():
    company = {"shares": {"val": D(10), "end": "2026-09-30"}, "revenue": D(300)}
    facts = growth_screen.price_facts(history(), company)
    assert facts["year_change_pct"] == 50 and facts["largest_fall_pct"] == 50
    assert facts["price_to_sales"] == 3
    split = history(splits=[datetime(2026, 11, 1, tzinfo=timezone.utc)])
    assert "price_to_sales" not in growth_screen.price_facts(split, company)
    recent = history(first=datetime(2026, 9, 1, tzinfo=timezone.utc))
    assert growth_screen.price_facts(recent, company)["year_change_pct"] is None
    assert growth_screen.price_facts(history(currency="CAD"), company) == {}


def sec(data, profiles, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        path = request.url.path
        if "/frames/" in path:
            _, concept, _, period = path.removesuffix(".json").rsplit("/", 3)
            rows = data.get((concept, period))
            return httpx.Response(200, json={"data": list(rows.values())}) if rows else (
                httpx.Response(404 if "Q" in period else 200, json={"data": []})
            )
        return httpx.Response(200, json=profiles[int(path[-15:-5])])

    return httpx.MockTransport(handler)


def test_fetch_filters_listings_and_sends_no_personal_data(monkeypatch):
    data = {}
    for cik in range(1, 6):
        for key, value in frames(cik).items():
            data.setdefault(key, {}).update(value)
    listed = {"exchanges": ["NYSE"], "sic": "3674", "stateOfIncorporation": "DE"}
    profiles = {
        1: {**listed, "tickers": ["ZZA"]},
        2: {**listed, "tickers": ["ZZB-P"]},  # preferred shares only
        3: {**listed, "tickers": ["ZZC"], "sic": "6022"},  # bank
        4: {**listed, "tickers": ["ZZD"], "exchanges": ["OTC"]},
        5: {**listed, "tickers": ["ZZE"], "stateOfIncorporation": "E9"},
    }
    monkeypatch.setattr(growth_screen.launch_providers, "get_history", lambda _: history())
    monkeypatch.delenv("COMPOUNDOS_SEC_CONTACT", raising=False)
    seen = []
    out = growth_screen.fetch(CRITERIA, date(2026, 12, 23), sec(data, profiles, seen))
    assert [r["symbol"] for r in out["rows"]] == ["ZZA", "ZZE"]
    assert "price_to_sales" in out["rows"][0] and "price_to_sales" not in out["rows"][1]
    assert out["companies_passed"] == 5
    assert {r.headers["User-Agent"] for r in seen} == {"CompoundOS/0.2 personal-analysis"}
    assert {r.url.host for r in seen} == {"data.sec.gov"}


def test_sec_outage_is_reported_not_shown_as_no_matches():
    down = httpx.MockTransport(lambda _: httpx.Response(503))
    with pytest.raises(growth_screen.ScreenUnavailable):
        growth_screen.fetch(CRITERIA, date(2026, 12, 23), down)


@pytest.mark.postgres
def test_screen_history_is_kept(api_client, db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    path = "/api/wealth/growth-screen"
    assert api_client.get(path).json() == {"exploration_limit_pct": None, "screen": None}
    assert api_client.post(path, json={"min_revenue_musd": "1"}).status_code == 422
    result = {"companies_checked": 1, "companies_passed": 0, "fiscal_year": 2025, "rows": []}
    saved = growth_screen.run(db_session, hid, CRITERIA, lambda _: result)
    assert saved["criteria"]["min_revenue_musd"] == "500"
    assert api_client.get(path).json()["screen"]["id"] == saved["id"]
    with pytest.raises(Exception, match="GROWTH_SCREEN_IMMUTABLE"):
        with db_session.begin_nested():
            db_session.execute(text("DELETE FROM growth_screens"))


def connect(session, hid, monkeypatch, *rows):
    """Fosun holdings that the synthetic market data provider can identify."""
    monkeypatch.setitem(fosun_sync.VENUES, "US", {"TEST"})
    result = fosun_sync.sync(session, hid, lambda: read(Gateway(list(rows))))
    assert result["status"] == "CURRENT"
    svc.refresh_data(session, hid)


@pytest.mark.postgres
def test_verified_fosun_holding_allows_rebalancing(  # noqa: F811
    api_client,
    db_session,
    setup,  # noqa: F811
    monkeypatch,
):
    hid, _, _, _ = setup
    target = svc.configuration(db_session, hid)["settings"]["targets"][0]
    symbol = db_session.execute(
        text("SELECT symbol FROM assets WHERE id=:i"), {"i": target["asset_id"]}
    ).scalar()
    settings = dict(svc.configuration(db_session, hid)["settings"])
    rows = holding(symbol, quantity="4000"), holding("BRK.B", quantity="1")
    connect(db_session, hid, monkeypatch, *rows)
    # More than one account now exists, so the plan names the one new money goes to.
    manual = db_session.execute(
        text("SELECT id FROM accounts WHERE provider IS DISTINCT FROM 'fosun'")
    ).scalar()
    svc.configure(db_session, hid, {**settings, "funding_account_id": str(manual)})
    assert load_valuation(db_session, hid).status == "COMPLETE"
    held = db_session.execute(
        text(
            "SELECT p.asset_id::text FROM positions p JOIN assets a ON a.id=p.asset_id "
            "WHERE p.source='fosun' AND p.is_latest AND a.symbol=:s"
        ),
        {"s": symbol},
    ).scalar()
    assert held == target["asset_id"]  # the same asset as the target, not a duplicate

    response = api_client.get("/api/wealth/rebalance")
    assert response.status_code == 200, response.text
    out = response.json()
    rows = {r["symbol"]: r for r in out["rows"]}
    assert out["status"] == "OUT_OF_RANGE" and D(rows[symbol]["sell"]) > 0
    assert rows["BRK.B"]["target_pct"] is None and rows["BRK.B"]["sell"] == "0"
    assert any("BRK.B" in w for w in out["warnings"])
    sold = sum(D(r["sell"]) for r in out["rows"])
    assert 0 <= sold - sum(D(r["buy"]) for r in out["rows"]) <= D("0.01")
    count = text("SELECT count(*) FROM contribution_candidates")
    assert db_session.execute(count).scalar() == 0
    assert api_client.get("/api/wealth/rebalance?band=0").status_code == 422


@pytest.mark.postgres
def test_mismatched_listing_stays_unverified(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    # The provider answers with an exchange that is not a US one.
    fosun_sync.sync(db_session, hid, lambda: read(Gateway([holding("ZZA")])))
    assert load_valuation(db_session, hid).status == "DEGRADED"
    with pytest.raises(RecommendationUnavailable):
        rebalance.rebalance(db_session, hid)


@pytest.mark.postgres
def test_verified_fosun_data_still_never_reaches_ai(  # noqa: F811
    api_client,
    db_session,
    setup,  # noqa: F811
    monkeypatch,
):
    hid, _, _, _ = setup
    before = svc.make_candidate(db_session, hid)
    svc.preview_committee(db_session, hid, UUID(before["id"]))
    assert not ai_restricted(db_session, hid)
    connect(db_session, hid, monkeypatch, holding("ZZA"))
    assert load_valuation(db_session, hid).recommendation_ready
    assert ai_restricted(db_session, hid)
    context = ai_portfolio_context(db_session, hid)
    assert context["recommendation_ready"] is False and "ZZA" not in str(context)
    with pytest.raises(RecommendationUnavailable, match="AI review is off"):
        svc.preview_committee(db_session, hid, UUID(before["id"]))
    # A preview made before Fosun was connected must not be sent afterwards.
    sent = api_client.post(
        f"/api/investment/candidates/{before['id']}/committee",
        json={"confirmation": True, "content_hash": before["content_hash"]},
    )
    assert sent.status_code == 409 and "AI review is off" in sent.text


@pytest.mark.postgres
def test_ai_research_and_guardian_evidence_are_refused(db_session, setup, monkeypatch):  # noqa: F811
    from apps.api.services import evidence_builder
    from apps.api.services.committee_orchestration import create_committee_session

    hid, _, _, _ = setup
    connect(db_session, hid, monkeypatch, holding("ZZA"))
    called = []
    monkeypatch.setattr(
        evidence_builder, "_guardian_evidence", lambda *a: called.append(a) or []
    )
    session = create_committee_session(db_session, hid, "Synthetic", "Synthetic question")
    items = evidence_builder.build_evidence_packet(db_session, hid, session)
    assert called == [] and "ZZA" not in str([i.structured_facts for i in items])
    assert any(i.source_type == evidence_builder.SOURCE_POLICY for i in items)
    monkeypatch.setattr(svc, "require_research_target", lambda *_: {})
    with pytest.raises(RecommendationUnavailable, match="AI review is off"):
        svc.research_review_context(db_session, session.id)
