"""Search, recommendations and Claude reviews. Synthetic data; no provider is contacted."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text

from apps.api.services import (
    advice,
    claude_client,
    growth_screen,
    instrument_search,
    launch_providers,
)
from apps.api.services.claude_client import ClaudeUnavailable
from apps.api.services.instrument_resolver import InstrumentUnavailable
from tests.claude_fake import FakeClaude, reply
from tests.test_fosun import holding
from tests.test_ideas import connect
from tests.test_launch_v1 import provider, setup  # noqa: F401

PAGE = ("https://example.com/fund", "Fund page")


def review(symbol, verdict="RECOMMEND", **changes):
    return {
        "symbol": symbol,
        "verdict": verdict,
        "role": "CORE",
        "reasons": ["覆盖面广", "费用低"],
        "risks": ["可能大跌"],
        "change_mind": "费用上涨",
        "confidence": "MEDIUM",
        "sources": [PAGE[0]],
        **changes,
    }


def answer(*reviews):
    return {"reviews": list(reviews), "summary": "总结"}


def sent(*symbols):
    return {"task": "RECOMMENDATIONS", "candidates": [{"symbol": s} for s in symbols]}


def history(symbol="VT", currency="USD"):
    now = datetime(2026, 12, 22, 21, tzinfo=timezone.utc)
    days = [now - timedelta(days=364 - i) for i in range(365)]
    return {
        "name": "Synthetic " + symbol,
        "currency": currency,
        "price": D("110"),
        "as_of": now,
        "first": days[0],
        "times": [int(d.timestamp()) for d in days],
        "closes": [100.0] * 100 + [None] + [80.0] * 100 + [110.0] * 164,
        "splits": [],
    }


# ── Search ──────────────────────────────────────────────────────────────────


def east(code, market, kind="美股", name="名称"):
    return {"Code": code, "MktNum": market, "SecurityTypeName": kind, "Name": name}


def test_chinese_names_map_to_the_same_listing(monkeypatch):
    rows = [
        east("NVDA", "105"),
        east("BRK_B", "106"),
        east("00700", "116", "港股"),
        east("80700", "116", "港股"),  # RMB counter
        east("13005", "116", "港股"),  # warrant
        east("600519", "1", "沪A"),
        east("300750", "0", "深A"),
        east("510300", "1", "基金", "沪深300ETF"),
        east("000300", "1", "指数"),
        east("399300", "0", "指数"),
        east("BK1189", "90", "板块"),
        east("NVD", "185", "德股"),
    ]
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **_: httpx.Response(
            200, json={"QuotationCodeTable": {"Data": rows}}, request=httpx.Request("GET", url)
        ),
    )
    found = instrument_search.suggest(" 腾讯 ")
    assert [f["symbol"] for f in found] == [
        "NVDA", "BRK-B", "0700.HK", "600519.SS", "300750.SZ", "510300.SS",
    ]  # fmt: skip
    assert [f["type"] for f in found][-2:] == ["STOCK", "ETF"]


def test_pinyin_is_tried_when_nothing_else_matches(monkeypatch):
    rows = "^".join([
        "hk~00700~\\u817e\\u8baf~tx~GP", "hk~13005~w~w~QZ", "sh~000847~i~i~ZS",
        "us~brk.b.n~B~b~GP", "sh~513500~ETF~e~QDII-ETF", "broken",
    ])  # fmt: skip
    asked = []

    def get(url, params, **_):
        asked.append(params["q"])
        body = f'v_hint="{rows}";'
        return httpx.Response(200, text=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    quotes = []
    monkeypatch.setattr(
        launch_providers.YahooPublicProvider, "_get", lambda *a, **k: {"quotes": quotes}
    )
    found = instrument_search.suggest("Teng'xun")
    assert asked == ["tengxun"] and found[0]["name"] == "腾讯"
    assert [f["symbol"] for f in found] == ["0700.HK", "BRK-B", "513500.SS"]
    assert instrument_search.suggest("0700 x") == [] and len(asked) == 1


def test_latin_search_skips_what_cannot_be_held(monkeypatch):
    quotes = [
        {"symbol": "NVDA", "quoteType": "EQUITY", "longname": "NVIDIA", "exchDisp": "NASDAQ"},
        {"symbol": "NVDA=F", "quoteType": "FUTURE", "shortname": "future"},
        {"symbol": "NAMELESS", "quoteType": "EQUITY"},
    ]
    monkeypatch.setattr(
        launch_providers.YahooPublicProvider, "_get", lambda *a, **k: {"quotes": quotes}
    )
    assert instrument_search.suggest("nvid") == [
        {"symbol": "NVDA", "name": "NVIDIA", "exchange": "NASDAQ", "type": "STOCK"}
    ]
    assert instrument_search.suggest("  ") == []


def test_preview_search_uses_demo_instruments(monkeypatch):
    from apps.api.services import preview_providers
    from apps.api.services.preview_providers import DemoProvider

    monkeypatch.setattr(preview_providers, "require_preview", lambda: None)
    monkeypatch.setattr(launch_providers, "get_instrument_provider", DemoProvider)
    assert instrument_search.suggest("VTI")[0]["symbol"] == "VTI"


def test_search_outage_is_not_shown_as_no_matches(monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "get", down)
    for query in ("腾讯", "tencent"):
        with pytest.raises(InstrumentUnavailable):
            instrument_search.suggest(query)


# ── What Claude's answer must satisfy ───────────────────────────────────────


def test_invented_sources_and_thin_recommendations_are_removed(monkeypatch):
    reviews = answer(
        review("VT", sources=[PAGE[0], "https://invented.example"]),
        review("QQQ", reasons=["好", " "]),
        review("GLD", risks=[]),
    )
    fake = FakeClaude(reply(data=reviews, pages=[PAGE])).install(monkeypatch)
    result, model = advice.ask(sent("VT", "QQQ", "GLD"))
    first, second, third = result["reviews"]
    assert first["verdict"] == "RECOMMEND"
    assert first["sources"] == [{"url": PAGE[0], "title": PAGE[1]}]
    assert second["verdict"] == third["verdict"] == "WATCH"
    assert model == "claude-opus-test"
    # Data never appears among the arguments, which other programs can read.
    assert "VT" in fake.sent[0]["prompt"]
    assert not any('"VT"' in a for a in fake.sent[0]["arguments"])


@pytest.mark.parametrize(
    "data",
    [
        answer(),
        answer(review("TSLA")),
        answer(review("VT"), review("VT", "REJECT")),
        answer(review("VT", reasons=[])),
        {"summary": "no reviews"},
        {"reviews": ["text"], "summary": ""},
    ],
)
def test_unusable_answers_approve_nothing(data, monkeypatch):
    FakeClaude(reply(data=data)).install(monkeypatch)
    with pytest.raises(ClaudeUnavailable, match="incomplete"):
        advice.ask(sent("VT"))


# ── Whole flow ──────────────────────────────────────────────────────────────


@pytest.fixture
def connected(monkeypatch):
    monkeypatch.setattr(claude_client, "ready", lambda: True)
    monkeypatch.setattr(launch_providers, "get_history", history)
    monkeypatch.setattr(advice, "_start_thread", lambda rid: None)


def newest(session):
    return session.execute(
        text("SELECT id FROM claude_reviews ORDER BY created_at DESC LIMIT 1")
    ).scalar()


@pytest.mark.postgres
def test_nothing_starts_without_claude(api_client, setup):  # noqa: F811
    path = "/api/advice/review"
    shown = api_client.get(path + "?kind=RECOMMENDATIONS").json()
    assert shown == {"ready": False, "latest": None, "review": None, "changed": False, "old": False}
    response = api_client.post(path, json={"kind": "RECOMMENDATIONS"})
    assert response.status_code == 422 and "not connected" in response.json()["detail"]


@pytest.mark.postgres
def test_recommendation_review(api_client, db_session, setup, connected, monkeypatch):  # noqa: F811
    screened = {"rows": [{"symbol": "ZZG", "name": "Growth", "net_margin_pct": "20.00"}]}
    real_run = growth_screen.run
    monkeypatch.setattr(
        growth_screen,
        "run",
        lambda s, h, c: real_run(s, h, c, lambda _: {**screened, "companies_passed": 1}),
    )
    path = "/api/advice/review"
    body = {"kind": "RECOMMENDATIONS"}
    started = api_client.post(path, json=body)
    assert started.status_code == 202 and started.json()["status"] == "RUNNING"
    assert api_client.post(path, json=body).json()["id"] == started.json()["id"]

    data = answer(review("VT"), review("ZZG", "REJECT"))
    fake = FakeClaude(reply(data=data, pages=[PAGE])).install(monkeypatch)
    advice.run(db_session, newest(db_session))
    shown = api_client.get(path + "?kind=RECOMMENDATIONS").json()
    assert shown["latest"]["status"] == "DONE" and shown["review"]["result"]["summary"] == "总结"
    out = json.loads(fake.sent[0]["prompt"])
    assert out == shown["review"]["sent"]
    symbols = [c["symbol"] for c in out["candidates"]]
    assert {"VT", "2800.HK", "600519.SS", "ZZG"} <= set(symbols)
    assert out["candidates"][symbols.index("ZZG")]["filings"]["net_margin_pct"] == "20.00"
    assert out["candidates"][0]["year_change_pct"] == "10.0"
    assert out["candidates"][0]["largest_fall_pct"] == "20.0"
    # Percentages and years only.
    assert set(out["owner"]) == {
        "focus",
        "today",
        "years_to_goal",
        "planning_return_pct",
        "max_accepted_fall_pct",
        "max_exploratory_pct",
        "max_single_holding_pct",
    }

    # A later failure is shown, and the finished review stays.
    assert api_client.post(path, json=body).status_code == 202

    def broken(_):
        raise RuntimeError("secret detail")

    advice.run(db_session, newest(db_session), broken)
    shown = api_client.get(path + "?kind=RECOMMENDATIONS").json()
    assert shown["latest"]["error"] == "The review failed. Nothing was approved."
    assert shown["review"]["status"] == "DONE"
    for change in ("DELETE FROM claude_reviews", "UPDATE claude_reviews SET error='x'"):
        with pytest.raises(Exception, match="CLAUDE_REVIEW_IMMUTABLE"):
            with db_session.begin_nested():
                db_session.execute(text(change))


@pytest.mark.postgres
def test_interrupted_review_can_be_started_again(db_session, setup, connected):  # noqa: F811
    hid, *_ = setup
    db_session.execute(
        text(
            "INSERT INTO claude_reviews(id,household_id,kind,subject,created_at) VALUES"
            "(gen_random_uuid(),:h,'INSTRUMENT','VT',now()-interval '31 minutes')"
        ),
        {"h": hid},
    )
    old = advice.view(db_session, hid, "INSTRUMENT", "VT")["latest"]
    assert old["status"] == "FAILED" and "interrupted" in old["error"]
    assert advice.start(db_session, hid, "INSTRUMENT", "VT")["id"] != old["id"]


@pytest.mark.postgres
def test_single_instrument(api_client, db_session, setup, connected, monkeypatch):  # noqa: F811
    out = api_client.get("/api/advice/instrument?symbol=0700.hk").json()
    assert out["symbol"] == "0700.HK" and out["price"] == "110.00"
    assert out["points"][-1][0] == "2026-12-22" and 70 < len(out["points"]) < 76
    assert api_client.get("/api/advice/instrument?symbol=../x").status_code == 422
    body = {"kind": "INSTRUMENT", "subject": "0700.hk"}
    assert api_client.post("/api/advice/review", json=body).status_code == 202
    FakeClaude(reply(data=answer(review("0700.HK", "WATCH")))).install(monkeypatch)
    advice.run(db_session, newest(db_session))
    shown = api_client.get("/api/advice/review?kind=INSTRUMENT&subject=0700.HK").json()
    assert shown["review"]["result"]["reviews"][0]["verdict"] == "WATCH"


@pytest.mark.postgres
def test_rebalance_review_sends_shares_only(  # noqa: F811
    api_client,
    db_session,
    setup,  # noqa: F811
    connected,
    monkeypatch,
):
    hid, *_ = setup
    path = "/api/advice/review"
    assert api_client.get(path + "?kind=REBALANCE&subject=0").status_code == 422
    assert api_client.get(path + "?kind=REBALANCE&subject=x").status_code == 422
    body = {"kind": "REBALANCE", "subject": "5.0"}
    response = api_client.post(path, json=body)
    assert response.status_code == 202, response.text
    plan = {
        "verdict": "AGREE", "option": "A", "reasons": ["合理"], "risks": [],
        "confidence": "LOW", "sources": [], "summary": "可以",
    }  # fmt: skip
    fake = FakeClaude(reply(data=plan)).install(monkeypatch)
    advice.run(db_session, newest(db_session))
    shown = api_client.get(path + "?kind=REBALANCE&subject=5").json()
    assert shown["review"]["result"]["verdict"] == "AGREE" and shown["changed"] is False
    message = fake.sent[0]["prompt"]
    now = api_client.get("/api/wealth/rebalance").json()
    assert now["total_value"] not in message and "total_value" not in message
    assert all("value" not in row for row in json.loads(message)["rows"])

    # Fosun's terms: once its holdings are included, nothing is sent any more.
    assert api_client.post(path, json=body).status_code == 202
    connect(db_session, hid, monkeypatch, holding("BRK.B", quantity="1"))

    def never(_):
        raise AssertionError("sent to Claude")

    advice.run(db_session, newest(db_session), never)
    shown = api_client.get(path + "?kind=REBALANCE&subject=5").json()
    assert shown["latest"]["status"] == "FAILED" and "Fosun" in shown["latest"]["error"]
    assert shown["latest"]["sent"] is None
    assert api_client.post(path, json=body).status_code == 409
    assert UUID(shown["review"]["id"])


@pytest.mark.postgres
def test_daily_check(api_client, db_session, setup, connected, monkeypatch):  # noqa: F811
    hid, *_ = setup
    path = "/api/advice/review"
    today = datetime.now(timezone.utc).date()
    for wrong in ("", "x", (today - timedelta(days=5)).isoformat()):
        assert api_client.get(f"{path}?kind=DAILY&subject={wrong}").status_code == 422
    body = {"kind": "DAILY", "subject": today.isoformat()}
    assert api_client.post(path, json=body).status_code == 202
    data = {
        "verdict": "LOOK", "summary": "一切正常", "sources": [PAGE[0], "https://invented.example"],
        "points": [{"title": "价格", "detail": "上涨", "action": "不用处理"}],
    }  # fmt: skip
    fake = FakeClaude(reply(data=data, pages=[PAGE])).install(monkeypatch)
    advice.run(db_session, newest(db_session))
    shown = api_client.get(f"{path}?kind=DAILY&subject={today}").json()
    assert shown["latest"]["error"] is None
    assert shown["review"]["result"]["sources"] == [{"url": PAGE[0], "title": PAGE[1]}]
    out = json.loads(fake.sent[0]["prompt"])
    assert out["holdings"] and all(
        set(r) == {"symbol", "weight_pct", "target_pct", "prices"} for r in out["holdings"]
    )
    # Percentages only: no totals anywhere.
    total = api_client.get("/api/wealth/overview").json()["total_value"]
    assert total and total not in fake.sent[0]["prompt"]
    assert "value" not in fake.sent[0]["prompt"].replace("\"values", "")

    connect(db_session, hid, monkeypatch, holding("BRK.B", quantity="1"))
    assert api_client.post(path, json=body).status_code == 409


def test_daily_check_needs_a_reason_to_worry(monkeypatch):
    data = {"verdict": "ACT", "summary": "x", "sources": [], "points": []}
    FakeClaude(reply(data=data)).install(monkeypatch)
    with pytest.raises(ClaudeUnavailable, match="incomplete"):
        advice.ask({"task": "DAILY"})
