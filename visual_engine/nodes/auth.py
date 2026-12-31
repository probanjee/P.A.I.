"""HMAC-SHA256 mutual request signing for HP Omen <-> Lenovo worker nodes."""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Mapping

from visual_engine.config import get_or_create_node_secret

MAX_CLOCK_SKEW_SECONDS = 120.0


def secret_fingerprint(secret: bytes | None = None) -> str:
    sec = secret if secret is not None else get_or_create_node_secret()
    return hashlib.sha256(sec).hexdigest()[:16]


def sign_node_request(
    node_id: str,
    method: str,
    path: str,
    body_bytes: bytes = b"",
    *,
    timestamp: str | None = None,
    secret: bytes | None = None,
) -> dict[str, str]:
    sec = secret if secret is not None else get_or_create_node_secret()
    ts = timestamp or str(int(time.time()))
    body_hash = hashlib.sha256(body_bytes or b"").hexdigest()
    canonical = f"{node_id}|{method.upper()}|{path}|{ts}|{body_hash}".encode("utf-8")
    sig = hmac.new(sec, canonical, hashlib.sha256).hexdigest()
    return {
        "X-PAI-Node-Id": node_id,
        "X-PAI-Timestamp": ts,
        "X-PAI-Body-SHA256": body_hash,
        "X-PAI-Signature": sig,
    }


def verify_node_headers(
    headers: Mapping[str, str],
    method: str,
    path: str,
    body_bytes: bytes = b"",
    *,
    secret: bytes | None = None,
    now_ts: float | None = None,
) -> tuple[bool, str, str]:
    """Verify signed node headers. Returns (ok, node_id, error_reason)."""
    low = {k.lower(): v for k, v in headers.items()}
    node_id = (low.get("x-pai-node-id") or "").strip()
    ts_raw = (low.get("x-pai-timestamp") or "").strip()
    sig = (low.get("x-pai-signature") or "").strip()
    body_hdr = (low.get("x-pai-body-sha256") or "").strip()

    if not node_id or not ts_raw or not sig:
        return False, node_id, "Missing X-PAI-Node-Id, X-PAI-Timestamp, or X-PAI-Signature header."

    try:
        ts_val = float(ts_raw)
    except ValueError:
        return False, node_id, "Invalid X-PAI-Timestamp header."

    cur = time.time() if now_ts is None else now_ts
    if abs(cur - ts_val) > MAX_CLOCK_SKEW_SECONDS:
        return False, node_id, "Node request timestamp outside allowed skew window."

    actual_body_hash = hashlib.sha256(body_bytes or b"").hexdigest()
    if body_hdr and not hmac.compare_digest(body_hdr, actual_body_hash):
        return False, node_id, "Request body digest mismatch."

    sec = secret if secret is not None else get_or_create_node_secret()
    canonical = f"{node_id}|{method.upper()}|{path}|{ts_raw}|{actual_body_hash}".encode("utf-8")
    expected = hmac.new(sec, canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False, node_id, "Invalid node HMAC signature."

    return True, node_id, ""
