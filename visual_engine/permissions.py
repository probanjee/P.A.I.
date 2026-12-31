"""Granular permissions for Visual Intelligence Engine integrated with SecurityManager."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from visual_engine.config import ZERO_COST_MODE

VISUAL_GENERATE = "visual_generate"
VISUAL_EDIT = "visual_edit"
VISUAL_UPLOAD = "visual_upload"
VISUAL_ANALYZE = "visual_analyze"
VISUAL_SEGMENT = "visual_segment"
VISUAL_RECONSTRUCT = "visual_reconstruct"
VISUAL_RIG = "visual_rig"
VISUAL_CLOUD_INFER = "visual_cloud_infer"
VISUAL_EXPORT = "visual_export"
VISUAL_DELETE = "visual_delete"

ALL_VISUAL_PERMISSIONS: frozenset[str] = frozenset({
    VISUAL_GENERATE,
    VISUAL_EDIT,
    VISUAL_UPLOAD,
    VISUAL_ANALYZE,
    VISUAL_SEGMENT,
    VISUAL_RECONSTRUCT,
    VISUAL_RIG,
    VISUAL_CLOUD_INFER,
    VISUAL_EXPORT,
    VISUAL_DELETE,
})

# Lower-risk local visual operations permitted for Normal Users (3D face verified)
NORMAL_VISUAL_PERMISSIONS: frozenset[str] = frozenset({
    VISUAL_GENERATE,
    VISUAL_UPLOAD,
    VISUAL_ANALYZE,
    VISUAL_SEGMENT,
})

# High-privilege visual operations gated behind Creator (3D Face + Passive Voice)
CREATOR_VISUAL_PERMISSIONS: frozenset[str] = frozenset({
    VISUAL_EDIT,
    VISUAL_RECONSTRUCT,
    VISUAL_RIG,
    VISUAL_EXPORT,
    VISUAL_DELETE,
    VISUAL_CLOUD_INFER,
})


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    permission: str
    reason: str
    requires_confirmation: bool = False


def check_visual_permission(
    security_manager: Any,
    permission: str,
    *,
    zero_cost_mode: bool | None = None,
    cloud_authorized: bool = False,
) -> PermissionDecision:
    """Enforce ZERO_COST_MODE and P.A.I. biometric security tiers for visual actions."""
    perm = (permission or "").strip().lower()
    if perm not in ALL_VISUAL_PERMISSIONS:
        return PermissionDecision(False, perm, f"Unknown visual permission '{permission}'.")

    zc = ZERO_COST_MODE if zero_cost_mode is None else bool(zero_cost_mode)
    if perm == VISUAL_CLOUD_INFER:
        if zc:
            return PermissionDecision(
                False,
                perm,
                "Blocked by ZERO_COST_MODE: external/cloud inference providers are strictly prohibited.",
            )
        if not cloud_authorized:
            return PermissionDecision(
                False,
                perm,
                "Explicit cloud inference authorization is required before sending private assets off-device.",
            )

    mode = getattr(security_manager, "mode", "normal") if security_manager is not None else "normal"
    if mode == "locked":
        return PermissionDecision(
            False,
            perm,
            "Access locked: 3D face verification has not passed yet.",
        )

    if mode == "creator":
        return PermissionDecision(
            True,
            perm,
            "Allowed for verified Creator.",
            requires_confirmation=(perm == VISUAL_DELETE),
        )

    if mode == "unconfigured":
        if perm in NORMAL_VISUAL_PERMISSIONS or perm in (VISUAL_EDIT, VISUAL_RECONSTRUCT, VISUAL_EXPORT):
            return PermissionDecision(True, perm, "Allowed in local unconfigured setup mode.")
        if perm == VISUAL_DELETE:
            return PermissionDecision(
                True, perm, "Allowed with HUD confirmation.", requires_confirmation=True
            )
        return PermissionDecision(
            False, perm, f"'{perm}' requires Creator biometric enrollment."
        )

    # normal, creator_pending_voice, voice_mismatch
    if perm in NORMAL_VISUAL_PERMISSIONS:
        return PermissionDecision(True, perm, f"Allowed in '{mode}' tier.")

    if mode == "creator_pending_voice":
        return PermissionDecision(
            False,
            perm,
            f"Creator 3D face verified, waiting for passive voice verification before '{perm}'.",
        )
    if mode == "voice_mismatch":
        return PermissionDecision(
            False,
            perm,
            f"Security hold: passive voice mismatch blocks Creator visual permission '{perm}'.",
        )
    return PermissionDecision(
        False,
        perm,
        f"Access denied: '{perm}' is restricted to the verified Creator (3D Face + Voice).",
    )
