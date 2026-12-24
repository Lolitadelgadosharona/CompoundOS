"""Alerts on Owner-set limits, checks that cannot run, and local notifications."""

import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from apps.api.services import notification_service as ns
from apps.api.services import portfolio_alerts as alerts
from tests.test_fosun import Gateway, holding, read
from tests.test_launch_v1 import provider, setup  # noqa: F401
from tests.test_wealth_goals import GOAL, add_snapshot

NOW = datetime.now(timezone.utc)
# The next noon: data written during a test must not lie in the future of that moment.
NOON = (NOW + timedelta(hours=12)).replace(hour=12, minute=0, second=0, microsecond=0)


def hold(session, hid, *rows):
    from apps.api.services import fosun_sync

    assert fosun_sync.sync(session, hid, lambda: read(Gateway(list(rows))))["status"] == "CURRENT"


def current(session, hid, now=None):
    return alerts.overview(session, hid, now=now)["alerts"]


def kinds(result):
    return {a["kind"] for a in result["active"]}


def set_goal(session, hid, **changes):
    values = {**GOAL, **changes}
    session.execute(
        text(
            "INSERT INTO wealth_goals(id,household_id,target_amount,currency,target_date,"
            "monthly_contribution,planning_return_pct,max_drawdown_pct) VALUES(:id,:h,"
            ":target_amount,:currency,:target_date,:monthly_contribution,"
            ":planning_return_pct,:max_drawdown_pct)"
        ),
        {"id": uuid4(), "h": hid, **values},
    )
    session.commit()


@pytest.mark.postgres
def test_empty_household_reports_every_check_as_not_run(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    result = current(db_session, hid)
    assert result["active"] == []
    assert {n["kind"] for n in result["not_checked"]} == {
        "fall",
        "concentration",
        "drift",
        "drawdown",
        "goal",
    }


@pytest.mark.postgres
def test_concentration_uses_the_published_limit(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup  # the synthetic policy allows 60%
    hold(db_session, hid, holding("ZZA", quantity="6"), holding("ZZB", quantity="4"))
    assert "concentration" not in kinds(current(db_session, hid))
    hold(db_session, hid, holding("ZZA", quantity="7"), holding("ZZB", quantity="3"))
    found = [a for a in current(db_session, hid)["active"] if a["kind"] == "concentration"]
    assert len(found) == 1
    assert "ZZA is 70.00%" in found[0]["detail"] and "60" in found[0]["detail"]


@pytest.mark.postgres
def test_drift_needs_account_purposes(api_client, db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    hold(db_session, hid, holding("ZZA"))
    buckets = [
        {"bucket_name": "CORE", "target_pct": 70, "min_pct": 60, "max_pct": 80},
        {"bucket_name": "EXPLORATION", "target_pct": 30, "min_pct": 20, "max_pct": 40},
    ]
    monkeypatch.setattr(alerts, "published_buckets", lambda *_: buckets)
    data = api_client.get("/api/wealth/progress").json()["alerts"]
    assert "Choose a purpose" in next(
        n["reason"] for n in data["not_checked"] if n["kind"] == "drift"
    )
    account = next(a for a in data["accounts"] if a["name"].startswith("Fosun"))
    path = f"/api/wealth/accounts/{account['id']}/purpose"
    assert api_client.post(path, json={"purpose": "GAMBLING"}).status_code == 422
    other = f"/api/wealth/accounts/{uuid4()}/purpose"
    assert api_client.post(other, json={"purpose": "CORE"}).status_code == 422
    assert api_client.post(path, json={"purpose": "CORE"}).status_code == 200
    details = [a["detail"] for a in current(db_session, hid)["active"] if a["kind"] == "drift"]
    assert details == [
        "Bucket CORE: 100.00% (max 80%).",
        "Bucket EXPLORATION: 0.00% (min 20%).",
    ]
    actions = db_session.execute(
        text("SELECT count(*) FROM audit_events WHERE action LIKE '%wealth.account.purpose_set'")
    ).scalar()
    assert actions == 1


@pytest.mark.postgres
def test_drawdown_goal_and_stale_data(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    set_goal(db_session, hid)
    # Broker-priced totals are DEGRADED; a real fall in them must still be noticed.
    add_snapshot(db_session, hid, NOW - timedelta(days=2), 100000, "DEGRADED")
    add_snapshot(db_session, hid, NOW - timedelta(days=1), 81000, "DEGRADED")
    assert "drawdown" not in kinds(current(db_session, hid, NOW))
    add_snapshot(db_session, hid, NOW - timedelta(hours=1), 79000, "DEGRADED")
    result = current(db_session, hid, NOW)
    detail = next(a["detail"] for a in result["active"] if a["kind"] == "drawdown")
    assert "21.00% below its peak" in detail and "20.00%" in detail
    assert "goal" not in kinds(result)
    set_goal(db_session, hid, target_amount="900000.00")
    assert "goal" in kinds(current(db_session, hid, NOW))
    # Old figures raise a data alert instead of repeating an old conclusion.
    later = current(db_session, hid, NOW + timedelta(days=6))
    assert kinds(later) == {"data"}
    assert {"drawdown", "goal"} <= {n["kind"] for n in later["not_checked"]}


@pytest.mark.postgres
def test_failed_fosun_read_is_an_alert(db_session, setup):  # noqa: F811
    from apps.api.services import fosun_sync

    hid, _, _, _ = setup
    gateway = Gateway()
    gateway.error = 40005
    fosun_sync.sync(db_session, hid, lambda: read(gateway))
    result = current(db_session, hid)
    assert "FOSUN_API_KEY_DISABLED" in result["active"][0]["detail"]


@pytest.mark.postgres
def test_notifications_are_private_and_do_not_repeat(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    hold(db_session, hid, holding("ZZA"))
    sent = []

    def notify(at):
        return alerts.notify(db_session, hid, at, lambda *message: sent.append(message))

    assert notify(NOON) == []  # off until the Owner turns it on
    alerts.set_notifications(db_session, True, "UTC")
    midnight = NOON - timedelta(hours=12)
    assert notify(midnight) == []  # quiet hours delay, and leave nothing in the history
    assert ns.list_events(db_session) == []
    assert notify(NOON) == ["concentration"]
    assert notify(NOON + timedelta(minutes=30)) == []
    assert len(sent) == 1 and "ZZA" not in str(sent) and "%" not in str(sent)

    hold(db_session, hid, holding("ZZB"))  # a different holding is a new problem
    assert notify(NOON + timedelta(hours=1)) == ["concentration"]


@pytest.mark.postgres
def test_lasting_problem_repeats_weekly_and_failures_retry(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    alerts.set_notifications(db_session, True, "UTC")
    add_snapshot(db_session, hid, NOON - timedelta(days=30), 1000)
    working = [False]

    def send(*_):
        if not working[0]:
            raise RuntimeError("synthetic")

    def notify(delta):
        return alerts.notify(db_session, hid, NOON + delta, send)

    assert notify(timedelta()) == []
    working[0] = True
    assert notify(timedelta(hours=1)) == []  # waits before trying again
    assert notify(timedelta(hours=7)) == ["data"]
    assert notify(timedelta(days=6)) == []
    assert notify(timedelta(days=8)) == ["data"]


@pytest.mark.postgres
def test_notification_settings_api(api_client, db_session, setup, monkeypatch):  # noqa: F811
    monkeypatch.setattr(alerts.ns.sys, "platform", "darwin")
    messages = []
    monkeypatch.setattr(ns, "send_macos_notification", lambda *m: messages.append(m))
    path = "/api/wealth/notifications"
    bad = {"enabled": True, "timezone": "Not/AZone"}
    assert api_client.post(path, json=bad).status_code == 422
    on = api_client.post(path, json={"enabled": True, "timezone": "Asia/Shanghai"})
    assert on.status_code == 200 and on.json()["enabled"] is True
    assert ns.get_preferences(db_session).enabled_severities == ["critical", "warning"]
    assert api_client.post(path + "/test").status_code == 200 and len(messages) == 1
    off = api_client.post(path, json={"enabled": False, "timezone": "Asia/Shanghai"})
    assert off.json()["enabled"] is False


@pytest.mark.postgres
def test_worker_checks_on_a_timer_and_survives_errors(db_session, setup, monkeypatch):  # noqa: F811
    from apps.api.services.orchestration_worker import OrchestrationWorker

    hid, _, _, _ = setup
    seen = []

    def fake(_, household):
        seen.append(household)
        raise RuntimeError("synthetic")

    monkeypatch.setattr(alerts, "notify", fake)
    worker = OrchestrationWorker(
        db_session.get_bind().url.render_as_string(hide_password=False), executor=object()
    )
    worker._check_portfolio_alerts()
    worker._check_portfolio_alerts()
    assert seen == [hid]
    worker._next_alert_check = time.monotonic() - 1
    worker._check_portfolio_alerts()
    assert seen == [hid, hid]
    worker._engine.dispose()


def test_alerts_reach_the_owner_in_chinese(monkeypatch):
    """Every template has Chinese, the same as the web app shows in the history."""
    import json
    from pathlib import Path

    from apps.api.services import notification_service as ns

    web = json.loads(Path("frontend/lib/i18n/zh.json").read_text(encoding="utf-8"))
    sent = []
    monkeypatch.setattr(ns, "delivery_channel", lambda: "mac")
    monkeypatch.setattr(ns, "send_macos_notification", lambda *a: sent.append(a))
    for events in ns.NOTIFICATION_TEMPLATES.values():
        for word, template in events.items():
            for text_ in template.values():
                key = text_.replace("{overall}", "{}")
                assert ns.CHINESE[text_] == web[key]
            ns.ChannelAdapter().send(
                template["title"], template["body"].format(overall=word)
            )
    assert sent
    for title, body in sent:
        assert any("\u4e00" <= c <= "\u9fff" for c in title), title
        assert "{" not in body and any("\u4e00" <= c <= "\u9fff" for c in body), body
    assert ns.to_chinese("Test: portfolio alerts will look like this.").startswith("测试")
    assert ns.to_chinese("Something new") == "Something new"


@pytest.mark.postgres
def test_fall_is_noticed_during_us_trading(db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    today = datetime.now(timezone.utc)
    monday = (today - timedelta(days=today.weekday())).replace(hour=15, minute=30)
    calls = []
    monkeypatch.setattr(alerts.goals, "refresh_sources", lambda *a: calls.append("refresh") or [])
    monkeypatch.setattr(
        alerts.goals, "capture_snapshot", lambda *a, **k: calls.append(k["origin"])
    )

    db_session.execute(text("DELETE FROM wealth_goals"))
    alerts.set_notifications(db_session, True, "UTC")
    assert not alerts.watch(db_session, hid, monday)  # no goal, so no accepted fall
    set_goal(db_session, hid)
    alerts.set_notifications(db_session, False, "UTC")
    assert not alerts.watch(db_session, hid, monday)  # alerts are off
    alerts.set_notifications(db_session, True, "UTC")
    assert not alerts.watch(db_session, hid, monday.replace(hour=3))  # market closed
    assert not alerts.watch(db_session, hid, monday - timedelta(days=1))  # Sunday
    assert not alerts.watch(db_session, hid, monday)  # nothing held
    assert calls == []

    hold(db_session, hid, holding("ZZA"))
    assert alerts.watch(db_session, hid, monday)
    assert calls == ["refresh", "SCHEDULED"]
    add_snapshot(db_session, hid, monday, 1000)
    assert not alerts.watch(db_session, hid, monday + timedelta(minutes=10))
    assert alerts.watch(db_session, hid, monday + timedelta(minutes=15))


@pytest.mark.postgres
def test_failed_refresh_does_not_stop_alerts(db_session, setup, monkeypatch):  # noqa: F811
    from apps.api.services.orchestration_worker import OrchestrationWorker

    hid, _, _, _ = setup
    seen = []
    worker = OrchestrationWorker(
        db_session.get_bind().url.render_as_string(hide_password=False), executor=object()
    )

    def broken(*_):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(alerts, "watch", broken)
    monkeypatch.setattr(alerts, "notify", lambda _, h: seen.append(h))
    worker._check_portfolio_alerts()
    worker._engine.dispose()
    assert seen == [hid]


def prices(*closes, now=NOON):
    days = [now - timedelta(days=len(closes) - 1 - i) for i in range(len(closes))]
    return {
        "price": closes[-1],
        "as_of": now,
        "times": [d.timestamp() for d in days],
        "closes": list(closes),
    }


@pytest.mark.parametrize(
    ("closes", "day", "week"),
    [
        ((100, 100, 85), "15.0", "15.0"),
        ((100, 95, 90, 84), "6.7", "16.0"),
        ((200, 100, 100, 100, 100, 100, 99), "1.0", "1.0"),  # the high is over a week ago
        ((100, None, 110), "-10.0", "-10.0"),
    ],
)
def test_recent_fall(monkeypatch, closes, day, week):
    monkeypatch.setattr(alerts.launch_providers, "get_history", lambda _: prices(*closes))
    assert alerts.recent_fall("ZZA", NOON) == {"day": day, "week": week}
    assert alerts.recent_fall("ZZA", NOON + timedelta(days=5)) is None


@pytest.mark.postgres
def test_sharp_fall_of_a_holding_is_announced(db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    shown = {"ZZA": (100, 100, 84.9), "ZZB": (100, 100, 85.2)}

    def get_history(symbol):
        if symbol not in shown:
            raise ValueError("synthetic")
        return prices(*shown[symbol])

    monkeypatch.setattr(alerts.launch_providers, "get_history", get_history)
    assert not alerts.check_falls(db_session, hid, NOON)  # notifications are off
    alerts.set_notifications(db_session, True, "UTC")
    assert not alerts.check_falls(db_session, hid, NOON)  # nothing held
    hold(db_session, hid, holding("ZZA"), holding("ZZB"), holding("ZZC"))
    assert "fall" in {n["kind"] for n in current(db_session, hid, NOON)["not_checked"]}
    assert alerts.check_falls(db_session, hid, NOON)
    assert not alerts.check_falls(db_session, hid, NOON + timedelta(minutes=5))

    result = current(db_session, hid, NOON)
    assert [a["detail"] for a in result["active"] if a["kind"] == "fall"] == [
        "ZZA fell 15.1% in one day."
    ]
    assert {"kind": "fall", "reason": "No recent price for ZZC."} in result["not_checked"]

    sent = []

    def notify(at):
        return alerts.notify(db_session, hid, at, lambda *m: sent.append(m))

    assert "fall" in notify(NOON)
    assert "ZZA" not in str(sent)
    assert "fall" not in notify(NOON + timedelta(minutes=15))
    shown["ZZA"] = (100, 100, 69)
    assert alerts.check_falls(db_session, hid, NOON + timedelta(hours=3))
    assert "fall" in notify(NOON + timedelta(hours=3))  # twice as deep is news
    shown["ZZA"] = (100, 100, 99)
    assert alerts.check_falls(db_session, hid, NOON + timedelta(hours=6))
    assert "fall" not in kinds(current(db_session, hid, NOON + timedelta(hours=6)))
