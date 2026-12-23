"""Fosun Wealth OpenAPI: account, cash and holdings reads only.

Independent client for the documented session protocol. The path allowlist is the
trading boundary: order, wealth-product and subscription endpoints cannot be called.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from apps.api.services.fosun_config import FosunUnavailable

SESSION_PATH = "/api/v1/auth/SessionCreate"
ACCOUNTS_PATH = "/api/v1/account/Accounts"
CASH_PATH = "/api/v1/portfolio/CashSummary"
HOLDINGS_PATH = "/api/v1/portfolio/Holdings"
READ_PATHS = frozenset({ACCOUNTS_PATH, CASH_PATH, HOLDINGS_PATH})
STOCK_PRODUCTS = {5, 6, 7}
CURRENCIES = {"HKD", "USD", "CNH"}
PAGE, MAX_PAGES, MAX_ACCOUNTS, MAX_BYTES = 100, 20, 10, 5_000_000
ERRORS = {
    40001: "FOSUN_API_KEY_INVALID",
    40002: "FOSUN_SIGNATURE_REJECTED",
    40003: "FOSUN_CLOCK_MISMATCH",
    40005: "FOSUN_API_KEY_DISABLED",
    40009: "FOSUN_SESSION_EXPIRED",
    40100: "FOSUN_NOT_AUTHORIZED",
    42901: "FOSUN_RATE_LIMITED",
    60002: "FOSUN_ACCOUNT_NOT_FOUND",
}


@dataclass(frozen=True)
class Holding:
    symbol: str
    name: str
    exchange: str
    currency: str
    quantity: Decimal
    average_cost: Decimal | None
    price: Decimal | None


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: str
    holdings: tuple[Holding, ...]
    cash: tuple[tuple[str, Decimal], ...]


@dataclass(frozen=True)
class Snapshot:
    as_of: datetime
    accounts: tuple[AccountSnapshot, ...]
    # Items that exist but cannot be valued here yet, such as options.
    unsupported: tuple[str, ...]


def _b64(data):
    return base64.b64encode(data).decode()


def _unb64(value):
    try:
        return base64.b64decode(value, validate=True)
    except (TypeError, ValueError, binascii.Error):
        raise FosunUnavailable("FOSUN_INVALID_RESPONSE") from None


def _decimal(value, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError
        return number
    except (ArithmeticError, ValueError):
        raise FosunUnavailable("FOSUN_INVALID_NUMBER") from None


def _currency(value):
    if value not in CURRENCIES:
        raise FosunUnavailable("FOSUN_UNKNOWN_CURRENCY")
    return value


def _positive(value):
    number = _decimal(value, optional=True)
    return number if number and number > 0 else None


def symbol_for(market, code):
    """Symbols follow the convention used by the market data adapter."""
    market, code = str(market or "").lower(), str(code or "").strip().upper()
    if market == "hk" and re.fullmatch(r"\d{1,5}", code):
        return str(int(code)).zfill(4) + ".HK", "HK"
    if market == "us" and re.fullmatch(r"[A-Z]{1,6}([.\-][A-Z]{1,2})?", code):
        return code.replace(".", "-"), "US"
    if market in {"sh", "sz"} and re.fullmatch(r"\d{6}", code):
        return code + (".SS" if market == "sh" else ".SZ"), market.upper()
    return None


class FosunReader:
    """One short-lived session. Keep the instance for a single sync only."""

    def __init__(self, credentials, transport=None):
        self._credentials = credentials
        self._session = self._sign_key = self._encrypt_key = None
        self._http = httpx.Client(
            base_url=credentials.base_url,
            timeout=httpx.Timeout(20, connect=5),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._http.close()

    def _post(self, path, body, headers):
        try:
            response = self._http.post(
                path,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-API-Key": self._credentials.api_key,
                    "X-Request-Id": str(uuid4()),
                    "X-Lang": "zhCn",
                    **headers,
                },
            )
        except httpx.HTTPError:
            raise FosunUnavailable("FOSUN_CONNECTION_FAILED") from None
        if len(response.content) > MAX_BYTES:
            raise FosunUnavailable("FOSUN_INVALID_RESPONSE")
        try:
            payload = json.loads(response.content, parse_float=Decimal)
        except ValueError:
            # A blocked IP address is normally answered without a JSON body.
            raise FosunUnavailable(
                "FOSUN_ACCESS_DENIED_CHECK_IP"
                if response.status_code in (401, 403)
                else "FOSUN_INVALID_RESPONSE"
            ) from None
        if not isinstance(payload, dict):
            raise FosunUnavailable("FOSUN_INVALID_RESPONSE")
        return response, payload

    @staticmethod
    def _data(result):
        if not isinstance(result, dict):
            raise FosunUnavailable("FOSUN_INVALID_RESPONSE")
        code = result.get("code")
        if code != 0 or isinstance(code, bool):
            raise FosunUnavailable(ERRORS.get(code, "FOSUN_REQUEST_REJECTED"))
        if not isinstance(result.get("data"), dict):
            raise FosunUnavailable("FOSUN_INVALID_RESPONSE")
        return result["data"]

    def _open_session(self):
        ephemeral = ec.generate_private_key(ec.SECP384R1())
        point = ephemeral.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        nonce = os.urandom(32)
        signature = self._credentials.client_key.sign(point + nonce, ec.ECDSA(hashes.SHA256()))
        body = json.dumps(
            {"apiKey": self._credentials.api_key, "clientTempPublicKey": _b64(point)}
        ).encode()
        response, payload = self._post(
            SESSION_PATH,
            body,
            {
                "X-Timestamp": str(int(time.time() * 1000)),
                "X-Nonce": _b64(nonce),
                "X-Signature": _b64(signature),
            },
        )
        data = self._data(payload["content"] if "encrypted" in payload else payload)
        server_point = _unb64(data.get("serverTempPublicKey"))
        server_nonce = _unb64(response.headers.get("X-Nonce"))
        try:
            # Proves the reply came from Fosun, not only from a valid TLS endpoint.
            self._credentials.server_key.verify(
                _unb64(response.headers.get("X-Signature")),
                server_point + server_nonce,
                ec.ECDSA(hashes.SHA256()),
            )
            server_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), server_point)
            shared = ephemeral.exchange(ec.ECDH(), server_key)
        except (InvalidSignature, ValueError):
            raise FosunUnavailable("FOSUN_SERVER_IDENTITY_FAILED") from None
        keys = HKDF(hashes.SHA256(), 64, nonce + server_nonce, b"session-derivation").derive(shared)
        self._encrypt_key, self._sign_key = keys[:32], keys[32:]
        self._session = data.get("sessionId")
        if not isinstance(self._session, str) or not re.fullmatch(r"[\x21-\x7e]+", self._session):
            raise FosunUnavailable("FOSUN_INVALID_RESPONSE")

    def _read(self, path, data):
        if path not in READ_PATHS:
            raise FosunUnavailable("FOSUN_READ_ONLY")
        if not self._session:
            self._open_session()
        stamp, nonce = str(int(time.time() * 1000)), uuid4().hex
        aad = f"X-session:{self._session}|X-timestamp:{stamp}|X-nonce:{nonce}".encode()
        cipher, iv = AESGCM(self._encrypt_key), os.urandom(12)
        sealed = cipher.encrypt(iv, json.dumps(data).encode(), aad)
        body = json.dumps(
            {
                "encrypted": True,
                "iv": _b64(iv),
                "tag": _b64(sealed[-16:]),
                "content": _b64(sealed[:-16]),
            }
        ).encode()
        digest = hashlib.sha256(body).hexdigest()
        canonical = "\n".join(("POST", path, "", stamp, nonce, digest)).encode()
        _, payload = self._post(
            path,
            body,
            {
                "X-Session": self._session,
                "X-Timestamp": stamp,
                "X-Nonce": nonce,
                "X-Signature": _b64(hmac.new(self._sign_key, canonical, hashlib.sha256).digest()),
            },
        )
        if payload.get("encrypted") is True:
            try:
                plain = cipher.decrypt(
                    _unb64(payload.get("iv")),
                    _unb64(payload.get("content")) + _unb64(payload.get("tag")),
                    aad,
                )
                result = json.loads(plain, parse_float=Decimal)
            except (InvalidTag, ValueError) as exc:
                if isinstance(exc, FosunUnavailable):
                    raise
                raise FosunUnavailable("FOSUN_INVALID_RESPONSE") from None
            return self._data(result)
        # Errors may arrive unencrypted; account data must not.
        self._data(payload.get("content") if "encrypted" in payload else payload)
        raise FosunUnavailable("FOSUN_UNENCRYPTED_RESPONSE")

    def _holdings(self, scope):
        rows = []
        for _ in range(MAX_PAGES):
            data = self._read(HOLDINGS_PATH, {**scope, "start": len(rows), "count": PAGE})
            page, total = data.get("list") or [], data.get("total")
            if not isinstance(page, list) or not isinstance(total, int) or total < 0:
                raise FosunUnavailable("FOSUN_INVALID_RESPONSE")
            rows += page
            if len(rows) == total:
                return rows
            if not page or len(rows) > total:
                raise FosunUnavailable("FOSUN_INCOMPLETE_HOLDINGS")
        raise FosunUnavailable("FOSUN_INCOMPLETE_HOLDINGS")

    def _cash(self, scope):
        rows = self._read(CASH_PATH, scope).get("breakdown")
        if not isinstance(rows, list) or not rows:
            raise FosunUnavailable("FOSUN_CASH_UNAVAILABLE")
        cash = [(_currency(r.get("currency")), _decimal(r.get("ledgerBalance"))) for r in rows]
        if len({c for c, _ in cash}) != len(cash):
            raise FosunUnavailable("FOSUN_DUPLICATE_CASH")
        return cash

    def snapshot(self):
        data = self._read(ACCOUNTS_PATH, {})
        listed = data.get("subAccounts")
        if not isinstance(listed, list) or not 0 < len(listed) <= MAX_ACCOUNTS:
            raise FosunUnavailable("FOSUN_ACCOUNTS_UNAVAILABLE")
        ids = {}
        for row in listed:
            kind, ref = row.get("subAccountType"), row.get("subAccountId")
            if kind not in (0, 1, 2) or not isinstance(ref, str) or not ref or ref in ids:
                raise FosunUnavailable("FOSUN_ACCOUNTS_UNAVAILABLE")
            ids[ref] = kind
        main = [ref for ref, kind in ids.items() if kind == 0]
        if not main:
            raise FosunUnavailable("FOSUN_ACCOUNTS_UNAVAILABLE")
        accounts, unsupported = [], []
        for ref in main:
            holdings = []
            for row in self._holdings({"subAccountId": ref}):
                quantity = _decimal(row.get("quantity"))
                if quantity == 0:
                    continue
                identity = symbol_for(row.get("marketCode"), row.get("stockCode"))
                product = row.get("productType")
                if quantity < 0 or not identity or product not in STOCK_PRODUCTS | {None}:
                    unsupported.append(str(row.get("stockCode") or "unknown")[:40])
                    continue
                holdings.append(
                    Holding(
                        symbol=identity[0],
                        name=str(row.get("name") or identity[0])[:200],
                        exchange=identity[1],
                        currency=_currency(row.get("currency")),
                        quantity=quantity,
                        average_cost=_positive(row.get("avgCost")),
                        price=_positive(row.get("price")),
                    )
                )
            if len({(h.symbol, h.currency) for h in holdings}) != len(holdings):
                raise FosunUnavailable("FOSUN_DUPLICATE_HOLDING")
            accounts.append(
                AccountSnapshot(ref, tuple(holdings), tuple(self._cash({"subAccountId": ref})))
            )
        # An options account is checked so its value is never silently left out.
        for ref in (r for r, kind in ids.items() if kind == 1):
            scope = {"subAccountId": main[0], "applyAccountId": ref}
            if self._holdings({**scope, "subAccountClass": 9}) or any(
                amount for _, amount in self._cash(scope)
            ):
                unsupported.append("OPTIONS_ACCOUNT")
        return Snapshot(datetime.now(timezone.utc), tuple(accounts), tuple(unsupported))
