"""Local Fosun OpenAPI credentials. Only the Owner's own processes may load them.

Fosun requires the Owner to declare that API keys are not given to AI tools, so
loading is refused inside an AI coding session. Files hold no usable secret on
their own: the private key is encrypted and its passphrase, like the API key,
lives in the macOS Keychain.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

OFFICIAL_DOMAINS = ("fosunxcz.com", "fosunwealth.hk", "fosunwealth.com", "mfosunhani.com")
API_KEY_ITEM = "compoundos-fosun-api-key"
PASSPHRASE_ITEM = "compoundos-fosun-key-passphrase"
AI_SESSION_VARIABLES = ("CLAUDECODE", "CODEX_SANDBOX", "GEMINI_CLI", "CURSOR_AGENT")


class FosunUnavailable(ValueError):
    """Sanitized code only: never carries a provider response, account or credential."""


@dataclass(frozen=True)
class Credentials:
    base_url: str
    api_key: str = field(repr=False)
    client_key: ec.EllipticCurvePrivateKey = field(repr=False)
    server_key: ec.EllipticCurvePublicKey = field(repr=False)


def directory():
    return Path(os.getenv("COMPOUNDOS_FOSUN_DIR") or Path.home() / ".compoundos" / "fosun")


def configured():
    return (directory() / "config.json").is_file()


def refuse_ai_session():
    if any(os.getenv(name) for name in AI_SESSION_VARIABLES):
        raise FosunUnavailable("FOSUN_AI_SESSION_BLOCKED")


def validate_base_url(value):
    url = urlparse((value or "").strip().rstrip("/"))
    host = url.hostname or ""
    if (
        url.scheme != "https"
        or not any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)
        or url.username
        or url.port not in (None, 443)
        or url.path
        or url.query
        or url.fragment
    ):
        raise FosunUnavailable("FOSUN_ADDRESS_NOT_OFFICIAL")
    return "https://" + host


def _keychain(arguments, script=None):
    if sys.platform != "darwin":
        raise FosunUnavailable("FOSUN_KEYCHAIN_REQUIRES_MACOS")
    done = subprocess.run(
        ["/usr/bin/security", *arguments], input=script, capture_output=True, text=True, timeout=30
    )
    if done.returncode:
        raise FosunUnavailable("FOSUN_KEYCHAIN_UNAVAILABLE")
    return done.stdout.rstrip("\n")


def store_secret(item, value):
    if not re.fullmatch(r"[A-Za-z0-9._~+/=:\-]{8,512}", value or ""):
        raise FosunUnavailable("FOSUN_INVALID_SECRET_FORMAT")
    # Passed on stdin so the value never appears in the process list.
    _keychain(["-i"], f'add-generic-password -U -a compoundos -s {item} -w "{value}"\n')
    if read_secret(item) != value:
        raise FosunUnavailable("FOSUN_KEYCHAIN_UNAVAILABLE")


def read_secret(item):
    return _keychain(["find-generic-password", "-a", "compoundos", "-s", item, "-w"])


def _write_private(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def generate_keys():
    """Create the Owner's key pair once. Returns the public key path."""
    refuse_ai_session()
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    private, public = folder / "client_private.pem", folder / "client_public.pem"
    if private.exists():
        raise FosunUnavailable("FOSUN_KEY_ALREADY_EXISTS")
    passphrase = secrets.token_urlsafe(32)
    store_secret(PASSPHRASE_ITEM, passphrase)
    key = ec.generate_private_key(ec.SECP384R1())
    _write_private(
        private,
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(passphrase.encode()),
        ),
    )
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return public


def _load_server_key(pem):
    try:
        key = serialization.load_pem_public_key(pem)
    except ValueError:
        raise FosunUnavailable("FOSUN_INVALID_SERVER_KEY") from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp384r1":
        raise FosunUnavailable("FOSUN_INVALID_SERVER_KEY")
    return key


def save_connection(base_url, api_key, server_key_path):
    refuse_ai_session()
    folder = directory()
    if not (folder / "client_private.pem").exists():
        raise FosunUnavailable("FOSUN_KEY_MISSING")
    base_url = validate_base_url(base_url)
    try:
        pem = Path(server_key_path).expanduser().read_bytes()
    except OSError:
        raise FosunUnavailable("FOSUN_SERVER_KEY_FILE_NOT_FOUND") from None
    _load_server_key(pem)
    store_secret(API_KEY_ITEM, api_key)
    (folder / "server_public.pem").write_bytes(pem)
    (folder / "config.json").write_text(json.dumps({"base_url": base_url}))


def load_credentials():
    refuse_ai_session()
    folder = directory()
    try:
        base_url = validate_base_url(json.loads((folder / "config.json").read_text())["base_url"])
        private = (folder / "client_private.pem").read_bytes()
        server = (folder / "server_public.pem").read_bytes()
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        raise FosunUnavailable("FOSUN_NOT_CONFIGURED") from None
    try:
        client_key = serialization.load_pem_private_key(
            private, password=read_secret(PASSPHRASE_ITEM).encode()
        )
    except (ValueError, TypeError):
        raise FosunUnavailable("FOSUN_KEY_UNREADABLE") from None
    return Credentials(base_url, read_secret(API_KEY_ITEM), client_key, _load_server_key(server))
