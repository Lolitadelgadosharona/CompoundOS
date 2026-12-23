"""Fosun holdings into the ledger. Reads only; no AI, orders or recommendations."""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, text

from apps.api.models import Account, Asset, CashBalance, Position
from apps.api.repositories.portfolios import get_portfolio
from apps.api.services import fosun_config, launch_providers
from apps.api.services.fosun_adapter import FosunReader
from apps.api.services.fosun_config import FosunUnavailable
from apps.api.services.instrument_resolver import (
    InstrumentUnavailable,
    canonical_asset,
    ledger_identity,
)
from apps.api.services.portfolios import read_or_create_portfolio

PROVIDER = "fosun"
# Exchange codes the market data provider uses for each market Fosun reports.
VENUES = {
    "US": {"NYQ", "NMS", "NGM", "NCM", "PCX", "ASE", "BTS"},
    "HK": {"HKG"},
    "SH": {"SHH"},
    "SZ": {"SHZ"},
}


def _account_key(account_id):
    """The full account number is not stored; a digest is enough to match it again."""
    return hashlib.sha256(("fosun:" + account_id).encode()).hexdigest()


def _identify(holdings):
    """Look up each holding by code only. Quantities and accounts are never sent."""

    def lookup(holding):
        try:
            found = launch_providers.get_instrument_provider().identify(holding.symbol)
        except InstrumentUnavailable:
            return None
        same = found.exchange in VENUES[holding.exchange] and found.currency == holding.currency
        return found if same else None

    unique = list({(h.symbol, h.currency): h for h in holdings}.values())
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(lookup, unique))
    return {(h.symbol, h.currency): i for h, i in zip(unique, found) if i}


def _mapped(session, holding):
    return session.scalars(
        select(Asset).where(
            Asset.currency == holding.currency,
            text(
                "assets.id IN (SELECT asset_id FROM instrument_provider_mappings "
                "WHERE provider_id=:pid)"
            ).bindparams(pid=holding.symbol),
        )
    ).all()


def _asset(session, holding, identified):
    mapped = _mapped(session, holding)
    if len(mapped) == 1:
        return mapped[0]
    instrument = identified.get((holding.symbol, holding.currency))
    if instrument:
        try:
            with session.begin_nested():
                return canonical_asset(session, instrument)
        except InstrumentUnavailable:
            pass
    matches = list(
        session.scalars(
            select(Asset).where(Asset.symbol == holding.symbol, Asset.currency == holding.currency)
        )
    )
    if len(matches) == 1:
        return matches[0]
    # Fosun reports a market, not a verified listing, so the identity stays unverified.
    return ledger_identity(
        session, holding.symbol, holding.exchange, currency=holding.currency, name=holding.name
    )


def _publish(session, hid, snapshot, run_id, identified):
    portfolio = get_portfolio(session, hid)
    if not portfolio:
        portfolio = read_or_create_portfolio(session)[0]
    known = {
        a.provider_account_id: a
        for a in session.scalars(select(Account).where(Account.provider == PROVIDER))
    }
    if any(a.portfolio_id != portfolio.id for a in known.values()):
        raise FosunUnavailable("FOSUN_ACCOUNT_OWNERSHIP_CONFLICT")
    if set(known) - {_account_key(a.account_id) for a in snapshot.accounts}:
        # Never treat a missing account as an account worth nothing.
        raise FosunUnavailable("FOSUN_ACCOUNT_MISSING")
    for record in snapshot.accounts:
        key = _account_key(record.account_id)
        account = known.get(key)
        if not account:
            account = Account(
                id=uuid4(),
                portfolio_id=portfolio.id,
                name="Fosun …" + record.account_id[-4:],
                account_type="brokerage",
                capital_bucket="OTHER",
                currency="HKD",
                provider=PROVIDER,
                provider_account_id=key,
            )
            session.add(account)
            session.flush()
        for model in (Position, CashBalance):
            session.execute(
                model.__table__.update()
                .where(
                    model.account_id == account.id,
                    model.source == PROVIDER,
                    model.is_latest.is_(True),
                )
                .values(is_latest=False)
            )
        for h in record.holdings:
            session.add(
                Position(
                    id=uuid4(),
                    account_id=account.id,
                    asset_id=_asset(session, h, identified).id,
                    quantity=h.quantity,
                    quantity_source="provider_reported",
                    avg_cost=h.average_cost,
                    avg_cost_currency=h.currency,
                    avg_cost_source="FOSUN_REPORTED_AVERAGE_COST" if h.average_cost else None,
                    market_price=h.price,
                    market_price_currency=h.currency,
                    # Fosun gives no quote time; this is when CompoundOS read it.
                    market_price_as_of=snapshot.as_of,
                    observed_at=snapshot.as_of,
                    source=PROVIDER,
                    source_record_id=f"{run_id}:{key[:12]}:{h.symbol}:{h.currency}",
                )
            )
        for currency, amount in record.cash:
            session.add(
                CashBalance(
                    id=uuid4(),
                    account_id=account.id,
                    currency=currency,
                    amount=amount,
                    observed_at=snapshot.as_of,
                    source=PROVIDER,
                    source_record_id=f"{run_id}:{key[:12]}:{currency}",
                )
            )
    session.flush()


def _read():
    with FosunReader(fosun_config.load_credentials()) as reader:
        return reader.snapshot()


def sync(session, hid, read=None, commit=True):
    """Replace the ledger only with a complete batch; otherwise keep the last good one."""
    from apps.api.services.launch_investment import audit, encoded, lock_household

    started, run_id = datetime.now(timezone.utc), uuid4()
    snapshot, error = None, None
    try:
        snapshot = (read or _read)()
    except FosunUnavailable as exc:
        error = str(exc)
    identified = {}
    if snapshot and not snapshot.unsupported:
        held = [h for a in snapshot.accounts for h in a.holdings]
        identified = _identify([h for h in held if len(_mapped(session, h)) != 1])
    lock_household(session, hid)
    if snapshot and not snapshot.unsupported:
        try:
            with session.begin_nested():
                _publish(session, hid, snapshot, run_id, identified)
        except Exception as exc:
            error = str(exc) if isinstance(exc, FosunUnavailable) else "FOSUN_SAVE_FAILED"
    if error and not re.fullmatch(r"FOSUN_[A-Z_]{1,60}", error):
        error = "FOSUN_SYNC_FAILED"
    result = {
        "status": "SYNC_FAILED" if error else "UNRESOLVED" if snapshot.unsupported else "CURRENT",
        "accounts": len(snapshot.accounts) if snapshot else 0,
        "positions": sum(len(a.holdings) for a in snapshot.accounts) if snapshot else 0,
        "error_code": error,
    }
    unsupported = list(snapshot.unsupported) if snapshot else []
    session.execute(
        text(
            "INSERT INTO broker_sync_runs(id,household_id,provider,started_at,completed_at,status,"
            "accounts,positions,unsupported,error_code) VALUES(:id,:h,'fosun',:s,clock_timestamp(),"
            ":status,:accounts,:positions,CAST(:unsupported AS jsonb),:error_code)"
        ),
        {"id": run_id, "h": hid, "s": started, "unsupported": encoded(unsupported), **result},
    )
    audit(session, hid, "fosun.read.sync", run_id, {**result, "execution_allowed": False})
    if commit:
        session.commit()
    return {**result, "unsupported": unsupported}


def sync_if_configured(session, hid, commit=True):
    """Returns problems to report next to the net worth record; empty when all is well."""
    if not fosun_config.configured():
        return []
    result = sync(session, hid, commit=commit)
    if result["status"] == "CURRENT":
        return []
    reason = result["error_code"] or "FOSUN_UNSUPPORTED_HOLDINGS"
    return [{"broker": "Fosun", "reason": reason}]


def summary(session, hid):
    """Stored state only; never calls Fosun."""
    runs = (
        session.execute(
            text(
                "SELECT * FROM broker_sync_runs WHERE household_id=:h AND provider='fosun' "
                "ORDER BY completed_at DESC,id DESC"
            ),
            {"h": hid},
        )
        .mappings()
        .all()
    )
    good = next((r for r in runs if r["status"] == "CURRENT"), None)
    stale = good and datetime.now(timezone.utc) - good["completed_at"] > timedelta(hours=24)
    return {
        "name": "Fosun Wealth",
        "status": "NOT_CONNECTED"
        if not runs
        else runs[0]["status"]
        if runs[0]["status"] != "CURRENT"
        else "STALE"
        if stale
        else "CONNECTED",
        "mode": "READ_ONLY",
        "connection_type": "OPENAPI" if good else "NONE",
        "capabilities": ["ACCOUNT_READ", "CASH_READ", "COST_BASIS_READ", "POSITIONS_READ"],
        "last_sync": good["completed_at"].isoformat() if good else None,
        "error_code": runs[0]["error_code"] if runs else None,
        "accounts_discovered": good["accounts"] if good else 0,
        "cash": "Included in net worth" if good else None,
        "positions": good["positions"] if good else None,
        "data_quality": "BROKER_REPORTED" if good else "UNKNOWN",
        "available": False,
        "external_connection": bool(good),
    }
