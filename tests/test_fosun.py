"""Fosun reads against a simulated gateway. Synthetic accounts and test-only keys."""

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from decimal import Decimal as D

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import text

from apps import fosun_cli
from apps.api.services import fosun_adapter as adapter
from apps.api.services import fosun_config, fosun_sync, wealth_goals
from apps.api.services.fosun_config import Credentials, FosunUnavailable
from apps.api.services.valuation import ai_portfolio_context, load_valuation
from tests.test_launch_v1 import provider, setup  # noqa: F401

CLIENT = ec.generate_private_key(ec.SECP384R1())
SERVER = ec.generate_private_key(ec.SECP384R1())
ECDSA = ec.ECDSA(hashes.SHA256())


def b64(data):
    return base64.b64encode(data).decode()


def holding(code="AAPL", market="us", currency="USD", **extra):
    base = {"stockCode": code, "marketCode": market, "currency": currency, "name": "Synthetic"}
    return {**base, "quantity": "10", "avgCost": "90", "price": "100", "productType": 6, **extra}


class Gateway:
    """Checks every signature and speaks the documented encrypted envelope."""

    def __init__(self, holdings=None, cash=None, accounts=None, identity=SERVER):
        self.holdings = [holding()] if holdings is None else holdings
        self.cash = cash or [{"currency": "USD", "ledgerBalance": "500"}]
        self.accounts = accounts or [{"subAccountId": "SYN0001", "subAccountType": 0}]
        self.identity, self.calls, self.error, self.plain = identity, [], None, False
        self.option_holdings = []

    def __call__(self, request):
        path, body = request.url.path, json.loads(request.content)
        self.calls.append(path)
        if path == adapter.SESSION_PATH:
            point = base64.b64decode(body["clientTempPublicKey"])
            nonce = base64.b64decode(request.headers["X-Nonce"])
            CLIENT.public_key().verify(
                base64.b64decode(request.headers["X-Signature"]), point + nonce, ECDSA
            )
            mine, server_nonce = ec.generate_private_key(ec.SECP384R1()), os.urandom(32)
            peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), point)
            keys = HKDF(hashes.SHA256(), 64, nonce + server_nonce, b"session-derivation").derive(
                mine.exchange(ec.ECDH(), peer)
            )
            self.encrypt, self.sign = keys[:32], keys[32:]
            public = mine.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
            return httpx.Response(
                200,
                json={"code": 0, "data": {"sessionId": "s-1", "serverTempPublicKey": b64(public)}},
                headers={
                    "X-Nonce": b64(server_nonce),
                    "X-Signature": b64(self.identity.sign(public + server_nonce, ECDSA)),
                },
            )
        stamp, nonce = request.headers["X-Timestamp"], request.headers["X-Nonce"]
        digest = hashlib.sha256(request.content).hexdigest()
        canonical = f"POST\n{path}\n\n{stamp}\n{nonce}\n{digest}".encode()
        assert request.headers["X-Signature"] == b64(
            hmac.new(self.sign, canonical, hashlib.sha256).digest()
        )
        aad = f"X-session:s-1|X-timestamp:{stamp}|X-nonce:{nonce}".encode()
        sealed = base64.b64decode(body["content"]) + base64.b64decode(body["tag"])
        query = json.loads(
            AESGCM(self.encrypt).decrypt(base64.b64decode(body["iv"]), sealed, aad)
        )
        if self.error:
            return httpx.Response(200, json={"code": self.error, "message": "secret detail"})
        data = self.answer(path, query)
        if self.plain:
            return httpx.Response(200, json={"encrypted": False, "content": data})
        iv = os.urandom(12)
        out = AESGCM(self.encrypt).encrypt(iv, json.dumps(data).encode(), aad)
        envelope = {"iv": b64(iv), "tag": b64(out[-16:]), "content": b64(out[:-16])}
        return httpx.Response(200, json={"encrypted": True, **envelope})

    def answer(self, path, query):
        if path == adapter.ACCOUNTS_PATH:
            data = {"subAccounts": self.accounts}
        elif path == adapter.CASH_PATH:
            option = [{"currency": "USD", "ledgerBalance": "0"}]
            data = {"breakdown": option if "applyAccountId" in query else self.cash}
        else:
            rows = self.option_holdings if query.get("subAccountClass") == 9 else self.holdings
            page = rows[query["start"] : query["start"] + query["count"]]
            data = {"list": page, "total": len(rows)}
        return {"code": 0, "data": data}


def read(gateway):
    credentials = Credentials("https://t.fosunxcz.com", "k", CLIENT, SERVER.public_key())
    with adapter.FosunReader(credentials, httpx.MockTransport(gateway)) as reader:
        return reader.snapshot()


def test_reads_every_page_with_exact_decimals():
    rows = [holding(f"A{chr(65 + i // 26)}{chr(65 + i % 26)}") for i in range(205)]
    rows[0]["quantity"] = 0.1
    gateway = Gateway(rows)
    snapshot = read(gateway)
    held = snapshot.accounts[0].holdings
    assert len(held) == 205 and held[0].quantity == D("0.1")
    assert snapshot.accounts[0].cash == (("USD", D(500)),)
    assert gateway.calls.count(adapter.HOLDINGS_PATH) == 3
    assert set(gateway.calls) <= adapter.READ_PATHS | {adapter.SESSION_PATH}


def test_only_read_paths_can_be_called():
    gateway = Gateway()
    credentials = Credentials("https://t.fosunxcz.com", "k", CLIENT, SERVER.public_key())
    reader = adapter.FosunReader(credentials, httpx.MockTransport(gateway))
    for path in ("trade/OrderCreate", "trade/OrderCancel", "trade/OrderModify", "wealth/Redeem"):
        with pytest.raises(FosunUnavailable, match="FOSUN_READ_ONLY"):
            reader._read("/api/v1/" + path, {})
    assert gateway.calls == []


def test_rejects_an_impostor_and_unencrypted_account_data():
    with pytest.raises(FosunUnavailable, match="FOSUN_SERVER_IDENTITY_FAILED"):
        read(Gateway(identity=ec.generate_private_key(ec.SECP384R1())))
    gateway = Gateway()
    gateway.plain = True
    with pytest.raises(FosunUnavailable, match="FOSUN_UNENCRYPTED_RESPONSE"):
        read(gateway)


def test_errors_never_carry_provider_text():
    gateway = Gateway()
    for code, expected in ((40005, "FOSUN_API_KEY_DISABLED"), (99999, "FOSUN_REQUEST_REJECTED")):
        gateway.error = code
        with pytest.raises(FosunUnavailable) as caught:
            read(gateway)
        assert str(caught.value) == expected
    blocked = httpx.MockTransport(lambda _: httpx.Response(403, text="<html>blocked"))
    credentials = Credentials("https://t.fosunxcz.com", "k", CLIENT, SERVER.public_key())
    assert "'k'" not in repr(credentials)
    with pytest.raises(FosunUnavailable, match="CHECK_IP"):
        adapter.FosunReader(credentials, blocked).snapshot()


def test_symbols_match_market_data_convention():
    assert adapter.symbol_for("hk", "00700") == ("0700.HK", "HK")
    assert adapter.symbol_for("hk", "09988") == ("9988.HK", "HK")
    assert adapter.symbol_for("us", "BRK.B") == ("BRK-B", "US")
    assert adapter.symbol_for("sh", "600519") == ("600519.SS", "SH")
    assert adapter.symbol_for("us", "AAPL260327C125") is None
    assert adapter.symbol_for("xx", "1") is None


def test_unsupported_holdings_are_reported_not_dropped():
    accounts = [
        {"subAccountId": "SYN0001", "subAccountType": 0},
        {"subAccountId": "SYN0002", "subAccountType": 1},
        {"subAccountId": "SYN0003", "subAccountType": 2},
    ]
    gateway = Gateway([holding(), holding("X", quantity="-1"), holding("Y", quantity="0")])
    gateway.accounts, gateway.option_holdings = accounts, [holding(productType=15)]
    snapshot = read(gateway)
    assert snapshot.unsupported == ("X", "OPTIONS_ACCOUNT")
    assert len(snapshot.accounts) == 1  # the simulated account is not real money


def test_credentials_are_refused_in_an_ai_session(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPOUNDOS_FOSUN_DIR", str(tmp_path))
    monkeypatch.setenv("CLAUDECODE", "1")
    for call in (
        fosun_config.generate_keys,
        fosun_config.load_credentials,
        lambda: fosun_config.save_connection("https://a.fosunxcz.com", "k", "x"),
    ):
        with pytest.raises(FosunUnavailable, match="FOSUN_AI_SESSION_BLOCKED"):
            call()
    assert list(tmp_path.iterdir()) == []
    assert fosun_cli.run("fosun-keygen") == 1


def test_owner_setup_keeps_secrets_out_of_files(monkeypatch, tmp_path):
    for name in fosun_config.AI_SESSION_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COMPOUNDOS_FOSUN_DIR", str(tmp_path / "fosun"))
    vault = {}
    monkeypatch.setattr(fosun_config, "store_secret", vault.__setitem__)
    monkeypatch.setattr(fosun_config, "read_secret", vault.__getitem__)
    public = fosun_config.generate_keys()
    assert b"PUBLIC KEY" in public.read_bytes()
    with pytest.raises(FosunUnavailable, match="ALREADY_EXISTS"):
        fosun_config.generate_keys()
    server = tmp_path / "server.pem"
    server.write_bytes(
        SERVER.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    assert not fosun_config.configured()
    fosun_config.save_connection("https://openapi.fosunxcz.com/", "synthetic-api-key", server)
    assert fosun_config.configured()
    loaded = fosun_config.load_credentials()
    assert loaded.base_url == "https://openapi.fosunxcz.com"
    folder = tmp_path / "fosun"
    private = folder / "client_private.pem"
    assert private.stat().st_mode & 0o777 == 0o600 and b"ENCRYPTED" in private.read_bytes()
    stored = b"".join(p.read_bytes() for p in folder.iterdir())
    assert not any(secret.encode() in stored for secret in vault.values())


@pytest.mark.parametrize(
    "url",
    ["http://openapi.fosunxcz.com", "https://fosunxcz.com.evil.test", "https://evilfosunxcz.com"],
)
def test_only_official_addresses(url):
    with pytest.raises(FosunUnavailable, match="NOT_OFFICIAL"):
        fosun_config.validate_base_url(url)


def fosun_rows(session):
    return session.execute(
        text(
            "SELECT ast.symbol,p.quantity FROM positions p JOIN assets ast ON ast.id=p.asset_id "
            "WHERE p.source='fosun' AND p.is_latest ORDER BY 1"
        )
    ).all()


@pytest.mark.postgres
def test_sync_replaces_only_with_complete_batches(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    gateway = Gateway([holding("ZZA"), holding("ZZB")])
    before = load_valuation(db_session, hid)
    assert fosun_sync.sync(db_session, hid, lambda: read(gateway))["status"] == "CURRENT"
    assert fosun_rows(db_session) == [("ZZA", D(10)), ("ZZB", D(10))]
    after = load_valuation(db_session, hid)
    assert after.total() - before.total() == 2500  # two holdings at 1,000 plus 500 cash
    assert after.status == "DEGRADED" and not after.recommendation_ready

    gateway.holdings = [holding("ZZA", quantity="4")]
    fosun_sync.sync(db_session, hid, lambda: read(gateway))
    good = [("ZZA", D(4))]
    assert fosun_rows(db_session) == good

    gateway.holdings = [holding("ZZA", productType=15)]
    assert fosun_sync.sync(db_session, hid, lambda: read(gateway))["status"] == "UNRESOLVED"
    assert fosun_rows(db_session) == good
    gateway.holdings, gateway.accounts = [], [{"subAccountId": "OTHER", "subAccountType": 0}]
    missing = fosun_sync.sync(db_session, hid, lambda: read(gateway))
    assert missing["error_code"] == "FOSUN_ACCOUNT_MISSING"
    gateway.error = 42901
    limited = fosun_sync.sync(db_session, hid, lambda: read(gateway))
    assert limited["error_code"] == "FOSUN_RATE_LIMITED"
    assert fosun_rows(db_session) == good
    summary = fosun_sync.summary(db_session, hid)
    assert summary["status"] == "SYNC_FAILED" and summary["positions"] == 1
    stored = db_session.execute(
        text("SELECT string_agg(a::text,'') FROM accounts a WHERE provider='fosun'")
    ).scalar()
    assert "SYN0001" not in stored
    with pytest.raises(Exception, match="BROKER_SYNC_RUN_IMMUTABLE"):
        with db_session.begin_nested():
            db_session.execute(text("DELETE FROM broker_sync_runs"))


@pytest.mark.postgres
def test_ai_never_receives_fosun_data(db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    before = ai_portfolio_context(db_session, hid)
    gateway = Gateway([holding("ZZSECRET"[:6], quantity="1234.5")])
    fosun_sync.sync(db_session, hid, lambda: read(gateway))
    context = ai_portfolio_context(db_session, hid)
    assert context["positions"] == before["positions"]
    assert context["total_value"] == before["total_value"]
    assert len(context["inputs"]) == len(before["inputs"])
    assert "1234.5" not in json.dumps(context) and "ZZSECR" not in json.dumps(context)
    # Analysis is blocked, not run on a partial view.
    assert context["recommendation_ready"] is False

    from apps.api.services import evidence_collector_v2, research_evidence, research_pipeline

    for module in (evidence_collector_v2, research_evidence, research_pipeline):
        loader = next(
            v for v in vars(module).values() if isinstance(v, type) and "_load_portfolio" in vars(v)
        )
        loaded = loader._load_portfolio(None, db_session, hid)
        assert "ZZSECR" not in json.dumps(loaded) and loaded["total_value"] == before["total_value"]


@pytest.mark.postgres
def test_net_worth_record_reads_fosun_first(db_session, setup, monkeypatch):  # noqa: F811
    hid, _, _, _ = setup
    assert fosun_sync.sync_if_configured(db_session, hid) == []  # not connected: nothing happens
    gateway = Gateway([holding("ZZA")])
    monkeypatch.setattr(fosun_config, "configured", lambda: True)
    monkeypatch.setattr(fosun_sync, "_read", lambda: read(gateway))
    wealth_goals.run_daily_snapshot(db_session, hid)
    assert fosun_rows(db_session) == [("ZZA", D(10))]
    gateway.error = 40009
    failures = wealth_goals.refresh_sources(db_session, hid)
    assert {"broker": "Fosun", "reason": "FOSUN_SESSION_EXPIRED"} in failures


@pytest.mark.postgres
def test_connection_is_listed_without_secrets(api_client, db_session, setup):  # noqa: F811
    hid, _, _, _ = setup
    fosun_sync.sync(db_session, hid, lambda: read(Gateway([holding("ZZA")])))
    row = api_client.get("/api/wealth/progress").json()["fosun"]
    assert row["status"] == "CONNECTED" and row["positions"] == 1
    assert datetime.fromisoformat(row["last_sync"]) <= datetime.now(timezone.utc)
