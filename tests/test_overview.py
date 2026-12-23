"""Start page read model. Synthetic data only."""

import pytest
from sqlalchemy import text

from tests.test_launch_v1 import provider, setup  # noqa: F401


@pytest.mark.postgres
def test_overview_without_household(api_client):
    assert api_client.get("/api/wealth/overview").status_code == 404


@pytest.mark.postgres
def test_overview_shares_targets_and_setup(api_client, db_session, setup):  # noqa: F811
    out = api_client.get("/api/wealth/overview")
    assert out.status_code == 200, out.text
    out = out.json()
    # Only cash so far: targets are listed at zero instead of being left out.
    assert out["total_value"] == out["cash_value"] == "100000.00"
    assert out["cash_pct"] == "100.00"
    assert {h["symbol"]: (h["value"], h["target_pct"]) for h in out["holdings"]} == {
        "VTI": ("0.00", "50.00"),
        "QQQ": ("0.00", "50.00"),
    }
    assert out["setup"] == {
        "goal": False,
        "policy": True,
        "holdings": True,
        "targets": True,
        "daily": False,
    }
    account = str(db_session.execute(text("SELECT id FROM accounts")).scalar())
    asset = out["holdings"][0]["id"]
    body = {"account_id": account, "asset_id": asset, "quantity": "1000", "cost_currency": "USD"}
    assert api_client.post("/api/investment/holdings", json=body).status_code == 201

    def held():
        rows = api_client.get("/api/wealth/overview").json()
        return rows, next(h for h in rows["holdings"] if h["id"] == asset)

    _, row = held()
    assert (row["value"], row["weight_pct"]) == ("100000.00", "50.00")
    # Without a price the total and shares are unknown, never smaller than they are.
    db_session.execute(text("TRUNCATE market_observations CASCADE"))
    db_session.commit()
    out, row = held()
    assert out["setup"]["holdings"] is True
    assert out["total_value"] is None and row["value"] is None and row["weight_pct"] is None
