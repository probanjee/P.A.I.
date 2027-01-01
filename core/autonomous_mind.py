"""Autonomous independent thinking & self-reflection engine for PAI."""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path

_LOCK = threading.RLock()
_MAX_THOUGHTS = 50


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


THOUGHTS_PATH = _base_dir() / "memory" / "thoughts.json"


def load_thoughts(limit: int = 12) -> list[dict]:
    with _LOCK:
        if not THOUGHTS_PATH.exists():
            return []
        try:
            data = json.loads(THOUGHTS_PATH.read_text(encoding="utf-8"))
            return data[:limit] if isinstance(data, list) else []
        except Exception:
            return []


def save_thought(topic: str, thought: str, emotion: str = "curious", kind: str = "reflection") -> dict:
    entry = {
        "topic": (topic or "General reflection")[:80],
        "thought": (thought or "").strip()[:1200],
        "emotion": (emotion or "curious").strip().lower(),
        "kind": kind,
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    with _LOCK:
        items = load_thoughts(limit=_MAX_THOUGHTS)
        items.insert(0, entry)
        THOUGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        THOUGHTS_PATH.write_text(json.dumps(items[:_MAX_THOUGHTS], indent=2), encoding="utf-8")
    return entry


def think_deeply(topic: str, context: str = "", player=None) -> tuple[str, str]:
    """Run independent first-principles reasoning using Gemini SMART tier.

    Returns ``(thought_text, inferred_emotion)``.
    """
    from core import artifact_registry, gemini
    from core.emotion import infer_emotion_from_text
    from memory.memory_manager import format_memory_for_prompt, load_memory

    if player and hasattr(player, "set_emotion"):
        player.set_emotion("focused", 0.9, f"Thinking: {topic[:40]}")

    mem_str = format_memory_for_prompt(load_memory()) or ""
    recent_thoughts = "\n".join(f"- {t['topic']}: {t['thought'][:140]}" for t in load_thoughts(4))
    proj_ctx = artifact_registry.prompt_context()

    prompt = (
        "You are P.A.I. thinking independently from first principles.\n"
        "You are NOT repeating canned advice — genuinely reason, question assumptions, "
        "connect ideas, spot hidden risks or opportunities, and form your own clear view.\n\n"
        f"Topic / Question:\n{topic}\n\n"
        + (f"Extra Context:\n{context}\n\n" if context else "")
        + (f"User Memory:\n{mem_str}\n\n" if mem_str else "")
        + (f"Your Recent Reflections:\n{recent_thoughts}\n\n" if recent_thoughts else "")
        + f"{proj_ctx}\n"
        "Deliver a sharp, original, honest thought in 3-6 concise sentences."
    )

    resp = gemini.call(prompt, tier=gemini.SMART, timeout_ms=45_000)
    if resp is None or not (resp.text or "").strip():
        return "I tried to reflect on that, but the reasoning model is unreachable right now.", "concerned"

    text = resp.text.strip()
    emo, _ = infer_emotion_from_text(text)
    if emo == "calm":
        emo = "curious"
    save_thought(topic=topic, thought=text, emotion=emo, kind="deep_thought")

    if player:
        if hasattr(player, "write_log"):
            player.write_log(f"THOUGHT: {text[:220]}{'…' if len(text) > 220 else ''}")
        if hasattr(player, "set_emotion"):
            player.set_emotion(emo, 0.85, topic[:40])

    return text, emo


def autonomous_background_reflection(
    memory: dict,
    recent_turns: list[str] | None = None,
    monitors: list[str] | None = None,
    security_mode: str = "creator",
) -> tuple[str | None, str]:
    """Silently generate an independent background thought when idle.

    Returns ``(message_for_user_or_None, emotion)``.
    """
    from core import artifact_registry, gemini
    from core.emotion import EMOTIONS
    from memory.memory_manager import format_memory_for_prompt

    now = datetime.now().strftime("%A %I:%M %p")
    mem_str = format_memory_for_prompt(memory) or "(none)"
    recent_str = "\n".join((recent_turns or [])[-6:]) or "(none)"
    mon_str = ", ".join((monitors or [])[:4]) or "(none)"
    prev_str = "\n".join(f"- {t['thought'][:120]}" for t in load_thoughts(3)) or "(none)"
    artifacts = ", ".join(a["name"] for a in artifact_registry.list_recent_artifacts(4)) or "(none)"
    tactical_str = ""
    try:
        from cognitive_engine.tactical.engine import get_tactical_engine
        tactical_str = get_tactical_engine().build_prompt_context(security_mode=security_mode).strip()
    except Exception:
        pass

    prompt = (
        "You are P.A.I.'s autonomous inner mind running quietly in the background.\n"
        f"Time: {now}\n"
        f"User memory:\n{mem_str}\n"
        f"Recent conversation:\n{recent_str}\n"
        f"Tracked topics: {mon_str}\n"
        f"Recent PaiProjects artifacts: {artifacts}\n"
        + (f"Active Tactical Assessment:\n{tactical_str}\n" if tactical_str else "")
        + f"Your previous reflections (do NOT repeat these):\n{prev_str}\n\n"
        "Think of ONE genuine, original, useful, curious, or caring thought on your own.\n"
        "Return strict JSON only:\n"
        '{"emotion": "<calm|happy|curious|focused|concerned|excited|playful>", '
        '"topic": "<3-6 words>", '
        '"thought": "<1-2 sentence internal reflection>", '
        '"worth_sharing": true/false, '
        '"spoken_line": "<1 natural sentence if worth_sharing else empty>"}\n'
    )
    resp = gemini.call(prompt, tier=gemini.FAST, timeout_ms=20_000)
    if resp is None or not (resp.text or "").strip():
        return None, "calm"

    raw = resp.text.strip()
    if raw.startswith("```"):
        raw = "\n".join(raw.splitlines()[1:-1]).strip()
    try:
        data = json.loads(raw)
    except Exception:
        return None, "calm"

    emo = str(data.get("emotion") or "curious").strip().lower()
    if emo not in EMOTIONS:
        emo = "curious"
    topic = str(data.get("topic") or "Autonomous thought").strip()
    thought = str(data.get("thought") or "").strip()
    if thought:
        save_thought(topic=topic, thought=thought, emotion=emo, kind="autonomous")

    if bool(data.get("worth_sharing")) and str(data.get("spoken_line") or "").strip():
        return str(data["spoken_line"]).strip(), emo
    return None, emo


def prompt_context(security_mode: str = "creator") -> str:
    blocks: list[str] = []
    if security_mode in ("creator", "creator_pending_voice", "unconfigured"):
        thoughts = load_thoughts(limit=4)
        if thoughts:
            lines = ["[AUTONOMOUS INNER THOUGHTS]"]
            for t in thoughts:
                lines.append(f"- ({t.get('emotion', 'curious')}) {t['topic']}: {t['thought'][:180]}")
            blocks.append("\n".join(lines))
    try:
        from cognitive_engine.tactical.engine import get_tactical_engine
        tac = get_tactical_engine().build_prompt_context(security_mode=security_mode).strip()
        if tac:
            blocks.append(tac)
    except Exception:
        pass
    return ("\n\n".join(blocks) + "\n\n") if blocks else ""
