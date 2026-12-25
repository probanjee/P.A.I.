"""Verified artifact & project path registry for PAI.

Prevents path hallucinations by tracking every real file, folder, draft, and
generated hologram image PAI actually creates, defaulting project drafts to
``C:\\Users\\prosu\\OneDrive\\Desktop\\PaiProjects``.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

_OS = platform.system()
_LOCK = threading.RLock()


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _projects_root() -> Path:
    preferred = Path(r"C:\Users\prosu\OneDrive\Desktop\PaiProjects")
    if _OS == "Windows":
        try:
            preferred.mkdir(parents=True, exist_ok=True)
            return preferred
        except Exception:
            pass
    fallback = Path.home() / "Desktop" / "PaiProjects"
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return fallback


def get_desktop_dir() -> Path:
    """Return the user's real Desktop directory (prefers OneDrive Desktop on Windows)."""
    if _OS == "Windows":
        od = Path.home() / "OneDrive" / "Desktop"
        if od.exists():
            return od
    elif _OS == "Linux":
        xdg = os.environ.get("XDG_DESKTOP_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Desktop"


DESKTOP_DIR = get_desktop_dir()
DEFAULT_PROJECTS_ROOT = _projects_root()
HOLO_IMAGES_DIR = DEFAULT_PROJECTS_ROOT / "HoloImages"
REGISTRY_PATH = _base_dir() / "memory" / "created_artifacts.json"
_MAX_ENTRIES = 80


def _shortcuts() -> dict[str, Path]:
    home = Path.home()
    return {
        "projects": DEFAULT_PROJECTS_ROOT,
        "paiprojects": DEFAULT_PROJECTS_ROOT,
        "pai_projects": DEFAULT_PROJECTS_ROOT,
        "holoimages": HOLO_IMAGES_DIR,
        "holo_images": HOLO_IMAGES_DIR,
        "desktop": DESKTOP_DIR,
        "downloads": Path(os.environ.get("XDG_DOWNLOAD_DIR") or (home / "Downloads")) if _OS == "Linux" else home / "Downloads",
        "documents": Path(os.environ.get("XDG_DOCUMENTS_DIR") or (home / "Documents")) if _OS == "Linux" else home / "Documents",
        "pictures": Path(os.environ.get("XDG_PICTURES_DIR") or (home / "Pictures")) if _OS == "Linux" else home / "Pictures",
        "music": Path(os.environ.get("XDG_MUSIC_DIR") or (home / "Music")) if _OS == "Linux" else home / "Music",
        "videos": Path(os.environ.get("XDG_VIDEOS_DIR") or (home / "Videos")) if _OS == "Linux" else home / "Videos",
        "home": home,
    }


def _load_raw() -> list[dict]:
    with _LOCK:
        if not REGISTRY_PATH.exists():
            return []
        try:
            data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []


def _save_raw(items: list[dict]) -> None:
    with _LOCK:
        REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        REGISTRY_PATH.write_text(json.dumps(items[:_MAX_ENTRIES], indent=2), encoding="utf-8")


def register_artifact(path: str | Path, kind: str = "file", label: str = "") -> str:
    """Record a real existing file/folder/image path created or saved by PAI."""
    try:
        resolved = str(Path(path).expanduser().resolve())
    except Exception:
        resolved = str(path)
    entry = {
        "path": resolved,
        "name": Path(resolved).name,
        "kind": kind,
        "label": (label or Path(resolved).name)[:80],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    with _LOCK:
        items = [x for x in _load_raw() if str(x.get("path", "")).lower() != resolved.lower()]
        items.insert(0, entry)
        _save_raw(items)
    return resolved


def list_recent_artifacts(limit: int = 12, existing_only: bool = True) -> list[dict]:
    out: list[dict] = []
    for item in _load_raw():
        p_str = str(item.get("path") or "")
        if not p_str:
            continue
        p = Path(p_str)
        exists = p.exists()
        if existing_only and not exists:
            continue
        rec = dict(item)
        rec["exists"] = exists
        out.append(rec)
        if len(out) >= limit:
            break
    return out


def resolve_project_path(raw: str = "", name: str = "", default_to_projects: bool = True) -> Path:
    """Resolve shortcuts and relative paths cleanly against PaiProjects."""
    shortcuts = _shortcuts()
    raw_clean = (raw or "").strip().strip('"').strip("'")
    name_clean = (name or "").strip().strip('"').strip("'")

    if not raw_clean:
        base = DEFAULT_PROJECTS_ROOT if default_to_projects else shortcuts["desktop"]
        return (base / name_clean) if name_clean else base

    lower = raw_clean.lower()
    if lower in shortcuts:
        base = shortcuts[lower]
        return (base / name_clean) if name_clean else base

    head, sep, rest = raw_clean.replace("\\", "/").partition("/")
    if sep and head.lower() in shortcuts:
        rest = rest.strip("/")
        base = shortcuts[head.lower()] / rest if rest else shortcuts[head.lower()]
        return (base / name_clean) if name_clean else base

    candidate = Path(raw_clean).expanduser()
    if not candidate.is_absolute() and default_to_projects:
        candidate = DEFAULT_PROJECTS_ROOT / candidate
    return (candidate / name_clean) if name_clean else candidate


def find_artifact(query: str) -> Path | None:
    """Locate a real existing file/folder by path, tracked registry, or PaiProjects scan."""
    q = (query or "").strip().strip('"').strip("'")
    if not q:
        return DEFAULT_PROJECTS_ROOT if DEFAULT_PROJECTS_ROOT.exists() else None

    # 1. Direct path / shortcut
    direct = resolve_project_path(q, default_to_projects=True)
    if direct.exists():
        return direct.resolve()
    direct_desk = resolve_project_path(q, default_to_projects=False)
    if direct_desk.exists():
        return direct_desk.resolve()

    q_low = q.lower()
    # 2. Tracked registry (exact filename first, then substring)
    recent = list_recent_artifacts(limit=_MAX_ENTRIES, existing_only=True)
    for item in recent:
        if item["name"].lower() == q_low or item["label"].lower() == q_low:
            return Path(item["path"])
    for item in recent:
        if q_low in item["name"].lower() or q_low in item["label"].lower() or q_low in item["path"].lower():
            return Path(item["path"])

    # 3. Shallow scan inside DEFAULT_PROJECTS_ROOT (depth <= 3)
    if DEFAULT_PROJECTS_ROOT.exists():
        try:
            root_parts = len(DEFAULT_PROJECTS_ROOT.parts)
            best_sub: Path | None = None
            for item in DEFAULT_PROJECTS_ROOT.rglob("*"):
                if len(item.parts) - root_parts > 3:
                    continue
                nm = item.name.lower()
                if nm == q_low or item.stem.lower() == q_low:
                    return item.resolve()
                if best_sub is None and q_low in nm:
                    best_sub = item.resolve()
            if best_sub is not None:
                return best_sub
        except Exception:
            pass

    return None


def open_in_explorer(target: str = "") -> tuple[bool, str]:
    """Open a real folder or reveal a real file in File Explorer / Finder / Files."""
    raw = (target or "").strip()
    if raw.lower() in ("", "projects", "paiprojects", "last", "latest", "recent"):
        if raw.lower() in ("last", "latest", "recent"):
            rec = list_recent_artifacts(limit=1, existing_only=True)
            resolved = Path(rec[0]["path"]) if rec else DEFAULT_PROJECTS_ROOT
        else:
            DEFAULT_PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
            resolved = DEFAULT_PROJECTS_ROOT
    else:
        found = find_artifact(raw)
        if found is None:
            recent = list_recent_artifacts(limit=5, existing_only=True)
            hints = ", ".join(r["path"] for r in recent) if recent else str(DEFAULT_PROJECTS_ROOT)
            return (
                False,
                f"Path does not exist on disk: '{raw}'. "
                f"Do NOT invent a path. Real recent paths: {hints}",
            )
        resolved = found

    try:
        if _OS == "Windows":
            if resolved.is_file():
                subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
            else:
                subprocess.Popen(["explorer.exe", str(resolved)])
        elif _OS == "Darwin":
            if resolved.is_file():
                subprocess.Popen(["open", "-R", str(resolved)])
            else:
                subprocess.Popen(["open", str(resolved)])
        else:
            folder = resolved.parent if resolved.is_file() else resolved
            subprocess.Popen(["xdg-open", str(folder)])
        verb = "Revealed file" if resolved.is_file() else "Opened folder"
        return True, f"{verb} in File Explorer: {resolved}"
    except Exception as e:
        return False, f"Failed to open File Explorer for '{resolved}': {e}"


def prompt_context() -> str:
    """Grounded real-path context injected into Gemini's system instruction."""
    DEFAULT_PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    recent = list_recent_artifacts(limit=10, existing_only=True)
    lines = [
        "[VERIFIED PROJECT PATHS — ANTI-HALLUCINATION]",
        f"Default project drafts folder: {DEFAULT_PROJECTS_ROOT}",
        f"Default 3D hologram images folder: {HOLO_IMAGES_DIR}",
        "RULE: NEVER invent, guess, or shorten file paths. Only cite exact paths returned by a tool or listed below.",
        "RULE: When creating new drafts/files/projects without an explicit path, save under `projects` (C:\\Users\\prosu\\OneDrive\\Desktop\\PaiProjects).",
        "RULE: When asked to open/show/reveal a file or folder in File Explorer, call `file_controller(action='open_explorer', path=<exact_path_or_name>)` or `desktop_control(action='open_explorer', path=<exact_path_or_name>)`. Pass 'last' for the most recently created item.",
    ]
    if recent:
        lines.append("Recently verified existing artifacts created by PAI:")
        for item in recent:
            lines.append(f"  - [{item.get('kind', 'file')}] {item['path']}")
    else:
        lines.append("Recently verified artifacts: none logged yet (check `file_controller(action='list', path='projects')`).")
    return "\n".join(lines) + "\n\n"
