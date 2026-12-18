import pytest
from handler import execute_action, handle_webhook


# --------------------------------------------------------------------------- #
# Helper fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture
def sample_payload():
    return {
        "average_order_value": 120.5,
        "monthly_orders": 2000,
        "current_return_rate": 0.12,
        "fraud_detection_rate": 0.6,
        "average_fraud_loss": 80,
        "currency": "BRL",
    }


@pytest.fixture
def tenant_ctx():
    return {"dataset_id": "dummy", "access_token": "token"}


# --------------------------------------------------------------------------- #
# 1) Primary action test
# --------------------------------------------------------------------------- #
def test_run_return_fraud_simulation(sample_payload):
    result = execute_action("run_return_fraud_simulation", sample_payload, {})
    assert result["status"] == "success"
    assert result["currency"] == "BRL"
    assert result["total_returns"] == 240.0
    assert result["fraudulent_returns"] == 96.0
    assert result["total_fraud_loss"] == 7680.0
    assert result["potential_savings"] == 1920.0


# --------------------------------------------------------------------------- #
# 2) Secondary actions with edge‑case values
# --------------------------------------------------------------------------- #
def test_run_return_fraud_simulation_edge_cases():
    # Zero orders
    payload = {
        "average_order_value": 50,
        "monthly_orders": 0,
        "current_return_rate": 0.1,
        "fraud_detection_rate": 1.0,
        "average_fraud_loss": 100,
        "currency": "USD",
    }
    res = execute_action("run_return_fraud_simulation", payload, {})
    assert res["total_returns"] == 0.0
    assert res["fraudulent_returns"] == 0.0
    assert res["total_fraud_loss"] == 0.0
    assert res["potential_savings"] == 0.0

    # High detection rate capped at 1.0
    payload["fraud_detection_rate"] = 0.95
    res = execute_action("run_return_fraud_simulation", payload, {})
    assert res["fraudulent_returns"] == 0.0  # because detection rate > 0.9

    # Missing dataset_id for save_fraud_report
    report = {"foo": "bar"}
    res = execute_action("save_fraud_report", report, {})
    assert res["status"] == "no_dataset"

    # Missing dataset_id for get_fraud_history
    res = execute_action("get_fraud_history", {}, {})
    assert res["status"] == "no_dataset"


# --------------------------------------------------------------------------- #
# 3) handle_webhook with realistic events
# --------------------------------------------------------------------------- #
def test_handle_webhook_order_created(sample_payload, tenant_ctx, monkeypatch):
    # Patch _apify_api_request to avoid real HTTP calls
    monkeypatch.setattr(
        "handler._apify_api_request",
        lambda *_, **__: {"id": "rec_123"},
    )
    result = handle_webhook("order.created", sample_payload, tenant_ctx)
    assert result["handled"] is True
    assert "simulation" in result
    assert result["simulation"]["status"] == "success"

def test_handle_webhook_invoice_payment_failed(tenant_ctx, monkeypatch):
    monkeypatch.setattr(
        "handler._apify_api_request",
        lambda *_, **__: {"records": [{"id": "rec_1"}]},
    )
    result = handle_webhook("invoice.payment_failed", {}, tenant_ctx)
    assert result["handled"] is True
    assert "history" in result
    assert result["history"]["records"] == [{"id": "rec_1"}]


# --------------------------------------------------------------------------- #
# 4) Boundary / invalid value resilience
# --------------------------------------------------------------------------- #
def test_execute_action_invalid_payload():
    with pytest.raises(ValueError, match="Payload must be a dict"):
        execute_action("run_return_fraud_simulation", "not a dict", {})

def test_run_return_fraud_simulation_missing_key(sample_payload):
    bad_payload = sample_payload.copy()
    del bad_payload["average_order_value"]
    with pytest.raises(ValueError, match="Missing required key"):
        execute_action("run_return_fraud_simulation", bad_payload, {})

def test_run_return_fraud_simulation_invalid_numeric(sample_payload):
    bad_payload = sample_payload.copy()
    bad_payload["monthly_orders"] = "not an int"
    with pytest.raises(ValueError, match="Invalid numeric payload"):
        execute_action("run_return_fraud_simulation", bad_payload, {})

def test_handle_webhook_unrecognized_event(tenant_ctx):
    result = handle_webhook("unknown.event", {}, tenant_ctx)
    assert result["handled"] is False
    assert result["message"] == "Unrecognized event"

def test_execute_action_unknown_action(sample_payload):
    res = execute_action("unknown_action", sample_payload, {})
    assert res["status"] == "unknown_action"
    assert res["action"] == "unknown_action"