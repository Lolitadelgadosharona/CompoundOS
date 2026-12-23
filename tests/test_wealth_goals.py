"""Goal tracking: pure arithmetic, append-only history and scheduled snapshots."""

import multiprocessing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import text

from apps.api.services import wealth_goals as goals
from apps.api.services import wealth_math as wm
from tests.test_launch_v1 import provider, setup  # noqa: F401

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
GOAL = {
    "target_amount": "200000.00",
    "currency": "USD",
    "target_date": "2036-12-31",
    "monthly_contribution": "500.00",
    "planning_return_pct": "6",
    "max_drawdown_pct": "20",
}


def test_projection_matches_reference_values():
    # 1,000,000 growing 10% for 10 years = 2,593,742.46; contributions add 3,997,281
    assert wm.project(D(1000000), D(0), D(10), 120).quantize(D("0.01")) == D("2593742.46")
    assert abs(wm.project(D(1000000), D(20000), D(10), 120) - D("6591000")) < 2000
    assert wm.project(D(100), D(10), D(0), 12) == 220


def test_required_values_invert_projection():
    monthly = wm.required_monthly(D(100000), D(500000), D(6), 120)
    assert abs(wm.project(D(100000), monthly, D(6), 120) - 500000) < D("0.01")
    rate = wm.required_return(D(100000), D(500000), D(1000), 120)
    assert abs(wm.project(D(100000), D(1000), rate, 120) - 500000) < 1
    assert wm.required_return(D(1), D(10**9), D(0), 12) is None
    assert wm.required_monthly(D(1), D(2), D(6), 0) is None
    months = wm.months_to_target(D(100000), D(500000), D(1000), D(6))
    assert wm.project(D(100000), D(1000), D(6), months) >= 500000
    assert wm.project(D(100000), D(1000), D(6), months - 1) < 500000
    assert wm.months_to_target(D(0), D(100), D(0), D(6)) is None


def test_calendar_edges():
    assert wm.months_between(date(2026, 1, 31), date(2026, 2, 28)) == 0
    assert wm.months_between(date(2026, 12, 22), date(2027, 12, 22)) == 12
    assert wm.months_between(date(2027, 1, 1), date(2026, 1, 1)) == 0
    assert wm.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert wm.add_months(date(2026, 12, 5), 1) == date(2027, 1, 5)


def day(n):
    return NOW + timedelta(days=n)


def test_deposit_is_not_a_gain():
    out = wm.performance(
        [wm.Point(day(0), D(1000)), wm.Point(day(2), D(1500))], [wm.Flow(day(1), D(500))]
    )
    assert out["gain"] == 0 and out["return_pct"] == 0 and out["net_contributions"] == 500
    assert out["jumps"] == []


def test_withdrawal_is_not_a_drawdown():
    out = wm.performance(
        [wm.Point(day(0), D(1000)), wm.Point(day(1), D(400))], [wm.Flow(day(1), D(-600))]
    )
    assert out["max_drawdown_pct"] == 0 and out["gain"] == 0


def test_drawdown_and_chained_return():
    values = [100, 110, 99, 108.9]
    out = wm.performance([wm.Point(day(i), D(str(v))) for i, v in enumerate(values)], [])
    assert round(out["return_pct"], 6) == D("8.9")
    assert round(out["max_drawdown_pct"], 6) == 10
    assert round(out["current_drawdown_pct"], 6) == 1
    assert out["annualized_return_pct"] is None


def test_year_long_period_is_annualized_and_jump_is_flagged():
    out = wm.performance([wm.Point(day(0), D(100)), wm.Point(day(730), D(121))], [])
    assert round(out["annualized_return_pct"], 6) == 10
    assert out["jumps"] == [day(730)]


def test_unmeasurable_periods_return_none():
    assert wm.performance([wm.Point(day(0), D(1))], []) is None
    assert wm.performance([wm.Point(day(0), D(0)), wm.Point(day(1), D(5))], []) is None


def test_behind_goal_offers_contribution_time_not_risk():
    goal = {
        "target_amount": D(500000),
        "monthly_contribution": D(100),
        "planning_return_pct": D(6),
        "target_date": date(2036, 12, 1),
    }
    out = goals.goal_progress(goal, D(100000), date(2026, 12, 1))
    assert out["status"] == "BEHIND"
    assert D(out["required_monthly_contribution"]) > 100
    assert out["estimated_date"] > "2036-12-01"
    assert [s["annual_return_pct"] for s in out["scenarios"]] == ["0.00", "3.00", "6.00"]
    assert goals.goal_progress(goal, D(500000), date(2026, 12, 1))["status"] == "ACHIEVED"
    assert goals.goal_progress(goal, D(1), date(2037, 1, 1))["status"] == "EXPIRED"


@pytest.mark.postgres
def test_goal_versions_and_validation(api_client, setup):  # noqa: F811
    assert api_client.get("/api/wealth/progress").json()["goal"] is None
    assert api_client.post("/api/wealth/goal", json=GOAL).status_code == 201
    assert (
        api_client.post("/api/wealth/goal", json={**GOAL, "target_amount": "300000"}).status_code
        == 201
    )
    assert (
        api_client.get("/api/wealth/progress").json()["goal"]["target_amount"] == "300000.00"
    )
    for bad in (
        {"currency": "CNY"},
        {"target_date": "2020-01-01"},
        {"planning_return_pct": "31"},
        {"target_amount": "NaN"},
        {"unknown": 1},
    ):
        assert api_client.post("/api/wealth/goal", json={**GOAL, **bad}).status_code == 422


@pytest.mark.postgres
def test_snapshot_and_flows_through_api(api_client, db_session, setup):  # noqa: F811
    assert api_client.post("/api/wealth/goal", json=GOAL).status_code == 201
    result = api_client.post("/api/wealth/snapshots")
    assert result.status_code == 201, result.text
    assert result.json()["total_value"] == "100000.00" and result.json()["status"] == "COMPLETE"
    body = {
        "direction": "DEPOSIT",
        "amount": "250",
        "currency": "USD",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    flow = api_client.post("/api/wealth/flows", json=body)
    assert flow.status_code == 201, flow.text
    data = api_client.get("/api/wealth/progress").json()
    assert data["tracking"]["progress_pct"] == "50.00"
    assert data["performance"]["status"] == "UNAVAILABLE"
    assert len(data["history"]) == 1 and len(data["flows"]) == 1
    path = f"/api/wealth/flows/{flow.json()['id']}/void"
    assert api_client.post(path).status_code == 200
    assert api_client.post(path).status_code == 422
    assert api_client.get("/api/wealth/progress").json()["flows"] == []
    assert (
        api_client.post(
            "/api/wealth/flows", json={**body, "occurred_at": "2099-01-01T00:00:00Z"}
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/wealth/flows", json={**body, "occurred_at": "2026-01-01T00:00:00"}
        ).status_code
        == 422
    )
    with pytest.raises(Exception, match="WEALTH_HISTORY_IMMUTABLE"):
        db_session.execute(text("UPDATE net_worth_snapshots SET total_value=1"))
    db_session.rollback()


def add_snapshot(session, hid, at, total, status="COMPLETE"):
    session.execute(
        text(
            "INSERT INTO net_worth_snapshots(id,household_id,as_of,origin,status,data_mode,"
            "base_currency,total_value,cash_value,reasons,evidence) VALUES(:i,:h,:t,'OWNER',:s,"
            "'LIVE','USD',:v,0,'[]','{}')"
        ),
        {"i": uuid4(), "h": hid, "t": at, "s": status, "v": total},
    )


@pytest.mark.postgres
def test_imported_deposit_counts_and_transfer_blocks(db_session, setup):  # noqa: F811
    from apps.api.models import Transaction

    hid, aid, _, _ = setup
    add_snapshot(db_session, hid, day(0), 1000)
    add_snapshot(db_session, hid, day(2), 1700)
    # An incomplete later attempt on the same day must not hide the known value.
    add_snapshot(db_session, hid, day(2) + timedelta(hours=1), None, "INCOMPLETE")
    # CNY 5000 at .14 = USD 700
    db_session.execute(
        text(
            "INSERT INTO fx_rates(id,from_currency,to_currency,rate,rate_source,observed_at) "
            "VALUES(:i,'CNY','USD',.14,'synthetic-old',:t)"
        ),
        {"i": uuid4(), "t": day(1) - timedelta(hours=1)},
    )

    def txn(kind, currency, amount):
        db_session.add(
            Transaction(
                account_id=aid,
                transaction_type=kind,
                amount=D(amount),
                amount_currency=currency,
                executed_at=day(1),
                source="csv",
            )
        )
        db_session.commit()

    txn("DEPOSIT", "CNY", 5000)
    out = goals.progress(db_session, hid, day(3))
    assert out["performance"]["net_contributions"] == "700.00"
    assert out["performance"]["gain"] == "0.00"
    assert out["latest"]["total_value"] == "1700.00"
    txn("TRANSFER_IN", "USD", 10)
    out = goals.progress(db_session, hid, day(3))
    assert out["performance"]["status"] == "UNAVAILABLE"
    assert "TRANSFER_IN" in out["performance"]["reasons"][0]


@pytest.mark.postgres
def test_days_follow_the_requested_time_zone(api_client, db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    # 05:30 UTC on 2 December is still the evening of 1 December in Los Angeles.
    add_snapshot(db_session, hid, datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc), 1000)
    now = datetime(2026, 12, 2, 6, tzinfo=timezone.utc)
    days = {
        tz: goals.progress(db_session, hid, now, tz)["history"][0]["date"]
        for tz in ("UTC", "America/Los_Angeles")
    }
    assert days == {"UTC": "2026-12-02", "America/Los_Angeles": "2026-12-01"}
    assert api_client.get("/api/wealth/progress?tz=Not/AZone").status_code == 422


@pytest.mark.postgres
def test_tracking_carries_cash_but_recommendations_stay_strict(db_session, setup):  # noqa: F811
    from apps.api.services.valuation import load_valuation

    hid, _, _, _ = setup
    later = datetime.now(timezone.utc) + timedelta(days=10)
    assert load_valuation(db_session, hid, later).status == "INCOMPLETE"
    result = goals.capture_snapshot(db_session, hid, now=later)
    assert result["total_value"] == "100000.00"
    assert goals.progress(db_session, hid, later)["latest"]["cash_carried_forward"] == ["USD"]
    too_old = goals.capture_snapshot(db_session, hid, now=later + timedelta(days=30))
    assert too_old["status"] == "INCOMPLETE" and too_old["total_value"] is None


@pytest.mark.postgres
def test_repeated_fx_observation_does_not_break_refresh(
    db_session,
    setup,  # noqa: F811
    provider,  # noqa: F811
    monkeypatch,
):
    from dataclasses import replace

    from apps.api.services import launch_investment as svc

    fixed = replace(provider.fx("CNY", "USD"), as_of=datetime.now(timezone.utc))
    monkeypatch.setattr(provider, "fx", lambda a, b: fixed)
    hid, _, _, _ = setup
    for _ in range(2):
        failures = svc.refresh_data(db_session, hid)["failures"]
        assert not [f for f in failures if "currency" in f]
    count = text("SELECT count(*) FROM fx_rates WHERE observed_at=:t")
    assert db_session.execute(count, {"t": fixed.as_of}).scalar() == 1


@pytest.mark.postgres
@pytest.mark.parametrize("lease_valid", [True, False])
def test_scheduled_snapshot_commits_only_with_its_lease(
    db_session,
    setup,  # noqa: F811
    lease_valid,
):
    from apps.api.services.orchestration_executor import _run_job_in_child
    from apps.api.services.orchestration_repository import (
        acquire_lease,
        create_attempt,
        create_run,
        start_attempt,
        start_run,
    )

    hid, _, _, _ = setup
    job = uuid4()
    db_session.execute(
        text(
            "INSERT INTO job_definitions(id,household_id,job_type,job_params) "
            "VALUES(:i,:h,'wealth.daily_snapshot','{}')"
        ),
        {"i": job, "h": hid},
    )
    run = create_run(
        db_session,
        job_definition_id=str(job),
        schedule_id=None,
        idempotency_key=str(uuid4()),
        status="pending",
        triggered_by="manual",
        scheduled_at=datetime.now(timezone.utc),
        household_id=str(hid),
    )
    attempt = create_attempt(db_session, run_id=run, attempt_number=1)
    start_run(db_session, run)
    start_attempt(db_session, attempt)
    lease = acquire_lease(db_session, run_id=run, worker_id="wealth-test")
    db_session.commit()
    queue = multiprocessing.get_context("spawn").Queue()
    process = multiprocessing.get_context("spawn").Process(
        target=_run_job_in_child,
        kwargs={
            "database_url": db_session.get_bind().url.render_as_string(hide_password=False),
            "job_type": "wealth.daily_snapshot",
            "job_params": {},
            "household_id": str(hid),
            "run_id": run,
            "attempt_id": str(attempt),
            "lease_id": lease["lease_id"],
            "worker_id": "wealth-test",
            "fencing_token": lease["fencing_token"] if lease_valid else 999,
            "result_queue": queue,
        },
    )
    process.start()
    messages = [queue.get(timeout=30), queue.get(timeout=30)]
    process.join(timeout=30)
    saved = db_session.execute(text("SELECT count(*) FROM net_worth_snapshots")).scalar()
    status = db_session.execute(text("SELECT status FROM runs WHERE id=:i"), {"i": run}).scalar()
    if lease_valid:
        assert messages[1]["status"] == "completed", messages
        assert (saved, status) == (1, "completed")
    else:
        assert messages[1]["status"] == "fenced", messages
        assert (saved, status) == (0, "running")
