"""US growth screen on company filings. A research list, not a recommendation to buy.

Figures are company-reported XBRL facts from the SEC's public data service. The rules
are fixed arithmetic the Owner can see and change; no AI model takes part, and no
household data leaves CompoundOS.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
from sqlalchemy import text

from apps.api.services import launch_providers
from apps.api.services.launch_investment import audit, encoded, lock_household

D = Decimal
SEC = "https://data.sec.gov"
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax")
EXCHANGES = {"Nasdaq", "NYSE"}
LIMIT, LOOKUPS, WORKERS = 20, 80, 5
# A starting point the Owner can change, not an investment rule.
DEFAULTS = {
    "min_revenue_musd": D(500),
    "min_annual_growth_pct": D(15),
    "min_quarter_growth_pct": D(10),
    "require_profit": True,
}


def rules(saved=None):
    """Rules of an earlier screen as numbers, or the defaults."""
    return {
        k: v if isinstance(v, bool) else D(str(v)) for k, v in {**DEFAULTS, **(saved or {})}.items()
    }


class ScreenUnavailable(ValueError):
    pass


def periods(today):
    """Latest year and quarter that most companies have already filed."""
    year = today.year - (1 if today >= date(today.year, 4, 10) else 2)
    y, q = today.year, (today.month - 1) // 3 + 1
    while True:
        q -= 1
        if q == 0:
            y, q = y - 1, 4
        end = date(y + q // 4, q * 3 % 12 + 1, 1) - timedelta(days=1)
        if today - end >= timedelta(days=50):
            return year, (y, q)


def _get(client, path, optional=False):
    try:
        response = client.get(SEC + path)
        if optional and response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json(parse_float=D)
    except (httpx.HTTPError, ValueError):
        raise ScreenUnavailable("SEC data is unavailable now. Try again later.") from None


def fetch_json(client, url):
    """One public SEC file outside the data service."""
    try:
        response = client.get(url)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise ScreenUnavailable("SEC data is unavailable now. Try again later.") from None


def _yearly_steps(rows):
    """Values one year apart, newest first. None when a period is missing or irregular."""
    if any(r is None for r in rows):
        return None
    ends = [date.fromisoformat(r["end"]) for r in rows]
    if any(not 350 <= (a - b).days <= 380 for a, b in zip(ends, ends[1:])):
        return None
    return [D(r["val"]) for r in rows]


def _growth(values):
    if not values or any(v <= 0 for v in values):
        return None
    return [(a / b - 1) * 100 for a, b in zip(values, values[1:])]


def select(frames, year, quarter, criteria):
    """Pure rules over {(concept, period): {cik: row}}. Sorted by the slowest growth rate,
    so one exceptional year cannot carry a company to the top."""

    def series(cik, keys):
        for concept in REVENUE:
            values = _yearly_steps([frames.get((concept, k), {}).get(cik) for k in keys])
            if values:
                return values, frames[(concept, keys[0])][cik]
        return None, None

    years = [f"CY{year - n}" for n in range(3)]
    y, q = quarter
    previous = (y - 1, 4) if q == 1 else (y, q - 1)
    quarters = [(f"CY{a}Q{b}", f"CY{a - 1}Q{b}") for a, b in (quarter, previous)]
    ciks = {c for concept in REVENUE for c in frames.get((concept, years[0]), {})}
    passed = []
    for cik in ciks:
        revenue, latest = series(cik, years)
        annual = _growth(revenue)
        recent = row = None
        for keys in quarters:
            values, row = series(cik, keys)
            recent = _growth(values)
            if recent:
                break
        income = frames.get(("NetIncomeLoss", years[0]), {}).get(cik)
        cash = frames.get(("NetCashProvidedByUsedInOperatingActivities", years[0]), {}).get(cik)
        if (
            not annual
            or not recent
            or not income
            or not cash
            or revenue[0] < criteria["min_revenue_musd"] * 1_000_000
            or min(annual) < criteria["min_annual_growth_pct"]
            or recent[0] < criteria["min_quarter_growth_pct"]
            or cash["val"] <= 0
            or (criteria["require_profit"] and income["val"] <= 0)
        ):
            continue
        margin = D(income["val"]) / revenue[0] * 100
        shares = None
        for keys in quarters:
            shares = shares or frames.get(
                ("WeightedAverageNumberOfDilutedSharesOutstanding", keys[0]), {}
            ).get(cik)
        passed.append(
            {
                "cik": cik,
                "name": latest["entityName"],
                "revenue": revenue[0],
                "year_end": latest["end"],
                "annual_growth_pct": annual[0],
                "previous_growth_pct": annual[1],
                "quarter_growth_pct": recent[0],
                "quarter_end": row["end"],
                # A filing in the wrong unit gives almost nothing; unknown is honest then.
                "net_margin_pct": margin if abs(margin) >= D("0.05") else None,
                "operating_cash_flow": D(cash["val"]),
                "slowest_growth_pct": min(*annual, recent[0]),
                "shares": shares and {"val": D(shares["val"]), "end": shares["end"]},
            }
        )
    passed.sort(key=lambda r: (-r["slowest_growth_pct"], r["cik"]))
    return passed, len(ciks)


def year_facts(history, closes):
    """Price change over a full year, and the largest fall from a peak."""
    peak, fall = closes[0], D(0)
    for c in closes:
        peak = max(peak, c)
        fall = max(fall, (1 - c / peak) * 100)
    return {
        "year_change_pct": (closes[-1] / closes[0] - 1) * 100
        if history["first"] <= history["as_of"] - timedelta(days=350)
        else None,
        "largest_fall_pct": fall,
    }


def price_facts(history, row):
    """One-year price change, largest fall and a rough price-to-sales ratio."""
    closes = [D(str(c)) for c in history["closes"] if c]
    if len(closes) < 2 or history["currency"] != "USD":
        return {}
    facts = {
        "price": history["price"],
        "price_as_of": history["as_of"],
        **year_facts(history, closes),
    }
    shares = row["shares"]
    # A split after the filing would make the share count wrong, so no ratio is shown.
    if shares and not any(s.date() > date.fromisoformat(shares["end"]) for s in history["splits"]):
        ratio = history["price"] * shares["val"] / row["revenue"]
        # Some companies file the share count in thousands, which gives a tiny ratio.
        if ratio >= D("0.05"):
            facts["price_to_sales"] = ratio
    return facts


def _round(value):
    if isinstance(value, D):
        return str(value.quantize(D("0.01")))
    return value.isoformat() if isinstance(value, datetime) else value


def sec_client(transport=None):
    # The SEC asks automated clients to identify themselves; a contact is the Owner's choice.
    contact = os.getenv("COMPOUNDOS_SEC_CONTACT", "").strip()
    agent = "CompoundOS/0.2 personal-analysis" + (f" {contact}" if contact else "")
    return httpx.Client(timeout=20, headers={"User-Agent": agent}, transport=transport)


def load_frames(client, pool, year, quarter):
    """The figures `select` needs, for every company that files with the SEC."""
    y, q = quarter
    previous = (y - 1, 4) if q == 1 else (y, q - 1)
    years = [f"CY{year - n}" for n in range(3)]
    quarters = [f"CY{a - n}Q{b}" for a, b in (quarter, previous) for n in (0, 1)]
    wanted = [(c, p, "USD") for c in REVENUE for p in years + quarters]
    wanted += [
        ("NetIncomeLoss", years[0], "USD"),
        ("NetCashProvidedByUsedInOperatingActivities", years[0], "USD"),
        ("WeightedAverageNumberOfDilutedSharesOutstanding", quarters[0], "shares"),
        ("WeightedAverageNumberOfDilutedSharesOutstanding", quarters[2], "shares"),
    ]

    def frame(item):
        concept, period, unit = item
        data = _get(
            client, f"/api/xbrl/frames/us-gaap/{concept}/{unit}/{period}.json", "Q" in period
        )
        return (concept, period), {r["cik"]: r for r in (data or {}).get("data", [])}

    return dict(pool.map(frame, wanted))


def is_common(ticker, exchange):
    """Common shares only: "-P" and similar suffixes are preferred shares or warrants."""
    return exchange in EXCHANGES and bool(re.fullmatch(r"[A-Z]{1,5}(-[ABC])?", ticker or ""))


def add_profile(client, row):
    """The row with its listing and industry, or None when it does not belong here."""
    data = _get(client, f"/submissions/CIK{row['cik']:010d}.json", True) or {}
    listings = [
        (t, e)
        for t, e in zip(data.get("tickers") or [], data.get("exchanges") or [])
        if is_common(t, e)
    ]
    sic = str(data.get("sic") or "")
    # Banks, insurers, funds and property companies report revenue differently.
    if not listings or not sic or 6000 <= int(sic) <= 6799:
        return None
    state = str(data.get("stateOfIncorporation") or "")
    return {
        **row,
        # Foreign companies often trade as depositary shares, each worth several
        # reported shares, so their share count cannot be matched to the price.
        "shares": row["shares"] if re.fullmatch("[A-Z]{2}", state) else None,
        "symbol": listings[0][0],
        "exchange": listings[0][1],
        "industry": data.get("sicDescription"),
    }


def add_prices(row):
    try:
        facts = price_facts(launch_providers.get_history(row["symbol"]), row)
    except (ValueError, KeyError, TypeError):
        facts = {}
    return {k: _round(v) for k, v in {**row, **facts}.items() if k != "shares"}


def fetch(criteria, today=None, transport=None):
    year, quarter = periods(today or datetime.now(timezone.utc).date())
    with sec_client(transport) as client, ThreadPoolExecutor(WORKERS) as pool:
        frames = load_frames(client, pool, year, quarter)
        passed, universe = select(frames, year, quarter, criteria)
        rows = []
        for start in range(0, min(len(passed), LOOKUPS), LIMIT):
            if len(rows) >= LIMIT:
                break
            batch = passed[start : min(start + LIMIT, LOOKUPS)]
            rows += [r for r in pool.map(lambda r: add_profile(client, r), batch) if r]
        rows = list(pool.map(add_prices, rows[:LIMIT]))
    return {
        "companies_checked": universe,
        "companies_passed": len(passed),
        "fiscal_year": year,
        "quarter": "{}Q{}".format(*quarter),
        "rows": rows,
        "source": "SEC XBRL frames and submissions; prices from the market data provider",
    }


def run(session, hid, criteria, load=fetch):
    result = load(criteria)
    lock_household(session, hid)
    sid = uuid4()
    session.execute(
        text(
            "INSERT INTO growth_screens(id,household_id,criteria,result) "
            "VALUES(:i,:h,CAST(:c AS jsonb),CAST(:r AS jsonb))"
        ),
        {"i": sid, "h": hid, "c": encoded(criteria), "r": encoded(result)},
    )
    audit(session, hid, "growth.screen.run", sid, {"companies_passed": result["companies_passed"]})
    session.commit()
    return latest(session, hid)


def latest(session, hid):
    row = (
        session.execute(
            text(
                "SELECT * FROM growth_screens WHERE household_id=:h "
                "ORDER BY created_at DESC,id DESC LIMIT 1"
            ),
            {"h": hid},
        )
        .mappings()
        .first()
    )
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "created_at": row["created_at"].isoformat(),
        "criteria": row["criteria"],
        **row["result"],
    }
