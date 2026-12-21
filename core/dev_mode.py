"""
PAI ∂ 2.0 ("Dev Mode") — Creator-gated developer engine & Sys Knot ∇ sandbox.

Capabilities:
  * Dedicated voice/text trigger phrases:
      - "Prosenjit enable developer mode"
      - "Prosenjit disable developer mode"
  * Sys Knot ∇ project-root sandboxing (prevents path escapes outside the
    active workspace root and flags destructive shell commands for UI confirmation).
  * Pure-stdlib AST codebase indexer for Python repositories (plus lightweight
    JS/TS/JSON/Markdown tracking and Git branch/status snapshot).
  * Integrated sandboxed terminal execution with Python traceback tracing and
    AST/compile syntax linting.
  * Offline local code-LLM fallback via localhost Ollama (``127.0.0.1:11434``),
    never sending source code to external third-party servers.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

DEV_MODE_COLOR = "#ff1e3a"          # Cybernetic Crimson Red HUD accent
SECURITY_VERSION_STD = "4.0.3-V"
SECURITY_VERSION_DEV = "∇"

_WIN_HIDE = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}

_SKIP_DIRS = frozenset({
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__",
    "dist", "build", ".idea", ".vscode", "vendor",
})

_TEXT_EXTS = frozenset({
    ".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".md", ".toml", ".yaml", ".yml",
    ".html", ".css", ".ps1", ".sh",
})

_DESTRUCTIVE_RE = re.compile(
    r"(?:\brm\s+-[a-z]*[rf]|rmdir\s+/s|del\s+/[sq]|remove-item\b.*-recurse|"
    r"\bformat\s+[a-z]:|\bdiskpart\b|\bshutdown\b|\breboot\b|"
    r"\breg\s+delete\b|\bgit\s+push\s+--force\b|\bgit\s+reset\s+--hard\b|"
    r"\bdrop\s+table\b|\btruncate\s+table\b)",
    re.IGNORECASE,
)

_ENABLE_RE = re.compile(
    r"\b(?:prosenjit|pai|pi)?\s*(?:enable|activate|enter|start|turn\s+on)\s+(?:dev(?:eloper)?)\s+mode\b",
    re.IGNORECASE,
)
_CREATOR_ENABLE_RE = re.compile(
    r"\binitiali[sz]e[d]?\s+(?:dev(?:eloper)?)\s+mode\s+code\s+(?:10|ten)\b",
    re.IGNORECASE,
)
_CREATOR_CODE_GREEN_RE = re.compile(
    r"\bcreator\s+in\s+code\s+initiali[sz]e[d]?\s+activate\s+(?:pai|pi|pie|p\s*a\s*i)\s+code\s+green\b",
    re.IGNORECASE,
)
_DISABLE_RE = re.compile(
    r"\b(?:prosenjit|pai|pi)?\s*(?:disable|deactivate|exit|leave|stop|turn\s+off)\s+(?:dev(?:eloper)?)\s+mode\b",
    re.IGNORECASE,
)


def _norm_phrase(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())).strip()


def is_creator_code_green_phrase(text: str) -> bool:
    """Emergency Creator voice-fallback override (requires verified Creator 3D face)."""
    return bool(_CREATOR_CODE_GREEN_RE.search(_norm_phrase(text)))


def is_creator_dev_mode_phrase(text: str) -> bool:
    """Creator-only Dev Mode activation phrase: 'initialized dev mode code 10'."""
    return bool(_CREATOR_ENABLE_RE.search(_norm_phrase(text)))


def is_dev_mode_enable_phrase(text: str) -> bool:
    """Normal-User-only Dev Mode phrase ('activate dev mode', etc.)."""
    norm = _norm_phrase(text)
    if _CREATOR_ENABLE_RE.search(norm):
        return False
    return bool(_ENABLE_RE.search(norm))


def is_dev_mode_disable_phrase(text: str) -> bool:
    return bool(_DISABLE_RE.search(_norm_phrase(text)))


def default_workspace_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resolve_workspace_root(workspace: str | Path | None = None) -> Path:
    if not workspace:
        return default_workspace_root()
    p = Path(str(workspace)).expanduser()
    return p.resolve() if p.exists() else default_workspace_root()


def is_path_within_root(target: str | Path, root: str | Path) -> bool:
    """Sys Knot ∇ guard: True iff ``target`` resolves inside ``root``."""
    try:
        r = Path(root).resolve()
        t = Path(target)
        t_res = (r / t).resolve() if not t.is_absolute() else t.resolve()
        t_res.relative_to(r)
        return True
    except Exception:
        return False


def is_destructive_command(command: str) -> bool:
    """True when a shell command matches high-risk patterns needing confirmation."""
    return bool(_DESTRUCTIVE_RE.search(command or ""))


def parse_traceback(output: str) -> list[dict]:
    """Extract Python traceback locations (file, line) from command output."""
    hits = []
    for m in re.finditer(r'File ["\']([^"\']+)["\'],\s+line\s+(\d+)', output or ""):
        hits.append({"file": m.group(1), "line": int(m.group(2))})
    return hits


def _git_summary(root: Path) -> dict:
    info = {"is_git": False, "branch": "", "dirty_count": 0}
    if not (root / ".git").exists():
        return info
    try:
        br = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=4, **_WIN_HIDE,
        )
        st = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True, text=True, timeout=4, **_WIN_HIDE,
        )
        if br.returncode == 0:
            info["is_git"] = True
            info["branch"] = br.stdout.strip()
        if st.returncode == 0:
            info["dirty_count"] = len([ln for ln in st.stdout.splitlines() if ln.strip()])
    except Exception:
        pass
    return info


def index_workspace(root: str | Path | None = None, max_files: int = 300) -> dict:
    """Walk ``root`` and build a compact AST symbol & Git status index."""
    ws = resolve_workspace_root(root)
    files_indexed = 0
    total_lines = 0
    py_symbols: dict[str, dict] = {}
    ext_counts: dict[str, int] = {}
    syntax_errors: list[dict] = []

    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for fname in sorted(filenames):
            if files_indexed >= max_files:
                break
            fpath = Path(dirpath) / fname
            if not is_path_within_root(fpath, ws):
                continue
            ext = fpath.suffix.lower()
            if ext not in _TEXT_EXTS:
                continue
            rel = str(fpath.relative_to(ws)).replace("\\", "/")
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
            files_indexed += 1
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            total_lines += src.count("\n") + (1 if src else 0)
            if ext == ".py":
                try:
                    tree = ast.parse(src, filename=rel)
                    classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
                    funcs = [
                        n.name for n in tree.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    py_symbols[rel] = {"classes": classes[:20], "functions": funcs[:30]}
                except SyntaxError as e:
                    syntax_errors.append({
                        "file": rel,
                        "line": e.lineno or 0,
                        "msg": e.msg or "syntax error",
                    })
        if files_indexed >= max_files:
            break

    return {
        "workspace": str(ws),
        "files_indexed": files_indexed,
        "total_lines": total_lines,
        "extensions": ext_counts,
        "python_modules": py_symbols,
        "syntax_errors": syntax_errors,
        "git": _git_summary(ws),
    }


def format_index_summary(idx: dict) -> str:
    git = idx.get("git", {})
    gline = (
        f"Git: branch '{git.get('branch')}' ({git.get('dirty_count', 0)} modified/untracked)"
        if git.get("is_git") else "Git: not a repository"
    )
    exts = ", ".join(f"{k}:{v}" for k, v in sorted(idx.get("extensions", {}).items())) or "none"
    mods = idx.get("python_modules", {})
    top_mods = sorted(
        mods.items(),
        key=lambda kv: len(kv[1].get("classes", [])) + len(kv[1].get("functions", [])),
        reverse=True,
    )[:10]
    lines = [
        f"Workspace: {idx.get('workspace')}",
        f"Files indexed: {idx.get('files_indexed')} ({idx.get('total_lines'):,} lines)",
        f"Types: {exts}",
        gline,
        f"Syntax errors: {len(idx.get('syntax_errors', []))}",
    ]
    if top_mods:
        lines.append("Key Python modules:")
        for rel, sym in top_mods:
            c = len(sym.get("classes", []))
            f = len(sym.get("functions", []))
            lines.append(f"  - {rel} ({c} classes, {f} functions)")
    for err in idx.get("syntax_errors", [])[:5]:
        lines.append(f"  [!] {err['file']}:{err['line']} — {err['msg']}")
    return "\n".join(lines)


def lint_python_files(root: str | Path | None = None, files: list[str] | None = None) -> dict:
    """AST-lint Python files strictly inside ``root`` (Sys Knot ∇ enforced)."""
    ws = resolve_workspace_root(root)
    errors: list[dict] = []
    checked = 0
    targets: list[Path] = []

    if files:
        for f in files:
            p = Path(f)
            full = (ws / p).resolve() if not p.is_absolute() else p.resolve()
            if not is_path_within_root(full, ws):
                errors.append({"file": str(f), "line": 0, "msg": "blocked by Sys Knot ∇ (outside workspace)"})
                continue
            if full.is_file() and full.suffix.lower() == ".py":
                targets.append(full)
    else:
        for dirpath, dirnames, filenames in os.walk(ws):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            for fname in sorted(filenames):
                if fname.endswith(".py"):
                    targets.append(Path(dirpath) / fname)

    for full in targets:
        checked += 1
        rel = str(full.relative_to(ws)).replace("\\", "/")
        try:
            ast.parse(full.read_text(encoding="utf-8", errors="ignore"), filename=rel)
        except SyntaxError as e:
            errors.append({"file": rel, "line": e.lineno or 0, "msg": e.msg or "syntax error"})

    return {"workspace": str(ws), "checked": checked, "errors": errors, "ok": len(errors) == 0}


def run_workspace_command(command: str, root: str | Path | None = None, timeout: int = 60) -> dict:
    """Execute a shell command sandboxed to ``cwd=root`` with traceback parsing."""
    ws = resolve_workspace_root(root)
    cmd = (command or "").strip()
    if not cmd:
        return {"ok": False, "exit_code": -1, "stdout": "", "stderr": "Empty command.", "trace": []}
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=max(5, min(180, int(timeout))),
            **_WIN_HIDE,
        )
        out = (proc.stdout or "")[-4000:]
        err = (proc.stderr or "")[-4000:]
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": out,
            "stderr": err,
            "trace": parse_traceback(err + "\n" + out),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit_code": -1, "stdout": "", "stderr": f"Timed out after {timeout}s.", "trace": []}
    except Exception as e:
        return {"ok": False, "exit_code": -1, "stdout": "", "stderr": str(e), "trace": []}


def query_offline_code_llm(prompt: str, workspace_summary: str = "") -> str:
    """Query a local Ollama code model on ``127.0.0.1:11434`` (strictly offline)."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=0.6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        if not models:
            return "Offline LLM fallback: Ollama is running, but no local code model is installed."
        # Prefer dedicated code models if present
        model = next(
            (m for m in models if any(k in m.lower() for k in ("coder", "code", "qwen", "deepseek", "llama"))),
            models[0],
        )
        payload = json.dumps({
            "model": model,
            "prompt": (f"Workspace context:\n{workspace_summary}\n\nTask:\n{prompt}" if workspace_summary else prompt),
            "stream": False,
        }).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45.0) as r:
            ans = json.loads(r.read().decode("utf-8")).get("response", "").strip()
        return f"[Offline {model}]\n{ans}" if ans else f"[Offline {model}] Empty response."
    except Exception:
        return (
            "Offline local code LLM unavailable (no server detected at http://127.0.0.1:11434). "
            "Install Ollama with a code model (e.g. `ollama pull qwen2.5-coder`) for offline diffs."
        )


@dataclass
class DevModeState:
    active: bool = False
    workspace: Path = field(default_factory=default_workspace_root)
    last_index: dict | None = None

    @property
    def security_version(self) -> str:
        return SECURITY_VERSION_DEV if self.active else SECURITY_VERSION_STD
