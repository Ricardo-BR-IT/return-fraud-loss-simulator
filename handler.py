#!/usr/bin/env python3
# handler.py – Return Fraud Loss Simulator

import math
import json
import hashlib
import hmac
import re
import datetime
import decimal
import statistics
import urllib.parse
from typing import Dict, Any, Optional

try:
    import httpx  # optional live API calls
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore


# --------------------------------------------------------------------------- #
# Private helper utilities
# --------------------------------------------------------------------------- #
def _validate_cnpj(cnpj: str) -> bool:
    """Validate a Brazilian CNPJ using the mod‑11 algorithm."""
    cnpj = re.sub(r"\D", "", cnpj)
    if len(cnpj) != 14 or cnpj == cnpj[0] * 14:
        return False

    def _calc(v: str, weights: list[int]) -> int:
        return sum(int(d) * w for d, w in zip(v, weights)) % 11

    first = _calc(cnpj[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = _calc(cnpj[:12] + str(first), [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return int(cnpj[12]) == first and int(cnpj[13]) == second


def _compute_crc16(data: bytes) -> int:
    """Compute CRC‑16‑CCITT (0x1021) checksum."""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = (crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def _compute_hmac(message: bytes, key: bytes) -> str:
    """Return HMAC‑SHA256 hex digest."""
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _apify_api_request(
    method: str,
    endpoint: str,
    data: Optional[Dict[str, Any]] = None,
    tenant_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Perform a minimal authenticated request to the Apify API."""
    token = tenant_ctx.get("access_token") if tenant_ctx else None
    if not token or not httpx:  # pragma: no cover
        return {}
    url = f"https://api.apify.com/v2{endpoint}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    with httpx.Client() as client:
        resp = client.request(method, url, headers=headers, json=data)
    resp.raise_for_status()
    return resp.json()


# --------------------------------------------------------------------------- #
# Core action implementations (private)
# --------------------------------------------------------------------------- #
def _run_simulation(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compute fraud loss simulation based on payload."""
    required = [
        "average_order_value",
        "monthly_orders",
        "current_return_rate",
        "fraud_detection_rate",
        "average_fraud_loss",
        "currency",
    ]
    for key in required:
        if key not in payload:
            raise ValueError(f"Missing required key: {key}")

    try:
        aov = float(payload["average_order_value"])
        orders = int(payload["monthly_orders"])
        ret_rate = float(payload["current_return_rate"])
        det_rate = float(payload["fraud_detection_rate"])
        loss_per = float(payload["average_fraud_loss"])
    except (TypeError, ValueError) as exc:  # pragma: no cover
        raise ValueError("Invalid numeric payload") from exc

    total_returns = orders * ret_rate
    fraudulent_returns = total_returns * (1 - det_rate)
    total_loss = fraudulent_returns * loss_per

    improved_det = min(det_rate + 0.10, 1.0)
    improved_fraud = total_returns * (1 - improved_det)
    improved_loss = improved_fraud * loss_per
    savings = total_loss - improved_loss

    return {
        "total_returns": round(total_returns, 2),
        "fraudulent_returns": round(fraudulent_returns, 2),
        "total_fraud_loss": round(total_loss, 2),
        "potential_savings": round(savings, 2),
        "currency": payload["currency"],
        "status": "success",
    }


def _save_report(payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Persist a fraud report via Apify dataset."""
    dataset_id = tenant_ctx.get("dataset_id")
    if not dataset_id:
        return {"status": "no_dataset", "message": "Dataset ID missing"}
    data = {
        "report": payload,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    resp = _apify_api_request("POST", f"/datasets/{dataset_id}/records", data, tenant_ctx)
    return {"status": "saved", "record_id": resp.get("id")}


def _get_history(tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Retrieve fraud history from Apify dataset."""
    dataset_id = tenant_ctx.get("dataset_id")
    if not dataset_id:
        return {"status": "no_dataset", "records": []}
    resp = _apify_api_request("GET", f"/datasets/{dataset_id}/records", tenant_ctx=tenant_ctx)
    return {"status": "retrieved", "records": resp.get("records", [])}


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Execute a supported action.

    Supported actions:
        - run_return_fraud_simulation
        - save_fraud_report
        - get_fraud_history
    """
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dict")

    if action == "run_return_fraud_simulation":
        return _run_simulation(payload)
    if action == "save_fraud_report":
        return _save_report(payload, tenant_ctx)
    if action == "get_fraud_history":
        return _get_history(tenant_ctx)

    # Unknown action – do not raise unless payload type is wrong (already checked)
    return {"status": "unknown_action", "action": action}


def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Process Apify webhook events and trigger appropriate actions.

    Returns a dict with a ``handled`` flag and event details.
    """
    result: Dict[str, Any] = {"handled": False, "event_type": event_type}
    handled = False

    if event_type in {"order.created", "orders/paid"}:
        try:
            sim = execute_action("run_return_fraud_simulation", payload, tenant_ctx)
            result.update({"handled": True, "simulation": sim})
            handled = True
        except Exception as exc:  # pragma: no cover
            result.update({"handled": False, "error": str(exc)})

    elif event_type in {"invoice.payment_failed", "PAYMENT_OVERDUE"}:
        hist = execute_action("get_fraud_history", {}, tenant_ctx)
        result.update({"handled": True, "history": hist})
        handled = True

    else:
        result.update({"handled": False, "message": "Unrecognized event"})

    result["handled"] = handled
    return result


# --------------------------------------------------------------------------- #
# Export control – only public symbols are exposed
# --------------------------------------------------------------------------- #
__all__ = ["execute_action", "handle_webhook"]