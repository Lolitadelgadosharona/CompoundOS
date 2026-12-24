"""Rebalancing arithmetic for the Owner's own targets. Never places or prepares orders."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

from apps.api.services.contribution_engine import CENT, contribution_plan
from apps.api.services.launch_investment import configuration, evaluate, policy, policy_inputs
from apps.api.services.valuation import load_valuation

D = Decimal


def _pct(value):
    return str(value.quantize(CENT))


def split(current, weights, total, monthly, band, reserve_pct=0):
    """Pure arithmetic. `current` holds every asset, `weights` only those with a target.

    Selling is limited to holdings more than `band` points over target, down to the
    target itself. Proceeds go to holdings below target; existing cash is not used.
    """
    over = {
        k: current.get(k, D(0)) - total * w / 100
        for k, w in weights.items()
        if total and current.get(k, D(0)) / total * 100 - w > band
    }
    sells = {k: v.quantize(CENT, rounding=ROUND_DOWN) for k, v in over.items()}
    after = {k: v - sells.get(k, D(0)) for k, v in current.items()}
    buys = {}
    if sells:
        plan = contribution_plan(
            after, weights, sum(sells.values()), total, reserve_pct, existing_cash=True
        )
        buys = {r["asset_id"]: D(r["buy_amount"]) for r in plan["rows"] if D(r["buy_amount"])}
    # New money that would bring the most overweight holding back to target, prices unchanged.
    needed = max(
        [current.get(k, D(0)) * 100 / weights[k] - total for k in over] or [D(0)]
    )
    months = (
        int((needed / monthly).to_integral_value(rounding=ROUND_CEILING))
        if over and monthly
        else None
    )
    out_of_range = [
        k
        for k, w in weights.items()
        if total and abs(current.get(k, D(0)) / total * 100 - w) > band
    ]
    return {"sells": sells, "buys": buys, "months": months, "out_of_range": out_of_range}


def rebalance(session, hid, band=D(5), now=None):
    now = now or datetime.now(timezone.utc)
    config = configuration(session, hid)
    # Same data quality and policy checks as the monthly contribution plan.
    evidence = evaluate(session, hid, config, now)
    valuation = load_valuation(session, hid, now)
    thresholds, prohibited, _ = policy_inputs(session, policy(session, hid))
    total = valuation.total()
    current, names = {}, {}
    for e in valuation.positions():
        key = str(e["asset_id"])
        current[key] = current.get(key, D(0)) + e["base_value"]
        names[key] = e.get("symbol") or e.get("name")
    plan = evidence["plan"]
    names.update({r["asset_id"]: r["symbol"] for r in plan["rows"]})
    weights = {t["asset_id"]: D(str(t["weight"])) for t in config["settings"]["targets"]}
    result = split(
        current,
        weights,
        total,
        D(plan["new_capital"]),
        band,
        thresholds.get("min_cash_reserve_pct", 0),
    )
    monthly = {r["asset_id"]: D(r["buy_amount"]) for r in plan["rows"]}
    rows, warnings = [], []
    after = {
        k: current.get(k, D(0)) - result["sells"].get(k, D(0)) + result["buys"].get(k, D(0))
        for k in {*current, *weights}
    }
    invested = sum(after.values())
    limit = thresholds.get("max_single_position_pct")
    for k in sorted({*current, *weights}, key=lambda k: names[k] or ""):
        value = current.get(k, D(0))
        weight = value / total * 100 if total else D(0)
        rows.append(
            {
                "symbol": names[k],
                "value": str(value.quantize(CENT)),
                "weight_pct": _pct(weight),
                "target_pct": _pct(weights[k]) if k in weights else None,
                "drift_points": _pct(weight - weights[k]) if k in weights else None,
                "out_of_range": k in result["out_of_range"],
                "new_money_buy": str(monthly.get(k, D(0))),
                "sell": str(result["sells"].get(k, D(0))),
                "buy": str(result["buys"].get(k, D(0))),
            }
        )
        if result["buys"].get(k) and names[k] in prohibited:
            warnings.append(f"Your policy prohibits buying {names[k]}.")
        if limit is not None and invested and after[k] / invested * 100 > limit:
            warnings.append(
                f"{names[k]} would still be {_pct(after[k] / invested * 100)}% of holdings, "
                f"above your {limit}% limit."
            )
    unplanned = [r["symbol"] for r in rows if r["target_pct"] is None]
    if unplanned:
        warnings.append(
            "No target is set for " + ", ".join(unplanned) + ", so nothing is suggested for them."
        )
    findings = list(evidence["policy"]["findings"])
    for f in evidence["guardian"]["findings"]:
        detail = f["detail"]
        findings.append(
            detail if isinstance(detail, str) else str(detail.get("check_type", "Guardian check"))
        )
    for i, finding in enumerate(findings):
        for k, name in names.items():
            findings[i] = findings[i].replace(k, str(name))
    return {
        "as_of": now.isoformat(),
        "base_currency": valuation.base_currency,
        "total_value": str(total.quantize(CENT)),
        "cash_value": str(valuation.total("cash").quantize(CENT)),
        "band_points": str(band),
        "status": "OUT_OF_RANGE" if result["out_of_range"] else "IN_RANGE",
        "rows": rows,
        "monthly_new_money": plan["new_capital"],
        "months_of_new_money": result["months"],
        "warnings": warnings,
        "policy_findings": list(dict.fromkeys(findings)),
        "execution": "MANUAL",
    }


def exploration_limit(session, hid):
    """The Owner's published cap on exploratory money, if there is one."""
    return policy_limit(session, hid, "exploration_capital_limit")


def policy_limit(session, hid, rule_type):
    try:
        thresholds, _, _ = policy_inputs(session, policy(session, hid))
    except ValueError:
        return None
    value = thresholds.get(rule_type)
    return str(value) if value is not None else None
