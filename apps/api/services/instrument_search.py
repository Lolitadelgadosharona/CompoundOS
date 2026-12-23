"""Search as you type. Suggestions only: nothing is saved until the Owner picks one."""

from __future__ import annotations

import json
import re

import httpx

from apps.api.services import launch_providers
from apps.api.services.instrument_resolver import InstrumentUnavailable
from apps.api.services.owner_preview import enabled as preview_enabled

LIMIT = 8
CHINESE = re.compile(r"[\u3400-\u9fff]")
TYPES = {"EQUITY": "STOCK", "ETF": "ETF", "MUTUALFUND": "FUND"}


def _chinese_names(query):
    """Eastmoney's public name search. It knows Chinese names; Yahoo does not."""
    try:
        response = httpx.get(
            "https://searchapi.eastmoney.com/api/suggest/get",
            params={"input": query, "type": "14", "count": "30"},
            timeout=6,
            follow_redirects=False,
            headers={"User-Agent": "CompoundOS/0.2 personal-analysis"},
        )
        response.raise_for_status()
        rows = response.json()["QuotationCodeTable"]["Data"] or []
        return [r for r in map(_from_eastmoney, rows) if r]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise InstrumentUnavailable("Search is unavailable now. Try again later.") from None


def _from_eastmoney(row):
    """The same listing under Yahoo's symbol, or None when there is no such listing."""
    code, market, kind = str(row["Code"]), str(row["MktNum"]), row["SecurityTypeName"]
    if market in {"105", "106", "107"}:
        symbol, exchange = code.replace("_", "-").replace(".", "-"), "US"
    elif market == "116" and re.fullmatch(r"0\d{4}", code):
        # Hong Kong codes from 10000 up are mostly warrants and RMB counters.
        symbol, exchange = f"{int(code):04d}.HK", "Hong Kong"
    elif market == "1" and re.fullmatch(r"[569]\d{5}", code):
        symbol, exchange = code + ".SS", "Shanghai"
    elif market == "0" and re.fullmatch(r"[0123]\d{5}", code):
        symbol, exchange = code + ".SZ", "Shenzhen"
    else:
        return None
    if kind in {"指数", "板块", "债券"}:
        return None
    fund = kind == "基金" or "ETF" in row["Name"]
    return {
        "symbol": symbol,
        "name": row["Name"],
        "exchange": exchange,
        "type": "ETF" if fund else "STOCK",
    }


def _yahoo(query):
    provider = launch_providers.get_instrument_provider()
    if provider.name != "yahoo_public":
        return [
            {
                "symbol": i.provider_id,
                "name": i.name,
                "exchange": i.exchange,
                "type": i.asset_type,
            }
            for i in provider.search(query)
        ]
    data = provider._get(
        "/v1/finance/search", {"q": query, "quotesCount": 12, "newsCount": 0}
    )
    return [
        {
            "symbol": q["symbol"],
            "name": q.get("longname") or q.get("shortname"),
            "exchange": q.get("exchDisp") or q.get("exchange") or "",
            "type": TYPES[q["quoteType"]],
        }
        for q in data.get("quotes", [])
        if q.get("quoteType") in TYPES
        and q.get("symbol")
        and (q.get("longname") or q.get("shortname"))
    ]


def _pinyin(query):
    """Tencent's public search knows Chinese names by their pinyin, such as "maotai"."""
    try:
        response = httpx.get(
            "https://smartbox.gtimg.cn/s3/",
            params={"v": "2", "q": query, "t": "all"},
            timeout=6,
            follow_redirects=False,
            headers={"User-Agent": "CompoundOS/0.2 personal-analysis"},
        )
        response.raise_for_status()
        # v_hint="sh~600519~name~initials~type^..." with names as \\uXXXX
        rows = json.loads(response.text.strip().rstrip(";").removeprefix("v_hint="))
        return [r for r in map(_from_tencent, rows.split("^")) if r]
    except (httpx.HTTPError, ValueError):
        raise InstrumentUnavailable("Search is unavailable now. Try again later.") from None


def _from_tencent(row):
    parts = row.split("~")
    if len(parts) < 5:
        return None
    market, code, name, _, kind = parts[:5]
    fund = "ETF" in kind or "LOF" in kind or "ETF" in name.upper()
    if not (fund or kind.startswith("GP")):
        return None
    if market == "us":
        symbol, exchange = code.rsplit(".", 1)[0].upper().replace(".", "-"), "US"
    elif market == "hk" and re.fullmatch(r"0\d{4}", code):
        symbol, exchange = f"{int(code):04d}.HK", "Hong Kong"
    elif market in {"sh", "sz"}:
        symbol = code + (".SS" if market == "sh" else ".SZ")
        exchange = "Shanghai" if market == "sh" else "Shenzhen"
    else:
        return None
    return {
        "symbol": symbol,
        "name": name,
        "exchange": exchange,
        "type": "ETF" if fund else "STOCK",
    }


def suggest(query):
    query = query.strip()
    if not query:
        return []
    if preview_enabled():
        return _yahoo(query)[:LIMIT]
    if CHINESE.search(query):
        return _chinese_names(query)[:LIMIT]
    found = _yahoo(query)
    # An input method separates syllables with a space or an apostrophe.
    letters = re.sub(r"[\s'’]", "", query)
    if not found and letters.isascii() and letters.isalpha():
        found = _pinyin(letters.lower())
    return found[:LIMIT]
