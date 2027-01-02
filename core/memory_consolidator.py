"""Automatic cross-restart persistent memory extraction & PostgreSQL/JSON sync."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import threading
from typing import Any


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


_CREATOR_MODES = frozenset({"creator", "creator_pending_voice", "unconfigured"})
_VALID_CATEGORIES = ("identity", "preferences", "projects", "relationships", "contacts", "wishes", "notes")
_DEFAULT_GUEST_PATH = _pai_root() / "memory" / "guest_facts.json"


def _slug(raw: str, max_len: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    return (s[:max_len].strip("_") or "item")


def _clean_phone(raw: str) -> str:
    return re.sub(r"[\s\-()]", "", (raw or "").strip())


_EXTRACT_RULES: list[tuple[str, re.Pattern[str], float, Any]] = [
    # Preferences
    (
        "preferences",
        re.compile(r"\bmy favou?rite ([a-zA-Z0-9 _-]{2,24}) is ([^.!?\n]{2,120})", re.I),
        0.92,
        lambda m: (f"favorite_{_slug(m.group(1), 24)}", m.group(2).strip()),
    ),
    (
        "preferences",
        re.compile(r"\b(?:i\s+(?:always|usually|strictly)?\s*prefer|i\s+like\s+using)\s+([^.!?\n]{3,140})", re.I),
        0.86,
        lambda m: (f"pref_{_slug(m.group(1), 28)}", m.group(1).strip()),
    ),
    # Projects & deadlines
    (
        "projects",
        re.compile(
            r"\b(?:i am|i'm|we are|we're)\s+(?:building|working on|developing|creating)\s+([^.!?\n]{3,140})",
            re.I,
        ),
        0.88,
        lambda m: (_slug(m.group(1), 32), m.group(1).strip()),
    ),
    (
        "projects",
        re.compile(r"\b(?:my|our)\s+project\s+([a-zA-Z0-9 ._-]{2,40})\s+is\s+([^.!?\n]{3,140})", re.I),
        0.90,
        lambda m: (_slug(m.group(1), 32), f"{m.group(1).strip()}: {m.group(2).strip()}"),
    ),
    # Contacts & Phone numbers (used by real phone calls + CRM)
    (
        "contacts",
        re.compile(
            r"\b([A-Z][a-zA-Z]{1,24}(?:\s+[A-Z][a-zA-Z]{1,24})?)'s\s+(?:phone|mobile|cell|number)\s+(?:is\s+)?(\+?\d[\d\s\-()]{6,18}\d)",
            re.I,
        ),
        0.95,
        lambda m: (f"phone_{_slug(m.group(1), 24)}", f"{m.group(1).strip()} | {_clean_phone(m.group(2))}"),
    ),
    (
        "contacts",
        re.compile(
            r"\b(?:my\s+(?:boss|manager|brother|sister|mom|mother|dad|father|friend|mobile|phone)\s+(?:number\s+)?is)\s+(\+?\d[\d\s\-()]{6,18}\d)",
            re.I,
        ),
        0.95,
        lambda m: ("boss_or_self_phone", _clean_phone(m.group(1))),
    ),
    (
        "contacts",
        re.compile(
            r"\bsave\s+contact\s+([a-zA-Z ]{2,30}?)\s+(\+?\d[\d\s\-()]{6,18}\d)\b",
            re.I,
        ),
        0.96,
        lambda m: (f"phone_{_slug(m.group(1), 24)}", f"{m.group(1).strip()} | {_clean_phone(m.group(2))}"),
    ),
    # Identity / location / role
    (
        "identity",
        re.compile(r"\bi\s+(?:live|am based)\s+in\s+([a-zA-Z ,.-]{2,50})", re.I),
        0.90,
        lambda m: ("location", m.group(1).strip(" .")),
    ),
    (
        "identity",
        re.compile(r"\b(?:call me|my name is)\s+([A-Z][a-zA-Z .'-]{1,36})", re.I),
        0.90,
        lambda m: ("preferred_name", m.group(1).strip(" .")),
    ),
    # Relationships
    (
        "relationships",
        re.compile(
            r"\bmy\s+(friend|brother|sister|mother|mom|father|dad|boss|partner|mentor|teammate)\s+(?:name(?:d)?\s+is|is)\s+([A-Z][a-zA-Z .'-]{1,36})",
            re.I,
        ),
        0.88,
        lambda m: (m.group(1).lower(), m.group(2).strip(" .")),
    ),
    # Interview / Goals / Wishes
    (
        "wishes",
        re.compile(r"\b(?:i want to|my goal is to|i plan to)\s+([^.!?\n]{4,140})", re.I),
        0.84,
        lambda m: (f"goal_{_slug(m.group(1), 26)}", m.group(1).strip()),
    ),
]


def extract_facts_from_text(text: str) -> list[dict[str, Any]]:
    """Fast deterministic fact extraction from a user utterance (<2 ms, zero network)."""
    raw = (text or "").strip()
    if len(raw) < 6 or raw.endswith("?"):
        return []
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for cat, pat, conf, builder in _EXTRACT_RULES:
        for m in pat.finditer(raw):
            try:
                key, val = builder(m)
            except Exception:
                continue
            key = _slug(key, 48)
            val = (val or "").strip()
            if not key or not val or len(val) > 300:
                continue
            if (cat, key) in seen:
                continue
            seen.add((cat, key))
            found.append({
                "category": cat,
                "key": key,
                "value": val,
                "confidence": conf,
                "source": "auto_turn",
            })
    return found


class MemoryConsolidator:
    """Durable multi-store persistent memory coordinator (JSON + PostgreSQL)."""

    def __init__(
        self,
        *,
        use_global_long_term: bool = True,
        fallback_facts_path: Path | None = None,
        guest_facts_path: Path | None = None,
        sync_postgres: bool = True,
        database_url: str | None = None,
    ):
        self._use_global = bool(use_global_long_term)
        self._fallback_path = fallback_facts_path
        self._guest_path = guest_facts_path or _DEFAULT_GUEST_PATH
        self._sync_pg = bool(sync_postgres)
        self._db_url = database_url
        self._lock = threading.RLock()
        self._tables_ready = False

    def _ensure_tables(self) -> bool:
        if not self._sync_pg:
            return False
        if self._tables_ready:
            return True
        from cognitive_engine.cognition.models import ensure_cognitive_tables
        self._tables_ready = ensure_cognitive_tables(self._db_url)
        return self._tables_ready

    def _load_json_dict(self, path: Path) -> dict:
        with self._lock:
            if not path.exists():
                return {c: {} for c in _VALID_CATEGORIES}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {c: {} for c in _VALID_CATEGORIES}
            except Exception:
                return {c: {} for c in _VALID_CATEGORIES}

    def _save_json_dict(self, path: Path, data: dict) -> None:
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def upsert_fact(
        self,
        category: str,
        key: str,
        value: str,
        *,
        security_mode: str = "creator",
        confidence: float = 0.9,
        source: str = "manual",
        pinned: bool = False,
    ) -> dict[str, Any]:
        cat = category if category in _VALID_CATEGORIES else "notes"
        k = _slug(key, 64)
        v = (value or "").strip()[:380]
        is_creator = security_mode in _CREATOR_MODES
        bucket = "creator" if is_creator else "normal"
        today = datetime.now().strftime("%Y-%m-%d")

        if is_creator:
            if self._use_global:
                from memory.memory_manager import load_memory, save_memory
                mem = load_memory()
                mem.setdefault(cat, {})
                prev = mem[cat].get(k) if isinstance(mem[cat].get(k), dict) else {}
                mem[cat][k] = {
                    "value": v,
                    "updated": today,
                    "pinned": bool(pinned or prev.get("pinned", False)),
                    "source": source,
                }
                save_memory(mem)
            elif self._fallback_path is not None:
                data = self._load_json_dict(self._fallback_path)
                data.setdefault(cat, {})[k] = {
                    "value": v, "updated": today, "pinned": bool(pinned), "source": source
                }
                self._save_json_dict(self._fallback_path, data)
        else:
            data = self._load_json_dict(self._guest_path)
            data.setdefault(cat, {})[k] = {
                "value": v, "updated": today, "pinned": bool(pinned), "source": source
            }
            self._save_json_dict(self._guest_path, data)

        if self._ensure_tables():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope
                from cognitive_engine.cognition.models import CognitiveMemoryFact

                url = self._db_url or get_config().postgres_url
                row_id = f"{bucket}:{cat}:{k}"[:128]
                with session_scope(url) as db:
                    row = db.get(CognitiveMemoryFact, row_id)
                    if row is None:
                        db.add(CognitiveMemoryFact(
                            id=row_id,
                            security_mode=bucket,
                            category=cat,
                            fact_key=k,
                            fact_value=v,
                            confidence=float(confidence),
                            source=source,
                            pinned=bool(pinned),
                        ))
                    else:
                        row.fact_value = v
                        row.confidence = max(float(confidence), float(row.confidence or 0.0))
                        row.source = source
                        if pinned:
                            row.pinned = True
                        row.updated_at = datetime.now(timezone.utc)
            except Exception:
                pass

        return {"category": cat, "key": k, "value": v, "security_mode": bucket, "pinned": bool(pinned)}

    def consolidate_turn(
        self,
        speaker: str,
        text: str,
        *,
        security_mode: str = "creator",
    ) -> list[dict[str, Any]]:
        if (speaker or "").strip().lower() != "user":
            return []
        if security_mode in ("locked", "voice_mismatch"):
            return []
        facts = extract_facts_from_text(text)
        stored: list[dict[str, Any]] = []
        for f in facts:
            stored.append(self.upsert_fact(
                f["category"], f["key"], f["value"],
                security_mode=security_mode,
                confidence=f["confidence"],
                source=f["source"],
            ))
        return stored

    def consolidate_session_ai(
        self,
        turns: list[str],
        *,
        security_mode: str = "creator",
    ) -> list[dict[str, Any]]:
        """Deep structured extraction over a short transcript tail via Gemini FAST."""
        if not turns or security_mode in ("locked", "voice_mismatch"):
            return []
        joined = "\n".join(str(t)[:220] for t in turns[-10:])
        prompt = (
            "Extract ONLY stable personal facts, preferences, active projects, deadlines, "
            "or contact numbers from this conversation. Ignore transient greetings.\n"
            f"Conversation:\n{joined}\n\n"
            "Return JSON list of objects: [{\"category\":\"identity|preferences|projects|relationships|contacts|wishes|notes\",\"key\":\"short_key\",\"value\":\"concise value\"}]. "
            "If nothing durable, return []."
        )
        try:
            from core import gemini
            data = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=10_000, default=[])
        except Exception:
            data = []
        if not isinstance(data, list):
            return []
        out: list[dict[str, Any]] = []
        for item in data[:8]:
            if not isinstance(item, dict):
                continue
            cat = str(item.get("category") or "notes").strip().lower()
            key = str(item.get("key") or "").strip()
            val = str(item.get("value") or "").strip()
            if key and val:
                out.append(self.upsert_fact(
                    cat, key, val, security_mode=security_mode,
                    confidence=0.88, source="llm_consolidator",
                ))
        return out

    def list_facts(
        self,
        *,
        security_mode: str = "creator",
        category: str = "",
        query: str = "",
    ) -> list[dict[str, Any]]:
        if security_mode in ("locked", "voice_mismatch"):
            return []
        is_creator = security_mode in _CREATOR_MODES
        if is_creator and self._use_global:
            from memory.memory_manager import load_memory
            raw = load_memory()
        elif is_creator and self._fallback_path is not None:
            raw = self._load_json_dict(self._fallback_path)
        else:
            raw = self._load_json_dict(self._guest_path)

        q = (query or "").strip().lower()
        cat_f = (category or "").strip().lower()
        rows: list[dict[str, Any]] = []
        for cat, items in raw.items():
            if cat not in _VALID_CATEGORIES or not isinstance(items, dict):
                continue
            if cat_f and cat != cat_f:
                continue
            for key, entry in items.items():
                if isinstance(entry, dict):
                    val = str(entry.get("value") or "").strip()
                    upd = str(entry.get("updated") or "")
                    pinned = bool(entry.get("pinned", False))
                    src = str(entry.get("source") or "stored")
                else:
                    val = str(entry or "").strip()
                    upd, pinned, src = "", False, "stored"
                if not val:
                    continue
                if q and (q not in cat and q not in key.lower() and q not in val.lower()):
                    continue
                rows.append({
                    "category": cat,
                    "key": key,
                    "value": val,
                    "updated": upd,
                    "pinned": pinned,
                    "source": src,
                })
        rows.sort(key=lambda r: (not r["pinned"], r["updated"] or "0000-00-00"), reverse=False)
        rows.sort(key=lambda r: (1 if r["pinned"] else 0, r["updated"] or ""), reverse=True)
        return rows

    def pin_fact(self, key: str, category: str = "notes", pinned: bool = True, security_mode: str = "creator") -> str:
        is_creator = security_mode in _CREATOR_MODES
        k = _slug(key, 64)
        cat = category if category in _VALID_CATEGORIES else "notes"
        if is_creator and self._use_global:
            from memory.memory_manager import pin_memory
            return pin_memory(k, category=cat, pinned=pinned)
        target = self._fallback_path if is_creator else self._guest_path
        if target is None:
            return f"Not found: {cat}/{k}"
        data = self._load_json_dict(target)
        entry = (data.get(cat) or {}).get(k)
        if isinstance(entry, dict):
            entry["pinned"] = bool(pinned)
            self._save_json_dict(target, data)
            return f"{'Pinned' if pinned else 'Unpinned'}: {cat}/{k}"
        return f"Not found: {cat}/{k}"

    def delete_fact(self, key: str, category: str = "notes", security_mode: str = "creator") -> str:
        is_creator = security_mode in _CREATOR_MODES
        k = _slug(key, 64)
        cat = category if category in _VALID_CATEGORIES else "notes"
        if is_creator and self._use_global:
            from memory.memory_manager import forget
            res = forget(k, category=cat)
        else:
            target = self._fallback_path if is_creator else self._guest_path
            res = f"Not found: {cat}/{k}"
            if target is not None:
                data = self._load_json_dict(target)
                if k in (data.get(cat) or {}):
                    del data[cat][k]
                    self._save_json_dict(target, data)
                    res = f"Forgotten: {cat}/{k}"
        if self._ensure_tables():
            try:
                from visual_engine.config import get_config
                from visual_engine.db.session import session_scope
                from cognitive_engine.cognition.models import CognitiveMemoryFact

                bucket = "creator" if is_creator else "normal"
                url = self._db_url or get_config().postgres_url
                with session_scope(url) as db:
                    row = db.get(CognitiveMemoryFact, f"{bucket}:{cat}:{k}"[:128])
                    if row is not None:
                        db.delete(row)
            except Exception:
                pass
        return res
