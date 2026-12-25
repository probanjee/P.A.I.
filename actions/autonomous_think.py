"""Autonomous thinking & emotion control tool (auto-discovered by core/action_loader.py)."""
from __future__ import annotations

from core import autonomous_mind
from core.emotion import EMOTIONS


def autonomous_think(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "think").strip().lower()

    if action == "set_emotion":
        emo = str(params.get("emotion") or "calm").strip().lower()
        reason = str(params.get("reason") or "").strip()
        if emo not in EMOTIONS:
            return f"Unknown emotion '{emo}'. Choose one of: {', '.join(EMOTIONS)}."
        if player and hasattr(player, "set_emotion"):
            player.set_emotion(emo, 0.9, reason)
        return f"Emotion shifted to '{emo}'{f' ({reason})' if reason else ''}."

    if action == "recent_thoughts":
        items = autonomous_mind.load_thoughts(limit=6)
        if not items:
            return "No autonomous thoughts recorded yet."
        return "\n".join(
            f"- [{it['at']}] ({it['emotion']}) {it['topic']}: {it['thought']}"
            for it in items
        )

    # action == "think"
    topic = str(params.get("topic") or params.get("prompt") or "").strip()
    if not topic:
        return "Provide a topic or question to think about."
    context = str(params.get("context") or "").strip()
    thought, emo = autonomous_mind.think_deeply(topic=topic, context=context, player=player)
    return f"[Emotion: {emo}]\n{thought}"


TOOL = {
    "name": "autonomous_think",
    "version": "2.0.0",
    "security_tier": "normal",
    "description": (
        "Gives PAI independent deep-thinking and live emotional expression. "
        "Use action='think' to reason autonomously from first principles, brainstorm, "
        "critique ideas, or form an independent opinion on anything; use action='set_emotion' "
        "to shift PAI's live facial expression and mood (calm, happy, curious, focused, "
        "concerned, excited, playful, frustrated); use action='recent_thoughts' to recall past self-reflections."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["think", "set_emotion", "recent_thoughts"],
                "description": "Operation to perform.",
            },
            "topic": {
                "type": "STRING",
                "description": "Topic, idea, problem, or question to think independently about.",
            },
            "context": {
                "type": "STRING",
                "description": "Optional background context.",
            },
            "emotion": {
                "type": "STRING",
                "enum": list(EMOTIONS),
                "description": "Target emotion for action='set_emotion'.",
            },
            "reason": {
                "type": "STRING",
                "description": "Optional short reason for the emotion shift.",
            },
        },
        "required": ["action"],
    },
    "handler": autonomous_think,
}
