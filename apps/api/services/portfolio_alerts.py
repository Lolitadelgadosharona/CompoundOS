"""Portfolio alerts against limits the Owner already set. No trades or recommendations.

Limits come from the published Investment Policy and the wealth goal, and the Owner set
HOLDING_FALL for a sharp fall in one holding. A check that cannot run is reported as not checked, so
silence never means "fine" by accident.
"""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text

from apps.api.models import NotificationEvent, NotificationPreferences
from apps.api.services import guardian_intelligence as gi
from apps.api.services import launch_providers
from apps.api.services import notification_service as ns
from apps.api.services import wealth_goals as goals
from apps.api.services.effective_policy import bucket_findings, published_buckets
from apps.api.services.launch_investment import lock_household, policy
from apps.api.services.valuation import RecommendationUnavailable, load_valuation

SOURCE = "portfolio"
REMIND_AFTER = timedelta(days=7)
RETRY_AFTER = timedelta(hours=6)
IDEA_AGE = timedelta(days=3)
WATCH_EVERY = timedelta(minutes=14)  # a little under the worker's 15 minute check
# Owner, 2026-12-23: tell me when something I hold falls this much in a day or within a week.
HOLDING_FALL = Decimal(15)
FALL_EVERY = timedelta(hours=2)  # outside US trading hours
FALL_AGE = timedelta(days=4)  # older prices or checks say nothing about now
# Must match ck_accounts_capital_bucket.
PURPOSES = ("CORE", "EXPLORATION", "CASH_RESERVE", "RETIREMENT", "OTHER")


def _accounts(session, hid):
    return (
        session.execute(
            text(
                "SELECT a.id,a.name,a.capital_bucket FROM accounts a JOIN portfolios p "
                "ON p.id=a.portfolio_id WHERE p.household_id=:h ORDER BY a.name,a.id"
            ),
            {"h": hid},
        )
        .mappings()
        .all()
    )


def _allocation(session, hid, now, active, skipped):
    """Concentration and drift. Returns whether account purposes matter to the policy."""
    both = ("concentration", "drift")
    try:
        version = policy(session, hid)
    except RecommendationUnavailable:
        skipped += [(k, "Publish an investment policy with your limits first.") for k in both]
        return False
    buckets = published_buckets(session, version.id)
    valuation = load_valuation(
        session,
        hid,
        now,
        price_max_age=goals.TRACKING_PRICE_AGE,
        cash_max_age=goals.TRACKING_CASH_AGE,
    )
    held = [e for e in valuation.entries if e["kind"] == "position"]
    if not held or not valuation.analysis_ready:
        reason = (
            "No holdings recorded."
            if not held
            else "Some holdings use purchase cost, not market price."
            if not valuation.reasons
            else "Some prices, balances or exchange rates are missing or too old."
        )
        skipped += [(k, reason) for k in both]
        return bool(buckets)
    symbols = {str(e["asset_id"]): e.get("symbol") or e.get("name") for e in held}
    for r in gi.evaluate_single_position_concentration(session, hid, str(version.id), valuation):
        if r.exceeded:
            aid = r.context["asset_id"]
            active.append(
                (
                    "concentration",
                    aid,
                    f"{symbols[aid]} is {r.actual_value}% of your holdings, not counting cash. "
                    f"The limit is {r.threshold_value}%.",
                )
            )
    names = {b["bucket_name"] for b in buckets}
    if not buckets:
        skipped.append(("drift", "Your investment policy has no target mix."))
    elif {e["capital_bucket"] for e in held} - names:
        skipped.append(("drift", "Choose a purpose for each account below."))
    else:
        for detail in bucket_findings(valuation.entries, buckets):
            active.append(("drift", detail.split(":")[0], detail + "."))
    return bool(buckets)


def _held(session, hid):
    return (
        session.execute(
            text(
                "SELECT DISTINCT s.id,s.symbol FROM positions p JOIN assets s ON s.id=p.asset_id "
                "JOIN accounts a ON a.id=p.account_id JOIN portfolios f ON f.id=a.portfolio_id "
                "WHERE f.household_id=:h AND p.is_latest AND p.quantity<>0 "
                "AND s.asset_type<>'CASH' ORDER BY s.symbol"
            ),
            {"h": hid},
        )
        .mappings()
        .all()
    )


def recent_fall(symbol, now):
    """Fall since the last close and since the highest close of the last 5 trading days."""
    try:
        history = launch_providers.get_history(symbol)
        price, as_of = Decimal(str(history["price"])), history["as_of"]
        before = [
            Decimal(str(c))
            for t, c in zip(history["times"], history["closes"])
            if c and datetime.fromtimestamp(t, timezone.utc).date() < as_of.date()
        ][-5:]
        if not before or price <= 0 or now - as_of > FALL_AGE:
            return None
        day, week = ((1 - price / c) * 100 for c in (before[-1], max(before)))
        return {"day": str(round(day, 1)), "week": str(round(week, 1))}
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return None


def check_falls(session, hid, now=None):
    """Look up how far each holding fell. Runs often during US trading, less otherwise."""
    now = now or datetime.now(timezone.utc)
    if not _allowed(session.query(NotificationPreferences).first()):
        return False
    held = _held(session, hid)
    last = session.execute(
        text("SELECT checked_at FROM holding_price_checks WHERE household_id=:h"), {"h": hid}
    ).scalar()
    every = WATCH_EVERY if _us_market_open(now) else FALL_EVERY
    if not held or (last and now - last < every):
        return False
    session.commit()  # no transaction stays open during the downloads
    with ThreadPoolExecutor(5) as pool:
        found = pool.map(lambda a: recent_fall(a["symbol"], now), held)
        falls = {str(a["id"]): f for a, f in zip(held, found) if f}
    session.execute(
        text(
            "INSERT INTO holding_price_checks(household_id,checked_at,falls) "
            "VALUES(:h,:n,CAST(:f AS jsonb)) ON CONFLICT(household_id) "
            "DO UPDATE SET checked_at=:n,falls=CAST(:f AS jsonb)"
        ),
        {"h": hid, "n": now, "f": json.dumps(falls)},
    )
    session.commit()
    return True


def _falls(session, hid, now, active, skipped):
    held = _held(session, hid)
    if not held:
        skipped.append(("fall", "No holdings recorded."))
        return
    row = session.execute(
        text("SELECT checked_at,falls FROM holding_price_checks WHERE household_id=:h"), {"h": hid}
    ).one_or_none()
    if not row or now - row.checked_at > FALL_AGE:
        skipped.append(("fall", "Recent prices are not checked yet. This needs notifications on."))
        return
    missing = [a["symbol"] for a in held if str(a["id"]) not in row.falls]
    if missing:
        skipped.append(("fall", "No recent price for " + ", ".join(map(str, missing)) + "."))
    for a in held:
        fall = row.falls.get(str(a["id"]))
        if not fall:
            continue
        day, week = Decimal(fall["day"]), Decimal(fall["week"])
        if max(day, week) < HOLDING_FALL:
            continue
        detail = (
            f"{a['symbol']} fell {day}% in one day."
            if day >= HOLDING_FALL
            else f"{a['symbol']} is {week}% below its highest close of the last week."
        )
        # Another 15% down is news again, even within the same week.
        active.append(("fall", f"{a['id']}:{max(day, week) // HOLDING_FALL}", detail))


def evaluate(session, hid, progress, now):
    """`progress` is wealth_goals.progress for the same household and time."""
    active, skipped = [], []
    _falls(session, hid, now, active, skipped)
    uses_purposes = _allocation(session, hid, now, active, skipped)
    goal, latest, performance = (progress[k] for k in ("goal", "latest", "performance"))
    fresh = latest and now - datetime.fromisoformat(latest["as_of"]) <= goals.TRACKING_PRICE_AGE
    if not progress["last_attempt"]:
        skipped += [(k, "Record net worth first.") for k in ("drawdown", "goal")]
    elif not fresh:
        skipped += [(k, "There is no recent net worth.") for k in ("drawdown", "goal")]
        active.append(
            (
                "data",
                "net_worth",
                "No complete net worth has been recorded in the last "
                f"{goals.TRACKING_PRICE_AGE.days} days, so some checks are not running.",
            )
        )
    elif not goal:
        skipped += [(k, "Set a goal first.") for k in ("drawdown", "goal")]
    else:
        if progress["drawdown_exceeded"] is None:
            skipped.append(("drawdown", performance["reasons"][0] + "."))
        elif progress["drawdown_exceeded"]:
            active.append(
                (
                    "drawdown",
                    "portfolio",
                    f"Your portfolio is {performance['current_drawdown_pct']}% below its peak. "
                    f"You said you can accept {goal['max_drawdown_pct']}%. "
                    "Check that every withdrawal is recorded.",
                )
            )
        tracking = progress["tracking"]
        if not tracking:
            skipped.append(("goal", "The household currency changed. Save the goal again."))
        elif tracking["status"] == "BEHIND":
            active.append(
                (
                    "goal",
                    "behind",
                    "At your assumed return and monthly contribution, the goal is not reached "
                    f"by {goal['target_date']}.",
                )
            )
        elif tracking["status"] == "EXPIRED":
            active.append(("goal", "expired", "The target date has passed."))
    fosun = progress["fosun"]
    if fosun["status"] in ("SYNC_FAILED", "UNRESOLVED"):
        reason = fosun["error_code"] or "some holdings are not supported yet"
        active.append(
            (
                "data",
                "fosun",
                f"The latest Fosun read was not saved ({reason}). Older data is kept.",
            )
        )
    return {
        "active": [{"kind": k, "key": key, "detail": detail} for k, key, detail in active],
        "not_checked": [{"kind": k, "reason": reason} for k, reason in skipped],
        "accounts": [
            {"id": str(a["id"]), "name": a["name"], "purpose": a["capital_bucket"]}
            for a in (_accounts(session, hid) if uses_purposes else [])
        ],
        "notifications": notification_state(session),
    }


def overview(session, hid, tz="UTC", now=None):
    now = now or datetime.now(timezone.utc)
    progress = goals.progress(session, hid, now, tz)
    return {**progress, "alerts": evaluate(session, hid, progress, now)}


def set_purpose(session, hid, account_id: UUID, purpose):
    lock_household(session, hid)
    account = next((a for a in _accounts(session, hid) if a["id"] == account_id), None)
    if not account or purpose not in PURPOSES:
        raise ValueError("Account or purpose not found")
    session.execute(
        text("UPDATE accounts SET capital_bucket=:p WHERE id=:i"), {"p": purpose, "i": account_id}
    )
    goals._audit(
        session,
        hid,
        "wealth.account.purpose_set",
        "Account",
        account_id,
        {"from": account["capital_bucket"], "to": purpose},
    )
    session.commit()
    return {"id": str(account_id), "purpose": purpose}


# ── Notifications: this Mac or the Owner's email, no amounts or holdings in the text ──


def _allowed(prefs):
    return bool(
        prefs
        and prefs.enabled
        and (not prefs.enabled_sources or SOURCE in prefs.enabled_sources)
        and (not prefs.enabled_severities or "warning" in prefs.enabled_severities)
    )


def notification_state(session):
    prefs = session.query(NotificationPreferences).first()
    return {
        "channel": ns.delivery_channel(),
        "enabled": _allowed(prefs),
        "quiet_hours": f"{prefs.quiet_hours_start:%H:%M}-{prefs.quiet_hours_end:%H:%M}"
        if prefs
        else None,
    }


def set_notifications(session, enabled, tz):
    prefs = ns.get_preferences(session)
    sources, severities = prefs.enabled_sources or [], prefs.enabled_severities or []
    if enabled:
        # An empty list means "all", so it is left empty.
        sources = sorted({*sources, SOURCE}) if sources else []
        severities = sorted({*severities, "warning"}) if severities else []
    ns.update_preferences(
        session, tz=tz, enabled=enabled, enabled_sources=sources, enabled_severities=severities
    )
    return notification_state(session)


def send_test():
    adapter = ns.channel_adapter()
    if not adapter:
        raise ValueError("Notifications need a Mac, or email settings on a server")
    try:
        adapter.send("CompoundOS", "Test: portfolio alerts will look like this.")
    except Exception:
        raise ValueError(
            "The notification was not accepted. Check the email settings on the server, "
            "or notification permission on the Mac"
        ) from None
    return {"sent": True}


class _Adapter:
    def __init__(self, send):
        self.send = send


def _us_market_open(now):
    """Regular hours plus 15 minutes for delayed quotes. Holidays only cost a refresh."""
    local = now.astimezone(ZoneInfo("America/New_York"))
    return local.weekday() < 5 and (9, 30) <= (local.hour, local.minute) < (16, 16)


def watch(session, hid, now=None):
    """Record net worth during US trading, so a fall is noticed the same day.

    Only when alerts are on, a goal sets the accepted fall, and something is held.
    """
    now = now or datetime.now(timezone.utc)
    if not _us_market_open(now) or not goals.current_goal(session, hid):
        return False
    if not _allowed(session.query(NotificationPreferences).first()):
        return False
    held, last = session.execute(
        text(
            "SELECT EXISTS(SELECT 1 FROM positions p JOIN accounts a ON a.id=p.account_id "
            "JOIN portfolios f ON f.id=a.portfolio_id WHERE f.household_id=:h AND p.is_latest),"
            "(SELECT max(as_of) FROM net_worth_snapshots WHERE household_id=:h)"
        ),
        {"h": hid},
    ).one()
    if not held or (last and now - last < WATCH_EVERY):
        return False
    failures = goals.refresh_sources(session, hid)
    goals.capture_snapshot(session, hid, origin="SCHEDULED", failures=failures)
    return True


def _new_ideas(session, hid, now):
    """Companies Claude recommended in the latest market scan, if it is recent."""
    rows = session.execute(
        text(
            "SELECT r->>'symbol' FROM (SELECT result,created_at FROM claude_reviews "
            "WHERE household_id=:h AND kind='SCAN' AND status='DONE' "
            "ORDER BY created_at DESC LIMIT 1) c, jsonb_array_elements(c.result->'reviews') r "
            "WHERE c.created_at>:s AND r->>'verdict'='RECOMMEND' "
            "AND r->>'symbol' NOT IN ('VOO','QQQ') ORDER BY 1"
        ),
        {"h": hid, "s": now - IDEA_AGE},
    )
    return list(rows.scalars())


def _send_once(session, hid, kind, keys, now, send):
    """Send unless the same thing was sent this week or failed a few hours ago."""
    entity = hashlib.sha256(keys.encode()).hexdigest()[:16]
    fingerprint = ns.compute_fingerprint(SOURCE, kind, "warning", hid, entity)
    recent = (
        session.query(NotificationEvent)
        .filter(
            NotificationEvent.fingerprint == fingerprint,
            (
                (NotificationEvent.delivery_status == "delivered")
                & (NotificationEvent.occurred_at > now - REMIND_AFTER)
            )
            | (
                (NotificationEvent.delivery_status == "failed")
                & (NotificationEvent.occurred_at > now - RETRY_AFTER)
            ),
        )
        .first()
    )
    if recent:
        return False
    event = ns.dispatch_notification(
        session,
        SOURCE,
        kind,
        "warning",
        household_id=hid,
        entity_id=entity,
        now=now,
        adapter=_Adapter(send),
    )
    return event.delivery_status == "delivered"


def notify(session, hid, now=None, send=None):
    """Send each new problem once, then weekly while it lasts. Safe to call often."""
    now = now or datetime.now(timezone.utc)
    prefs = session.query(NotificationPreferences).first()
    if not _allowed(prefs) or ns.is_quiet_hours(prefs, now):
        return []
    if send is None:
        adapter = ns.channel_adapter()
        if not adapter:
            return []
        send = adapter.send
    active = overview(session, hid, prefs.timezone, now)["alerts"]["active"]
    sent = []
    for kind in dict.fromkeys(a["kind"] for a in active):
        # A second holding over the limit is new; the same set again is not.
        keys = "|".join(sorted(a["key"] for a in active if a["kind"] == kind))
        if _send_once(session, hid, kind, keys, now, send):
            sent.append(kind)
    ideas = _new_ideas(session, hid, now)
    if ideas and _send_once(session, hid, "opportunity", "|".join(ideas), now, send):
        sent.append("opportunity")
    return sent
