"""Read model for the start page: what is held, against which targets, and what is not set up."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal as D

from sqlalchemy import text

from apps.api.services import wealth_goals as goals
from apps.api.services.launch_investment import configuration, policy
from apps.api.services.valuation import RecommendationUnavailable, load_valuation


def _optional(read, *args):
    try:
        return read(*args)
    except RecommendationUnavailable:
        return None


def overview(session, hid, now=None):
    now = now or datetime.now(timezone.utc)
    # The same freshness as net worth tracking, so a weekend does not blank the page.
    valuation = load_valuation(
        session,
        hid,
        now,
        price_max_age=goals.TRACKING_PRICE_AGE,
        cash_max_age=goals.TRACKING_CASH_AGE,
    )
    total, cash = valuation.total(), valuation.total("cash")
    has_policy = _optional(policy, session, hid) is not None
    config = _optional(configuration, session, hid)
    targets = (
        {t["asset_id"]: D(str(t["weight"])) for t in config["settings"]["targets"]}
        if config
        else {}
    )
    held = {}
    for e in valuation.entries:
        if e["kind"] != "position":
            continue
        key = str(e.get("asset_id") or e["id"])
        row = held.setdefault(
            key, {"symbol": e.get("symbol") or e.get("name"), "name": e.get("name"), "value": D(0)}
        )
        value = e.get("base_value")
        # One unknown part makes the holding unknown, never smaller than it is.
        row["value"] = None if value is None or row["value"] is None else row["value"] + value
    missing = [k for k in targets if k not in held]
    if missing:
        for a in session.execute(
            text("SELECT id::text,symbol,name FROM assets WHERE id::text = ANY(:ids)"),
            {"ids": missing},
        ).mappings():
            held[a["id"]] = {"symbol": a["symbol"], "name": a["name"], "value": D(0)}
    # Cash with no exchange rate still counts as recorded; an empty balance does not.
    recorded = [e for e in valuation.entries if e["kind"] == "position" or e.get("base_value") != 0]
    schedule = session.execute(
        text(
            "SELECT 1 FROM schedules s JOIN job_definitions j ON j.id=s.job_definition_id "
            "WHERE j.household_id=:h AND j.job_type='wealth.daily_snapshot' AND s.enabled LIMIT 1"
        ),
        {"h": hid},
    ).scalar()
    rows = sorted(held.items(), key=lambda kv: (kv[1]["value"] is None, -(kv[1]["value"] or 0)))
    return {
        "base_currency": valuation.base_currency,
        "status": valuation.status,
        "total_value": goals._money(total) if recorded else None,
        "cash_value": goals._money(cash) if recorded else None,
        "cash_pct": goals._money(cash / total * 100) if total and cash is not None else None,
        "holdings": [
            {
                "id": key,
                "symbol": r["symbol"],
                "name": r["name"],
                "value": goals._money(r["value"]),
                "weight_pct": goals._money(r["value"] / total * 100)
                if total and r["value"] is not None
                else None,
                "target_pct": goals._money(targets[key]) if key in targets else None,
            }
            for key, r in rows
        ],
        "setup": {
            "goal": goals.current_goal(session, hid) is not None,
            "policy": has_policy,
            "holdings": bool(recorded),
            "targets": bool(targets),
            "daily": bool(schedule),
        },
    }
