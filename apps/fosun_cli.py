"""Owner-run Fosun setup. Refuses to run inside an AI coding session."""

from getpass import getpass

from apps.api.services import fosun_config, fosun_sync
from apps.api.services.fosun_config import FosunUnavailable

HELP = {
    "FOSUN_HOUSEHOLD_REQUIRED": "Create your household profile in CompoundOS first.",
    "FOSUN_AI_SESSION_BLOCKED": "Run this yourself in your own terminal, not through an AI tool.",
    "FOSUN_KEY_ALREADY_EXISTS": "A key pair already exists. It was not changed.",
    "FOSUN_KEY_MISSING": "Run fosun-keygen first.",
    "FOSUN_ADDRESS_NOT_OFFICIAL": "The API address must be https on an official Fosun domain.",
    "FOSUN_ACCESS_DENIED_CHECK_IP": "Fosun refused the request. Check the IP allowlist.",
    "FOSUN_SERVER_IDENTITY_FAILED": "The reply was not signed with the Fosun public key you saved.",
    "FOSUN_ACCOUNT_MISSING": "An account read before is missing now. Nothing was changed.",
}


def _sync():
    from apps.api.database import get_session
    from apps.api.repositories.decisions import get_household_id

    session = next(get_session())
    try:
        hid = get_household_id(session)
        if not hid:
            raise FosunUnavailable("FOSUN_HOUSEHOLD_REQUIRED")
        result = fosun_sync.sync(session, hid)
    finally:
        session.close()
    if result["error_code"]:
        raise FosunUnavailable(result["error_code"])
    print(f"Read {result['accounts']} account(s) and {result['positions']} holding(s).")
    if result["unsupported"]:
        print("Not saved: some holdings are not supported yet, such as options:")
        print("  " + ", ".join(result["unsupported"]))
        return 1
    print("Saved. If this is the first import and you already record net worth, add the")
    print("starting value under 'Money in and out' on the Goals page so it is not a gain.")
    return 0


def run(command):
    try:
        if command == "fosun-keygen":
            path = fosun_config.generate_keys()
            print(f"Created. Give Fosun this PUBLIC key file only: {path}")
            return 0
        if command == "fosun-connect":
            fosun_config.refuse_ai_session()
            address = input("API address from the Fosun email: ")
            server_key = input("Path to the Fosun server public key file: ")
            fosun_config.save_connection(
                address, getpass("API key (hidden): ").strip(), server_key.strip()
            )
            print("Saved. Testing a read...")
        return _sync()
    except FosunUnavailable as exc:
        print(f"{HELP.get(str(exc), 'Fosun request did not succeed.')} ({exc})")
        return 1
