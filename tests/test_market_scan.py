"""Daily look through US companies. Synthetic data; no provider is contacted."""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import text

from apps.api.services import advice, claude_client, growth_screen, launch_providers, market_scan
from apps.api.services import portfolio_alerts as alerts
from tests.claude_fake import FakeClaude, reply
from tests.test_advice import PAGE, answer, history, review
from tests.test_ideas import frames, sec
from tests.test_launch_v1 import provider, setup  # noqa: F401
from tests.test_portfolio_alerts import set_goal

GROWTH = growth_screen.DEFAULTS
FLAT = [100.0] * 250
RISING = [50 + i * 0.4 for i in range(250)]
TURNED = [100.0] * 200 + [90.0] * 30 + [130.0] * 20


def test_trend_signals():
    assert market_scan.trend(FLAT)["signal"] == "NONE"
    assert market_scan.trend(RISING)["signal"] == "UPTREND"
    assert market_scan.trend(TURNED)["signal"] == "NEW_UPTREND"
    high = [50 + i * 0.4 for i in range(190)] + [140.0] * 5 + [128.0] * 50 + [141.0] * 5
    assert market_scan.trend(high)["signal"] == "NEW_HIGH"
    assert market_scan.trend(RISING[::-1])["signal"] == "NONE"
    assert market_scan.trend(FLAT[:200]) is None  # a new listing has no 200-day history
    facts = market_scan.trend([100.0] * 249 + [90.0])
    assert facts["below_year_high_pct"] == 10 and facts["six_month_change_pct"] == -10


def company(symbol, growth=30):
    keys = ("annual_growth_pct", "previous_growth_pct", "quarter_growth_pct")
    return {"symbol": symbol, "revenue": D(10**9), **{k: D(growth) for k in keys}}


def test_choice_needs_a_new_trend_or_strong_growth():
    trends = {
        "NEW": {"signal": "NEW_UPTREND"}, "HIGH": {"signal": "NEW_HIGH"},
        "FAST": {"signal": "UPTREND"}, "SLOW": {"signal": "UPTREND"},
        "FLAT": {"signal": "NONE"}, "SEEN": {"signal": "NEW_HIGH"}, "YOUNG": None,
    }  # fmt: skip
    rows = [company(s, 6 if s == "SLOW" else 30) for s in trends] + [company("NOPRICE")]
    fresh, lasting = market_scan.choose(rows, trends, GROWTH, {"SEEN"})
    assert [r["symbol"] for r in fresh] == ["NEW", "HIGH"]
    assert [r["symbol"] for r in lasting] == ["FAST"]


def test_scan_covers_listed_companies_only(monkeypatch):
    data, listed = {}, {"exchanges": ["NYSE"], "sic": "3674", "stateOfIncorporation": "DE"}
    for cik in (1, 2, 3):
        for key, value in frames(cik).items():
            data.setdefault(key, {}).update(value)
    profiles = {1: {**listed, "tickers": ["ZZA"]}, 2: {**listed, "tickers": ["ZZB"], "sic": "6022"}}
    inner = sec(data, profiles)
    table = {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [[1, "A", "ZZA", "NYSE"], [2, "B", "ZZB", "Nasdaq"], [3, "C", "ZZC", "OTC"]],
    }
    asked = []

    def handler(request):
        if request.url.host == "www.sec.gov":
            return httpx.Response(200, json=table)
        return inner.handler(request)

    def closes(symbols):
        asked.extend(symbols)
        return {s: TURNED for s in symbols}

    monkeypatch.setattr(launch_providers, "get_closes", closes)
    monkeypatch.setattr(launch_providers, "get_history", history)
    out = market_scan.scan(GROWTH, (), date(2026, 12, 23), httpx.MockTransport(handler))
    assert asked == ["VOO", "QQQ", "ZZA", "ZZB"]
    assert [r["symbol"] for r in out["rows"]] == ["ZZA"]  # ZZB is a bank
    assert out["rows"][0]["trend"]["signal"] == "NEW_UPTREND"
    assert (out["companies_listed"], out["companies_passed"], out["new_trends"]) == (2, 2, 2)


def test_failed_price_request_leaves_its_symbols_out(monkeypatch):
    def closes(symbols):
        if "S0" in symbols:
            raise launch_providers.InstrumentUnavailable("synthetic")
        return {s: FLAT for s in symbols}

    monkeypatch.setattr(launch_providers, "get_closes", closes)
    assert set(market_scan.daily_closes([f"S{i}" for i in range(25)])) == {
        f"S{i}" for i in range(20, 25)
    }


@pytest.mark.parametrize(
    ("now", "close"),
    [
        ("2026-12-23T21:31", "2026-12-23"),  # Wednesday, just after the close
        ("2026-12-23T21:29", "2026-12-22"),
        ("2026-12-27T12:00", "2026-12-25"),  # Sunday
        ("2026-12-28T14:00", "2026-12-25"),  # Monday morning
    ],
)
def test_last_close(now, close):
    at = datetime.fromisoformat(now).replace(tzinfo=timezone.utc)
    assert advice.last_close(at).date().isoformat() == close


def scanned(*symbols):
    rows = [
        {
            **{k: v if isinstance(v, str) else str(v) for k, v in company(s).items()},
            "trend": market_scan.trend(TURNED),
        }
        for s in symbols
    ]
    return {
        "companies_listed": 9, "companies_checked": 8, "companies_passed": 7, "prices_found": 6,
        "new_trends": 5, "rows": rows, "indexes": dict.fromkeys(("VOO", "QQQ"), {"signal": "NONE"}),
    }  # fmt: skip


@pytest.mark.postgres
def test_scan_is_reviewed_once_a_day_and_announced(db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    skips = []
    monkeypatch.setattr(launch_providers, "get_history", history)
    monkeypatch.setattr(claude_client, "ready", lambda: True)
    monkeypatch.setattr(
        market_scan, "scan", lambda growth, skip: skips.append(skip) or scanned("ZZA", "ZZB")
    )
    items = [
        review("VOO", horizon="LONG_TERM"),
        review("ZZA", horizon="LONG_TERM", role="GROWTH"),
        review("ZZB", horizon="TREND", role="GROWTH", sources=["https://invented.example"]),
    ]
    fake = FakeClaude(reply(data=answer(*items), pages=[PAGE])).install(monkeypatch)
    begun, now = [], datetime.now(timezone.utc)

    def due():
        return advice.scan_if_due(db_session, hid, now, begun.append)

    db_session.execute(text("DELETE FROM wealth_goals"))
    assert not due()  # notifications are off
    alerts.set_notifications(db_session, True, "UTC")
    assert not due()  # no goal
    set_goal(db_session, hid)
    assert due() and not due() and len(begun) == 1

    advice.run(db_session, begun[0])
    done = advice.view(db_session, hid, "SCAN", "")["review"]
    verdicts = {r["symbol"]: r["verdict"] for r in done["result"]["reviews"]}
    # No page was read for ZZB, so it is not a recommendation.
    assert verdicts == {"VOO": "RECOMMEND", "ZZA": "RECOMMEND", "ZZB": "WATCH"}
    shown = json.loads(fake.sent[0]["prompt"])
    assert shown["scan"]["companies_checked"] == 8 and "Nasdaq-100" in shown["owner"]["focus"]
    assert {c["symbol"] for c in shown["candidates"]} == {"VOO", "QQQ", "ZZA", "ZZB"}
    assert "horizon" in str(fake.sent[0]["arguments"])
    assert skips == [set()] and advice._recently_scanned(db_session, hid) == {"ZZA", "ZZB"}

    sent = []
    noon = now.replace(hour=12)
    noon += timedelta(days=noon < now)

    def notify(at):
        return alerts.notify(db_session, hid, at, lambda *m: sent.append(m))

    assert "opportunity" in notify(noon)
    assert "ZZA" not in str(sent)
    assert "opportunity" not in notify(noon + timedelta(hours=1))
    assert alerts._new_ideas(db_session, hid, now + timedelta(days=4)) == []
