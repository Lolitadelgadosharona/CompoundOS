"""Pure wealth-goal arithmetic. Decimal only; no I/O.

Projections are arithmetic on an Owner assumption, not a forecast.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

D = Decimal
ZERO = D(0)
MAX_MONTHS = 1200
# A single-period move this large usually means an unrecorded deposit or holding.
JUMP = D("0.20")


def months_between(start: date, end: date) -> int:
    """Whole months remaining, never negative."""
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    return max(0, months)


def add_months(start: date, months: int) -> date:
    index = start.year * 12 + start.month - 1 + months
    year, month = divmod(index, 12)
    # Day 28 exists in every month; month precision is all a projection supports.
    return date(year, month + 1, min(start.day, 28))


def _growth(annual_pct: Decimal, months: int) -> tuple[Decimal, Decimal]:
    """Growth of 1, and future value of 1 paid at each month end."""
    if annual_pct == 0:
        return D(1), D(months)
    monthly = (1 + annual_pct / 100) ** (D(1) / 12) - 1
    growth = (1 + monthly) ** months
    return growth, (growth - 1) / monthly


def project(current: Decimal, monthly: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    growth, annuity = _growth(annual_pct, months)
    return current * growth + monthly * annuity


def required_monthly(
    current: Decimal, target: Decimal, annual_pct: Decimal, months: int
) -> Decimal | None:
    if months <= 0:
        return None
    growth, annuity = _growth(annual_pct, months)
    return max(ZERO, (target - current * growth) / annuity)


def months_to_target(
    current: Decimal, target: Decimal, monthly: Decimal, annual_pct: Decimal
) -> int | None:
    """Smallest whole month count, or None if not reached within 100 years."""
    if current >= target:
        return 0
    if project(current, monthly, annual_pct, MAX_MONTHS) < target:
        return None
    low, high = 0, MAX_MONTHS
    while high - low > 1:
        middle = (low + high) // 2
        if project(current, monthly, annual_pct, middle) >= target:
            high = middle
        else:
            low = middle
    return high


def required_return(
    current: Decimal, target: Decimal, monthly: Decimal, months: int
) -> Decimal | None:
    """Annual % needed with the planned contributions; None if above 100% a year."""
    if months <= 0:
        return None
    if project(current, monthly, ZERO, months) >= target:
        return ZERO
    if project(current, monthly, D(100), months) < target:
        return None
    low, high = ZERO, D(100)
    for _ in range(40):
        middle = (low + high) / 2
        if project(current, monthly, middle, months) >= target:
            high = middle
        else:
            low = middle
    return high


@dataclass(frozen=True)
class Point:
    as_of: datetime
    value: Decimal


@dataclass(frozen=True)
class Flow:
    """Signed: money added is positive, money taken out is negative."""

    at: datetime
    amount: Decimal


def performance(points: list[Point], flows: list[Flow]) -> dict | None:
    """Chained Modified Dietz between consecutive valuations.

    Approximates a time-weighted return: contributions never count as gains.
    None when there is no measurable period.
    """
    points = sorted(points, key=lambda p: p.as_of)
    if len(points) < 2 or points[0].as_of == points[-1].as_of:
        return None
    index = peak = D(1)
    max_drawdown = ZERO
    jumps = []
    for start, end in zip(points, points[1:]):
        span = D(str((end.as_of - start.as_of).total_seconds()))
        if span <= 0:
            continue
        inside = [f for f in flows if start.as_of < f.at <= end.as_of]
        net = sum((f.amount for f in inside), ZERO)
        weighted = sum(
            (f.amount * D(str((end.as_of - f.at).total_seconds())) / span for f in inside), ZERO
        )
        capital = start.value + weighted
        if capital <= 0:
            return None
        change = (end.value - start.value - net) / capital
        if abs(change) > JUMP:
            jumps.append(end.as_of)
        index *= 1 + change
        peak = max(peak, index)
        if peak > 0:
            max_drawdown = max(max_drawdown, 1 - index / peak)
    first, last = points[0], points[-1]
    contributed = sum((f.amount for f in flows if first.as_of < f.at <= last.as_of), ZERO)
    days = (last.as_of - first.as_of).days
    annualized = None
    if days >= 365 and index > 0:
        annualized = (index ** (D(365) / days) - 1) * 100
    return {
        "since": first.as_of,
        "until": last.as_of,
        "days": days,
        "start_value": first.value,
        "end_value": last.value,
        "net_contributions": contributed,
        "gain": last.value - first.value - contributed,
        "return_pct": (index - 1) * 100,
        "annualized_return_pct": annualized,
        "current_drawdown_pct": (1 - index / peak) * 100,
        "max_drawdown_pct": max_drawdown * 100,
        "jumps": jumps,
    }
