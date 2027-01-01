"""Tactical Analysis, Anomaly Detection & Predictive Workflow tool (auto-discovered)."""
from __future__ import annotations

from cognitive_engine.tactical.engine import get_tactical_engine

_CREATOR_VISIBLE_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})


def tactical_advisor(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "briefing").strip().lower()
    sec_mode = getattr(security_manager, "mode", "normal") if security_manager is not None else "normal"
    if sec_mode == "locked":
        return "Access locked: complete 3D face verification before accessing tactical intelligence."

    eng = get_tactical_engine()
    is_creator = sec_mode in _CREATOR_VISIBLE_MODES

    if action == "anomalies":
        if bool(params.get("sample_live", True)):
            _, rep = eng.record_telemetry(persist_pg=True)
        else:
            rep = eng.anomaly.assess_latest()
        if player and hasattr(player, "open_sovereign_deck"):
            player.open_sovereign_deck("tactical")
        return (
            f"[{rep.status}] {rep.summary} "
            f"(samples={rep.sample_count}/{rep.min_required})"
        )

    if action == "predict_routine":
        hour = params.get("hour")
        pred = eng.predictor.predict_next(
            hour=int(hour) if hour is not None else None,
            last_label=params.get("last_label"),
            security_mode=sec_mode,
            top_k=int(params.get("limit", 3)),
        )
        if not pred["predictions"]:
            return pred["message"]
        lines = [pred["message"]]
        for p in pred["predictions"]:
            lines.append(
                f"- {p['label']} (confidence={p['confidence']:.2f}, support={p['evidence_count']}, window={p['hour_window']})"
            )
        return "\n".join(lines)

    if action == "record_sample":
        if not is_creator:
            return "Recording telemetry baselines requires Creator biometric verification."
        sample = {
            "cpu_percent": float(params.get("cpu_percent", 0.0)),
            "ram_percent": float(params.get("ram_percent", 0.0)),
            "gpu_percent": float(params.get("gpu_percent", 0.0)),
            "vram_used_mb": float(params.get("vram_used_mb", 0.0)),
            "cpu_temp_c": params.get("cpu_temp_c"),
            "iot_offline_count": int(params.get("iot_offline_count", 0)),
        }
        _, rep = eng.record_telemetry(sample, persist_pg=True)
        return f"Recorded telemetry sample: [{rep.status}] {rep.summary}"

    if action == "learn_routine":
        if not is_creator:
            return "Recording Creator workflow routines requires Creator biometric verification."
        label = str(params.get("label") or "").strip()
        if not label:
            return "Provide a routine `label` to record."
        hour = params.get("hour")
        ev = eng.predictor.observe_event(
            label,
            hour=int(hour) if hour is not None else None,
            security_mode=sec_mode,
        )
        return f"Recorded workflow event '{ev['label']}' at hour={ev['hour']:02d}."

    if action == "reset_baseline":
        if not is_creator:
            return "Resetting tactical ML baselines requires Creator biometric verification."
        eng.anomaly.reset_baseline()
        eng.predictor.reset_history()
        return "Reset tactical telemetry baseline and routine forecast history."

    # default: briefing
    br = eng.generate_briefing(security_mode=sec_mode, persist_pg=False)
    if player and hasattr(player, "open_sovereign_deck"):
        player.open_sovereign_deck("tactical")
    lines = [f"Tactical Briefing [status={br['status']}]: {br['summary']}"]
    for rec in br["recommendations"][:5]:
        lines.append(f"- [{rec['priority']}] ({rec['category']}) {rec['detail']}")
    return "\n".join(lines)


TOOL = {
    "name": "tactical_advisor",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Provides active CPU-local tactical intelligence: multi-metric hardware anomaly detection "
        "(scikit-learn IsolationForest + thermal/VRAM drift), time-of-day routine forecasting, "
        "and prioritized briefings across system health, IoT status, and active goals."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "briefing",
                    "anomalies",
                    "predict_routine",
                    "record_sample",
                    "learn_routine",
                    "reset_baseline",
                ],
                "description": "Tactical analysis operation to execute.",
            },
            "hour": {"type": "INTEGER", "description": "Optional target hour (0-23) for routine prediction or learning."},
            "last_label": {"type": "STRING", "description": "Previous workflow label for Markov transition context."},
            "label": {"type": "STRING", "description": "Workflow label for action='learn_routine'."},
            "sample_live": {"type": "BOOLEAN", "description": "Whether action='anomalies' captures a fresh host sample."},
            "limit": {"type": "INTEGER", "description": "Maximum predicted routines to return."},
        },
        "required": ["action"],
    },
    "handler": tactical_advisor,
}
