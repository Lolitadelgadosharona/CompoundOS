"""A daily look through US-listed companies for Claude to review. No AI and no orders here.

Every company that files with the SEC is checked for growing sales, profit and cash flow.
The shares of those that pass are then checked for a trend that has just started, or for
strong long-term growth. A trend is arithmetic on past prices and does not predict.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

from apps.api.services import growth_screen, launch_providers

D = Decimal
TICKERS = "https://www.sec.gov/files/company_tickers_exchange.json"
INDEXES = ("VOO", "QQQ")
BATCH, WORKERS = 20, 3
# A floor for business quality, not an investment rule.
FLOOR = {
    "min_revenue_musd": D(300),
    "min_annual_growth_pct": D(5),
    "min_quarter_growth_pct": D(5),
    "require_profit": True,
}
LOWEST_PRICE = 5
PER_GROUP = 5


def _average(closes, days, ago=0):
    end = len(closes) - ago
    return sum(closes[end - days : end]) / days


def trend(closes):
    """Trend facts from about a year of daily closes, or None when there are too few.

    `signal` is NEW_UPTREND when the 50-day average rose above the 200-day average within
    the last 20 trading days, NEW_HIGH for the first one-year high in two months, UPTREND
    when the price is simply above both averages, and otherwise NONE.
    """
    if len(closes) < 240 or min(closes) <= 0:
        return None
    price, fast, slow = closes[-1], _average(closes, 50), _average(closes, 200)
    signal = "NONE"
    if price > fast > slow:
        signal = "UPTREND"
        if _average(closes, 50, 20) <= _average(closes, 200, 20):
            signal = "NEW_UPTREND"
        elif max(closes[-5:]) >= max(closes) and max(closes[-45:-5]) < max(closes[:-45]):
            signal = "NEW_HIGH"
    return {
        "signal": signal,
        "above_200_day_average_pct": round((price / slow - 1) * 100, 1),
        "below_year_high_pct": round((1 - price / max(closes)) * 100, 1),
        "six_month_change_pct": round((price / closes[-126] - 1) * 100, 1),
    }


def choose(companies, trends, growth, skip=()):
    """Up to five new trends and five strong growers in an uptrend, best growth first.

    `companies` is sorted by slowest growth rate. `skip` holds symbols reviewed recently, so
    that each day brings different companies.
    """
    fresh, lasting = [], []
    for row in companies:
        facts = trends.get(row["symbol"])
        if not facts or row["symbol"] in skip:
            continue
        if facts["signal"] in ("NEW_UPTREND", "NEW_HIGH"):
            fresh.append({**row, "trend": facts})
        elif facts["signal"] == "UPTREND" and (
            min(row["annual_growth_pct"], row["previous_growth_pct"])
            >= growth["min_annual_growth_pct"]
            and row["quarter_growth_pct"] >= growth["min_quarter_growth_pct"]
            and row["revenue"] >= growth["min_revenue_musd"] * 1_000_000
        ):
            lasting.append({**row, "trend": facts})
    return fresh, lasting


def scan(growth, skip=(), today=None, transport=None):
    """The day's candidates with trend and filing facts. `growth` is the Owner's screen."""
    year, quarter = growth_screen.periods(today or datetime.now(timezone.utc).date())
    with growth_screen.sec_client(transport) as client, ThreadPoolExecutor(5) as pool:
        listed = {}
        table = growth_screen.fetch_json(client, TICKERS)
        for values in table["data"]:
            row = dict(zip(table["fields"], values))
            if growth_screen.is_common(row["ticker"], row["exchange"]):
                listed.setdefault(row["cik"], row["ticker"])
        frames = growth_screen.load_frames(client, pool, year, quarter)
        passed, checked = growth_screen.select(frames, year, quarter, FLOOR)
        companies = [{**r, "symbol": listed[r["cik"]]} for r in passed if r["cik"] in listed]
        closes = daily_closes([*INDEXES, *(r["symbol"] for r in companies)])
        trends = {s: trend(c) for s, c in closes.items() if c and c[-1] >= LOWEST_PRICE}

        picked = []
        for group in choose(companies, trends, growth, skip):
            # Some are dropped here, such as banks, so look at more than are needed.
            found = pool.map(lambda r: growth_screen.add_profile(client, r), group[: PER_GROUP * 3])
            picked += [r for r in found if r][:PER_GROUP]
        rows = list(pool.map(growth_screen.add_prices, picked))
    return {
        "companies_listed": len(listed),
        "companies_checked": checked,
        "companies_passed": len(companies),
        "prices_found": len(closes),
        "new_trends": sum(
            bool(trends.get(r["symbol"]))
            and trends[r["symbol"]]["signal"] in ("NEW_UPTREND", "NEW_HIGH")
            for r in companies
        ),
        "indexes": {s: trends.get(s) for s in INDEXES},
        "rows": rows,
    }


def daily_closes(symbols):
    """A year of closes for many US symbols, a few requests at a time.

    A failed request leaves its symbols out; the count of prices found is shown.
    """

    def load(batch):
        try:
            return launch_providers.get_closes(batch)
        except ValueError:
            return {}

    batches = [symbols[i : i + BATCH] for i in range(0, len(symbols), BATCH)]
    with ThreadPoolExecutor(WORKERS) as pool:
        found = {}
        for part in pool.map(load, batches):
            found.update(part)
    return found
