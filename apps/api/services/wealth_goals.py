"""Wealth goal, daily net worth history and progress. Descriptive only.

Never creates trades, allocations or recommendations, and never proposes taking
more investment risk to catch up with a goal. All history is append-only.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import text

from apps.api.models import AuditEvent
from apps.api.services import fosun_sync
from apps.api.services import wealth_math as wm
from apps.api.services.launch_investment import (
    audit_action,
    encoded,
    lock_household,
    refresh_data,
)
from apps.api.services.orchestration_scheduling import validate_timezone
from apps.api.services.owner_preview import enabled as preview_enabled
from apps.api.services.valuation import MAX_AGE, load_valuation

D = Decimal
# Tracking tolerances. Recommendation checks keep their own 24 hour limit.
# Quotes: a long weekend. Cash: a balance the Owner last confirmed within a month or so.
TRACKING_PRICE_AGE = timedelta(days=4)
TRACKING_CASH_AGE = timedelta(days=35)
HISTORY_DAYS = 366 * 5


def _money(value):
    return None if value is None else str(D(value).quantize(D("0.01")))


def _audit(session, hid, action, entity, eid, metadata):
    session.add(
        AuditEvent(
            household_id=hid,
            actor="preview-owner" if preview_enabled() else "local-owner",
            action=audit_action(action),
            entity_type=entity,
            entity_id=eid,
            event_metadata=metadata,
        )
    )
    session.flush()


def _base_currency(session, hid):
    return session.execute(
        text("SELECT base_currency FROM household_profiles WHERE id=:h"), {"h": hid}
    ).scalar()


def current_goal(session, hid):
    return (
        session.execute(
            text(
                "SELECT * FROM wealth_goals WHERE household_id=:h "
                "ORDER BY created_at DESC,id DESC LIMIT 1"
            ),
            {"h": hid},
        )
        .mappings()
        .first()
    )


def set_goal(session, hid, values, today=None):
    """Append a new goal version; earlier versions stay for audit."""
    lock_household(session, hid)
    today = today or datetime.now(timezone.utc).date()
    if values["currency"] != _base_currency(session, hid):
        raise ValueError("Goal currency must match the household base currency")
    if wm.months_between(today, values["target_date"]) < 1:
        raise ValueError("Target date must be at least one month away")
    gid = uuid4()
    session.execute(
        text(
            "INSERT INTO wealth_goals(id,household_id,target_amount,currency,target_date,"
            "monthly_contribution,planning_return_pct,max_drawdown_pct) "
            "VALUES(:id,:h,:target_amount,:currency,:target_date,"
            ":monthly_contribution,:planning_return_pct,:max_drawdown_pct)"
        ),
        {"id": gid, "h": hid, **values},
    )
    _audit(
        session, hid, "wealth.goal.set", "WealthGoal", gid, {k: str(v) for k, v in values.items()}
    )
    session.commit()
    return {"id": str(gid)}


def capture_snapshot(session, hid, origin="OWNER", now=None, commit=True, failures=()):
    """Record net worth as it is known now. Incomplete data is stored as unknown, not zero."""
    lock_household(session, hid)
    now = now or datetime.now(timezone.utc)
    valuation = load_valuation(
        session, hid, now, price_max_age=TRACKING_PRICE_AGE, cash_max_age=TRACKING_CASH_AGE
    )
    if not valuation.entries:
        raise ValueError("Add an account with holdings or cash before recording net worth")
    contract = valuation.contract()
    carried = [
        e["currency"]
        for e in valuation.entries
        if e["kind"] == "cash" and e["price_as_of"] and now - e["price_as_of"] > MAX_AGE
    ]
    sid = uuid4()
    session.execute(
        text(
            "INSERT INTO net_worth_snapshots(id,household_id,as_of,origin,status,data_mode,"
            "base_currency,total_value,cash_value,reasons,evidence) VALUES(:id,:h,:as_of,:origin,"
            ":status,:mode,:currency,:total,:cash,CAST(:reasons AS jsonb),CAST(:evidence AS jsonb))"
        ),
        {
            "id": sid,
            "h": hid,
            "as_of": now,
            "origin": origin,
            "status": valuation.status,
            "mode": contract["data_mode"],
            "currency": valuation.base_currency,
            "total": valuation.total(),
            "cash": valuation.total("cash"),
            "reasons": encoded(valuation.reasons + valuation.trust_blockers),
            "evidence": encoded(
                {
                    "inputs": contract["inputs"],
                    "cash_carried_forward": carried,
                    "refresh_failures": list(failures),
                }
            ),
        },
    )
    _audit(
        session,
        hid,
        "wealth.snapshot.recorded",
        "NetWorthSnapshot",
        sid,
        {"origin": origin, "status": valuation.status},
    )
    if commit:
        session.commit()
    return {"id": str(sid), "status": valuation.status, "total_value": _money(valuation.total())}


def refresh_sources(session, hid, commit=True):
    """Broker holdings first, so quotes and FX cover what is held now."""
    failures = fosun_sync.sync_if_configured(session, hid, commit=commit)
    return failures + refresh_data(session, hid, commit=commit)["failures"]


def run_daily_snapshot(session, hid):
    """Scheduled job body. The orchestration executor owns the commit."""
    failures = refresh_sources(session, hid, commit=False)
    snapshot = capture_snapshot(
        session, hid, origin="SCHEDULED", commit=False, failures=failures
    )
    return {"status": "completed", "snapshot": snapshot}


def record_flow(session, hid, values, now=None):
    """Record money moved in or out. Does not change any cash balance."""
    lock_household(session, hid)
    now = now or datetime.now(timezone.utc)
    if values["currency"] != _base_currency(session, hid):
        raise ValueError("Enter the amount in the household base currency")
    if values["occurred_at"] > now + timedelta(minutes=5):
        raise ValueError("A deposit or withdrawal cannot be in the future")
    fid = uuid4()
    session.execute(
        text(
            "INSERT INTO external_cash_flows(id,household_id,direction,amount,currency,"
            "occurred_at,note) VALUES(:id,:h,:direction,:amount,:currency,:occurred_at,:note)"
        ),
        {"id": fid, "h": hid, **values},
    )
    _audit(
        session,
        hid,
        "wealth.flow.recorded",
        "ExternalCashFlow",
        fid,
        {"direction": values["direction"], "occurred_at": str(values["occurred_at"])},
    )
    session.commit()
    return {"id": str(fid)}


def void_flow(session, hid, fid: UUID):
    """Cancel a mistaken entry by appending a void; the original row is kept."""
    lock_household(session, hid)
    row = (
        session.execute(
            text(
                "SELECT f.*,EXISTS(SELECT 1 FROM external_cash_flows v WHERE v.voids_id=f.id) "
                "AS voided FROM external_cash_flows f WHERE f.id=:i AND f.household_id=:h"
            ),
            {"i": fid, "h": hid},
        )
        .mappings()
        .first()
    )
    if not row or row["direction"] == "VOID" or row["voided"]:
        raise ValueError("Entry not found or already cancelled")
    vid = uuid4()
    session.execute(
        text(
            "INSERT INTO external_cash_flows(id,household_id,direction,amount,currency,"
            "occurred_at,voids_id) VALUES(:id,:h,'VOID',:amount,:currency,:at,:voids)"
        ),
        {
            "id": vid,
            "h": hid,
            "amount": row["amount"],
            "currency": row["currency"],
            "at": row["occurred_at"],
            "voids": fid,
        },
    )
    _audit(session, hid, "wealth.flow.voided", "ExternalCashFlow", fid, {"void_id": str(vid)})
    session.commit()
    return {"id": str(fid), "voided": True}


def _owner_flows(session, hid):
    return (
        session.execute(
            text(
                "SELECT f.* FROM external_cash_flows f WHERE f.household_id=:h "
                "AND f.direction<>'VOID' AND NOT EXISTS(SELECT 1 FROM external_cash_flows v "
                "WHERE v.voids_id=f.id) ORDER BY f.occurred_at DESC,f.id"
            ),
            {"h": hid},
        )
        .mappings()
        .all()
    )


def _ledger_rate(session, currency, base, at):
    """Latest direct or inverse rate observed within the tracking window before `at`."""
    row = (
        session.execute(
            text(
                "SELECT from_currency,rate FROM fx_rates WHERE observed_at<=:t AND observed_at>=:s "
                "AND ((from_currency=:c AND to_currency=:b) OR (from_currency=:b AND "
                "to_currency=:c)) AND rate>0 ORDER BY observed_at DESC LIMIT 1"
            ),
            {"t": at, "s": at - TRACKING_PRICE_AGE, "c": currency, "b": base},
        )
        .mappings()
        .first()
    )
    if not row:
        return None
    return row["rate"] if row["from_currency"] == currency else 1 / row["rate"]


def _imported_flows(session, hid, base):
    """Deposits and withdrawals already in the transaction ledger, plus what is unclear."""
    rows = (
        session.execute(
            text(
                "SELECT t.id,t.transaction_type,t.amount,t.amount_currency,t.executed_at "
                "FROM transactions t JOIN accounts a ON a.id=t.account_id "
                "JOIN portfolios p ON p.id=a.portfolio_id WHERE p.household_id=:h AND "
                "t.transaction_type IN ('DEPOSIT','WITHDRAWAL','TRANSFER_IN','TRANSFER_OUT') "
                "ORDER BY t.executed_at DESC,t.id"
            ),
            {"h": hid},
        )
        .mappings()
        .all()
    )
    flows, unclear = [], []
    for row in rows:
        reason = rate = None
        if row["transaction_type"].startswith("TRANSFER"):
            reason = "transfer may be internal or new money"
        elif row["amount"] is None or not row["amount_currency"]:
            reason = "amount or currency missing"
        elif row["amount_currency"] == base:
            rate = D(1)
        else:
            rate = _ledger_rate(session, row["amount_currency"], base, row["executed_at"])
            reason = None if rate else "no exchange rate near that date"
        if reason:
            unclear.append(
                {
                    "at": row["executed_at"],
                    "reason": f"{row['transaction_type']} on {row['executed_at']:%Y-%m-%d}: "
                    + reason,
                }
            )
        else:
            flows.append(
                {
                    "id": row["id"],
                    "direction": row["transaction_type"],
                    "amount": abs(row["amount"]) * rate,
                    "currency": base,
                    "occurred_at": row["executed_at"],
                    "note": "Imported transaction",
                }
            )
    return flows, unclear


def _history(session, hid, now, tz):
    """One point per day in the Owner's time zone: the last known total, else the last attempt."""
    rows = (
        session.execute(
            text(
                "SELECT DISTINCT ON (day) id,as_of,(as_of AT TIME ZONE :tz)::date AS day,"
                "status,data_mode,base_currency,total_value,cash_value,reasons,evidence->"
                "'cash_carried_forward' AS carried FROM net_worth_snapshots "
                "WHERE household_id=:h AND as_of>=:s "
                "ORDER BY day,(total_value IS NOT NULL) DESC,as_of DESC"
            ),
            {"h": hid, "s": now - timedelta(days=HISTORY_DAYS), "tz": tz.key},
        )
        .mappings()
        .all()
    )
    return rows


def _performance(history, flows, unclear, base, mode, tz):
    # DEGRADED totals are complete but use prices whose source is not verified, such as
    # a broker's own. Purchase-cost totals are left out: they cannot show a fall.
    rows = [
        r
        for r in history
        if r["status"] in ("COMPLETE", "DEGRADED")
        and r["base_currency"] == base
        and r["data_mode"] == mode
    ]
    points = [wm.Point(r["as_of"], r["total_value"]) for r in rows]
    if len(points) < 2:
        return {"status": "UNAVAILABLE", "reasons": ["Needs two days with complete market data"]}
    blocked = [u["reason"] for u in unclear if points[0].as_of < u["at"] <= points[-1].as_of]
    if blocked:
        return {"status": "UNAVAILABLE", "reasons": blocked}
    signed = [
        wm.Flow(f["occurred_at"], f["amount"] * (1 if f["direction"] == "DEPOSIT" else -1))
        for f in flows
    ]
    result = wm.performance(points, signed)
    if result is None:
        return {"status": "UNAVAILABLE", "reasons": ["Not enough invested money to measure"]}
    out = {
        "status": "READY",
        "reasons": [
            f"Value moved more than 20% on {j.astimezone(tz):%Y-%m-%d}. "
            "Check for a deposit, withdrawal or added holding that was not recorded."
            for j in result["jumps"]
        ]
        + (
            ["Some prices come from a source that is not verified."]
            if any(r["status"] == "DEGRADED" for r in rows)
            else []
        ),
        "since": result["since"].astimezone(tz).date().isoformat(),
        "until": result["until"].astimezone(tz).date().isoformat(),
        "days": result["days"],
        "method": "Chained Modified Dietz (approximate time-weighted return)",
    }
    for key in ("start_value", "end_value", "net_contributions", "gain"):
        out[key] = _money(result[key])
    for key in (
        "return_pct",
        "annualized_return_pct",
        "current_drawdown_pct",
        "max_drawdown_pct",
    ):
        out[key] = _money(result[key])
    return out


def goal_progress(goal, current: Decimal, today: date) -> dict:
    """Where the goal stands and what would close a gap, without adding risk."""
    target, monthly = goal["target_amount"], goal["monthly_contribution"]
    planned = goal["planning_return_pct"]
    months = wm.months_between(today, goal["target_date"])
    projected = wm.project(current, monthly, planned, months)
    if current >= target:
        status = "ACHIEVED"
    elif months == 0:
        status = "EXPIRED"
    else:
        status = "ON_TRACK" if projected >= target else "BEHIND"
    reach = wm.months_to_target(current, target, monthly, planned)
    needed = wm.required_return(current, target, monthly, months)
    return {
        "status": status,
        "current_value": _money(current),
        "progress_pct": _money(current / target * 100),
        "months_left": months,
        "scenarios": [
            {
                "annual_return_pct": _money(rate),
                "projected_value": _money(wm.project(current, monthly, rate, months)),
                "reaches_target": wm.project(current, monthly, rate, months) >= target,
            }
            for rate in sorted({D(0), planned / 2, planned})
        ],
        "required_monthly_contribution": _money(
            wm.required_monthly(current, target, planned, months)
        ),
        "required_annual_return_pct": _money(needed),
        "estimated_date": wm.add_months(today, reach).isoformat() if reach is not None else None,
    }


def progress(session, hid, now=None, tz="UTC"):
    now = now or datetime.now(timezone.utc)
    tz = validate_timezone(tz)
    base = _base_currency(session, hid)
    goal = current_goal(session, hid)
    history = _history(session, hid, now, tz)
    imported, unclear = _imported_flows(session, hid, base)
    flows = sorted(
        [dict(f) for f in _owner_flows(session, hid)] + imported,
        key=lambda f: f["occurred_at"],
        reverse=True,
    )
    mode = history[-1]["data_mode"] if history else None
    usable = [
        r
        for r in history
        if r["total_value"] is not None and r["base_currency"] == base and r["data_mode"] == mode
    ]
    latest = usable[-1] if usable else None
    performance = _performance(history, flows, unclear, base, mode, tz)
    tracking = None
    if goal and goal["currency"] == base and latest:
        tracking = goal_progress(goal, latest["total_value"], now.astimezone(tz).date())
    drawdown_exceeded = None
    if goal and performance["status"] == "READY":
        drawdown_exceeded = D(performance["current_drawdown_pct"]) > goal["max_drawdown_pct"]
    imported_ids = {f["id"] for f in imported}
    return {
        "base_currency": base,
        "goal": {
            "id": str(goal["id"]),
            "target_amount": _money(goal["target_amount"]),
            "currency": goal["currency"],
            "target_date": goal["target_date"].isoformat(),
            "monthly_contribution": _money(goal["monthly_contribution"]),
            "planning_return_pct": _money(goal["planning_return_pct"]),
            "max_drawdown_pct": _money(goal["max_drawdown_pct"]),
        }
        if goal
        else None,
        "latest": {
            "as_of": latest["as_of"].isoformat(),
            "status": latest["status"],
            "total_value": _money(latest["total_value"]),
            "cash_value": _money(latest["cash_value"]),
            "cash_carried_forward": latest["carried"] or [],
        }
        if latest
        else None,
        "last_attempt": {
            "as_of": history[-1]["as_of"].isoformat(),
            "status": history[-1]["status"],
            "reasons": history[-1]["reasons"],
        }
        if history
        else None,
        "tracking": tracking,
        "performance": performance,
        "drawdown_exceeded": drawdown_exceeded,
        "history": [
            {
                "date": r["day"].isoformat(),
                "status": r["status"],
                "total_value": _money(r["total_value"]) if r in usable else None,
            }
            for r in history
        ],
        "flows": [
            {
                "id": str(f["id"]),
                "direction": f["direction"],
                "amount": _money(f["amount"]),
                "currency": f["currency"],
                "occurred_at": f["occurred_at"].isoformat(),
                "note": f["note"],
                "imported": f["id"] in imported_ids,
            }
            for f in flows
        ],
        "fosun": fosun_sync.summary(session, hid),
        "execution": "MANUAL",
    }
