"""Perpetual Cognition & Empathy inspection/goal tool (auto-discovered by action_loader)."""
from __future__ import annotations

from cognitive_engine.cognition.cognition_service import get_cognition_service


def cognition_control(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "status").strip().lower()
    sec_mode = getattr(security_manager, "mode", "normal") if security_manager is not None else "normal"
    if sec_mode == "locked":
        return "Access locked: complete 3D face verification before reading cognitive context."

    svc = get_cognition_service()

    if action == "recall":
        query = str(params.get("query") or "").strip()
        if not query:
            return "Provide a query to search perpetual episodic memory and stored facts."
        return svc.recall(
            query,
            limit=int(params.get("limit", 8)),
            security_mode=sec_mode,
            include_facts=sec_mode in ("creator", "creator_pending_voice", "unconfigured"),
        )

    if action == "pin_goal":
        if sec_mode not in ("creator", "creator_pending_voice", "unconfigured"):
            return "Pinning ongoing goals requires Creator biometric access."
        goal = str(params.get("goal") or "").strip()
        goals = svc.episodic.pin_goal(goal)
        if player and hasattr(player, "refresh_sovereign_deck"):
            player.refresh_sovereign_deck("cognition")
        return "Pinned ongoing goal. Active goals: " + ("; ".join(goals) or "none")

    if action == "complete_goal":
        if sec_mode not in ("creator", "creator_pending_voice", "unconfigured"):
            return "Completing ongoing goals requires Creator biometric access."
        goal = str(params.get("goal") or "").strip()
        goals = svc.episodic.complete_goal(goal)
        if player and hasattr(player, "refresh_sovereign_deck"):
            player.refresh_sovereign_deck("cognition")
        return "Updated active goals: " + ("; ".join(goals) or "none")

    if action == "empathy":
        emp = svc.empathy.snapshot()
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("cognition")
        return (
            f"Empathy state: posture={emp.support_style}, user_tone={emp.last_user_tone}, "
            f"valence={emp.valence:+.2f}, stress={emp.stress_load:.2f}, "
            f"recommended_mood={emp.recommended_emotion} ({emp.recommended_intensity:.0%}), "
            f"proactive_cooldown_mult={emp.proactive_cooldown_mult}x."
        )

    # default: status
    st = svc.status(security_mode=sec_mode)
    work = st["working_state"]
    emp = st["empathy"]
    if player and hasattr(player, "open_sovereign_deck"):
        player.open_sovereign_deck("cognition")
    return (
        f"Perpetual Cognition active: turns_recorded={work['turn_count']}, "
        f"active_goals={len(work['active_goals'])}, recent_topics={len(work['recent_topics'])}, "
        f"empathy_posture={emp['support_style']} (valence={emp['valence']:+.2f}, stress={emp['stress_load']:.2f})."
    )


TOOL = {
    "name": "cognition_control",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Inspects or updates P.A.I.'s Perpetual Cognition & Empathy state: semantic/episodic recall, "
        "ongoing goals across reconnects, emotional continuity posture, and working context."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["status", "recall", "empathy", "pin_goal", "complete_goal"],
                "description": "Operation to perform on perpetual cognitive state.",
            },
            "query": {
                "type": "STRING",
                "description": "Search query for semantic episodic + fact recall (action='recall').",
            },
            "goal": {
                "type": "STRING",
                "description": "Goal text or substring (for action='pin_goal' or 'complete_goal').",
            },
        },
        "required": ["action"],
    },
    "handler": cognition_control,
}
