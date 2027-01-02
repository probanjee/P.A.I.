"""
Action discovery, validation, and dispatch — the built-in twin of plugin_loader.

Every actions/*.py that exposes a module-level ``TOOL`` dict is auto-discovered
here, exactly like a drop-in plugin, so main.py never has to hardcode a tool
declaration or a dispatch branch for it. Adding a new bundled action is then the
same one-file operation as writing a plugin: define ``TOOL`` and a handler.

``TOOL`` shape (see actions/open_app.py for a live example):

    TOOL = {
        "name":        "open_app",              # unique, ^[a-zA-Z_][a-zA-Z0-9_]{0,63}$
        "description":  "...",                   # what Gemini reads to route the call
        "parameters":  {"type": "OBJECT", ...}, # Gemini function-declaration schema
        "handler":      open_app,                # the callable to run
    }

The handler is invoked through signature introspection: it receives ``parameters``
plus whichever of ``player`` / ``speak`` / ``response`` / ``session_memory`` it
actually declares — so existing action signatures work unchanged.

Discovery runs once at startup; import errors, validation errors, and name
collisions are logged and the offending file is skipped — they NEVER raise out
of discover_actions() and never abort the scan of the remaining files.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import inspect
import re
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_VERSION_RE = re.compile(r"^(1|2)\.\d+(?:\.\d+)?$")
_ALLOWED_SECURITY_TIERS = ("normal", "creator")
_DEFAULT_PARAMS = {"type": "OBJECT", "properties": {}}
_CTX_KEYS = ("player", "speak", "response", "session_memory", "security_manager")


# A tool may declare that the model should NOT be held up waiting for it.
# `behavior` goes to the API with the declaration; `scheduling` decides when the
# eventual result is allowed back into the conversation:
#   WHEN_IDLE  — wait for a gap in the speech (the sane default)
#   SILENT     — record it, do not prompt a reply (the tool already announced)
#   INTERRUPT  — cut in immediately (only when the answer cannot wait)
_BEHAVIORS = ("BLOCKING", "NON_BLOCKING")
_SCHEDULING = ("WHEN_IDLE", "SILENT", "INTERRUPT")


def _opt_upper(value, allowed: tuple[str, ...]) -> Optional[str]:
    v = str(value or "").strip().upper()
    return v if v in allowed else None


@dataclass
class ActionRecord:
    name: str
    description: str = ""
    parameters: dict = field(default_factory=lambda: dict(_DEFAULT_PARAMS))
    handler: Optional[Callable] = None
    file: str = ""
    valid: bool = False
    error: str = ""
    behavior: Optional[str] = None     # None = the API's default (blocking)
    scheduling: Optional[str] = None   # None = the API's default (WHEN_IDLE)
    version: str = ""
    security_tier: str = ""
    sha256: str = ""


class ActionRegistry:
    def __init__(self, actions: dict[str, ActionRecord], logger: Callable[[str], None]):
        self._actions = actions          # name -> ActionRecord, VALID entries only
        self._all_records: list[ActionRecord] = []
        self._logger = logger

    # -- called by main.py at LiveConnectConfig build time --
    def get_tool_declarations(self) -> list[dict]:
        out = []
        for rec in self._actions.values():
            decl = {"name": rec.name, "description": rec.description,
                    "parameters": rec.parameters}
            if rec.behavior:
                decl["behavior"] = rec.behavior
            out.append(decl)
        return out

    def has(self, name: str) -> bool:
        return name in self._actions

    def scheduling(self, name: str) -> Optional[str]:
        """How this action's result should re-enter the conversation, if it said."""
        rec = self._actions.get(name)
        return rec.scheduling if rec else None

    def names(self) -> set[str]:
        return set(self._actions.keys())

    # -- called by main.py from _execute_tool --
    def run(self, name: str, parameters: dict, ctx: dict | None = None) -> str:
        rec = self._actions.get(name)
        if rec is None or not rec.valid:
            return f"Action '{name}' is not available."
        try:
            return _call_handler(rec.handler, parameters, ctx or {}) or "Done."
        except Exception as e:
            self._logger(f"Action '{name}' crashed during run(): {e}")
            traceback.print_exc()
            return f"Tool '{name}' failed: {e}"


def _call_handler(fn: Callable, parameters: dict, ctx: dict) -> str:
    """Invoke the handler passing only the context kwargs it actually declares
    (or all of them if it has **kwargs), so each action's existing signature
    works unchanged."""
    sig = inspect.signature(fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs = {}
    for key in _CTX_KEYS:
        if has_var_kw or key in sig.parameters:
            kwargs[key] = ctx.get(key)
    return fn(parameters=parameters, **kwargs)


def _verify_action_file(path: Path) -> tuple[bool, str, dict | None]:
    """Static pre-import integrity check using ``ast.parse`` (zero code executed).

    Returns ``(is_action, error_msg, meta)``:
      * ``(False, "", None)``   — helper module with no module-level ``TOOL``; skip silently.
      * ``(False, msg, None)``  — file declares ``TOOL`` (or fails parsing) but failed
                                  integrity checks; reject BEFORE importing.
      * ``(True,  "",  meta)``  — verified ``TOOL`` metadata + file SHA-256 digest.
    """
    try:
        raw_bytes = path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        src = raw_bytes.decode("utf-8", errors="strict")
    except Exception as e:
        return False, f"Pre-import integrity check failed (unreadable UTF-8): {e}", None

    try:
        tree = ast.parse(src, filename=path.name)
    except SyntaxError as e:
        return False, f"Pre-import integrity check failed (syntax error line {e.lineno}): {e.msg}", None

    tool_node: ast.AST | None = None
    defined_names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined_names.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                defined_names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                defined_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    defined_names.add(tgt.id)
                    if tgt.id == "TOOL":
                        tool_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined_names.add(node.target.id)
            if node.target.id == "TOOL" and node.value is not None:
                tool_node = node.value

    if tool_node is None:
        return False, "", None   # helper/capture-only module — do not import

    if not isinstance(tool_node, ast.Dict):
        return False, "Pre-import check failed: TOOL must be a literal dict.", None

    entries: dict[str, ast.AST] = {}
    for k_node, v_node in zip(tool_node.keys, tool_node.values):
        if isinstance(k_node, ast.Constant) and isinstance(k_node.value, str):
            entries[k_node.value] = v_node

    def _const_str(key: str) -> str | None:
        node = entries.get(key)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value.strip()
        return None

    name = _const_str("name")
    if not name or not _NAME_RE.match(name):
        return False, "Pre-import check failed: TOOL['name'] missing or invalid.", None

    version = _const_str("version")
    if not version or not _VERSION_RE.match(version):
        return False, (
            f"Pre-import check failed: TOOL['version'] missing or unsupported "
            f"(expected semver 1.x or 2.x, got {version!r})."
        ), None

    tier = (_const_str("security_tier") or "").lower()
    if tier not in _ALLOWED_SECURITY_TIERS:
        return False, (
            f"Pre-import check failed: TOOL['security_tier'] must be one of "
            f"{_ALLOWED_SECURITY_TIERS} (got {tier!r})."
        ), None

    if "handler" not in entries:
        return False, "Pre-import check failed: TOOL['handler'] missing.", None
    h_node = entries["handler"]
    if isinstance(h_node, ast.Name) and h_node.id not in defined_names:
        return False, f"Pre-import check failed: handler '{h_node.id}' not defined in module.", None

    return True, "", {
        "name": name,
        "version": version,
        "security_tier": tier,
        "sha256": sha256,
    }


def _validate(module, filename: str, sha256: str = "") -> ActionRecord:
    """Returns an ActionRecord; .valid=False + .error set on any problem. Never raises."""
    tool = getattr(module, "TOOL", None)
    if not isinstance(tool, dict):
        return ActionRecord(name=Path(filename).stem, file=filename,
                            error="No module-level TOOL dict (not a discoverable action).")

    name = tool.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return ActionRecord(name=str(name or Path(filename).stem), file=filename,
                            error="TOOL['name'] missing or not a valid identifier.")

    version = str(tool.get("version") or "").strip()
    if not _VERSION_RE.match(version):
        return ActionRecord(name=name, file=filename,
                            error=f"TOOL['version'] missing or unsupported ({version!r}).")

    security_tier = str(tool.get("security_tier") or "").strip().lower()
    if security_tier not in _ALLOWED_SECURITY_TIERS:
        return ActionRecord(name=name, file=filename,
                            error=f"TOOL['security_tier'] must be one of {_ALLOWED_SECURITY_TIERS}.")

    description = tool.get("description")
    if not isinstance(description, str) or not description.strip():
        return ActionRecord(name=name, file=filename,
                            error="TOOL['description'] missing or empty.")

    parameters = tool.get("parameters", _DEFAULT_PARAMS)
    if not isinstance(parameters, dict) or parameters.get("type") != "OBJECT":
        return ActionRecord(name=name, file=filename,
                            error="TOOL['parameters'] must be a dict with \"type\": \"OBJECT\".")

    handler = tool.get("handler")
    if not callable(handler):
        return ActionRecord(name=name, file=filename,
                            error="TOOL['handler'] missing or not callable.")

    return ActionRecord(name=name, description=description.strip(), parameters=parameters,
                        handler=handler, file=filename, valid=True, error="",
                        behavior=_opt_upper(tool.get("behavior"), _BEHAVIORS),
                        scheduling=_opt_upper(tool.get("scheduling"), _SCHEDULING),
                        version=version, security_tier=security_tier, sha256=sha256)


def discover_actions(actions_dir: Path, reserved_names: set[str] | None = None,
                     logger: Callable[[str], None] = print) -> ActionRegistry:
    """
    Scans actions_dir for *.py files (skips files starting with '_'). Every
    candidate is statically verified with ``ast.parse`` BEFORE import: helper
    modules without ``TOOL`` are never imported, and actions missing mandatory
    ``version`` or ``security_tier`` metadata are rejected before execution.
    Import/validation errors and name collisions are logged and skipped — they
    NEVER raise out of this function.
    """
    from concurrent.futures import ThreadPoolExecutor
    import time as _t_mod

    t0 = _t_mod.perf_counter()
    reserved = reserved_names or set()
    actions_dir.mkdir(parents=True, exist_ok=True)
    valid: dict[str, ActionRecord] = {}
    all_records: list[ActionRecord] = []

    files = sorted(actions_dir.glob("*.py"), key=lambda p: p.name)  # deterministic order
    candidates = [p for p in files if not p.name.startswith("_")]
    with ThreadPoolExecutor(max_workers=4) as pool:
        prechecks = list(pool.map(_verify_action_file, candidates))

    for path, (ok_pre, pre_err, meta) in zip(candidates, prechecks):
        if not ok_pre:
            if not pre_err:
                continue   # helper/capture-only module — skip without importing
            rec = ActionRecord(name=path.stem, file=path.name, error=pre_err)
            all_records.append(rec)
            logger(f"Action rejected: {path.name} — {rec.error}")
            continue

        try:
            module_name = f"actions.{path.stem}"
            # Reuse the already-imported module when present so handlers are the
            # same objects the rest of the app holds.
            module = sys.modules.get(module_name)
            if module is None:
                spec = importlib.util.spec_from_file_location(module_name, path)
                if spec is None or spec.loader is None:
                    raise ImportError("could not build import spec")
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                try:
                    spec.loader.exec_module(module)
                except Exception:
                    sys.modules.pop(module_name, None)
                    raise

            rec = _validate(module, path.name, sha256=meta["sha256"] if meta else "")

            if rec.valid and rec.name in reserved:
                rec = ActionRecord(name=rec.name, file=path.name,
                                   error=f"Name '{rec.name}' collides with a reserved core tool — rejected.")
            elif rec.valid and rec.name in valid:
                other = valid[rec.name].file
                rec = ActionRecord(name=rec.name, file=path.name,
                                   error=f"Name '{rec.name}' already used by action '{other}' — rejected.")

        except Exception as e:
            rec = ActionRecord(name=path.stem, file=path.name,
                               error=f"Failed to load: {e}")
            traceback.print_exc()

        all_records.append(rec)
        if rec.valid:
            valid[rec.name] = rec
            logger(f"Action loaded: {rec.name} v{rec.version} [{rec.security_tier}] ({path.name})")
        else:
            logger(f"Action rejected: {path.name} — {rec.error}")

    registry = ActionRegistry(valid, logger)
    registry._all_records = all_records
    try:
        from core.latency_tracker import get_latency_tracker
        get_latency_tracker().record("discovery_ms", (_t_mod.perf_counter() - t0) * 1000.0)
    except Exception:
        pass
    logger(f"Action discovery complete: {len(valid)} active.")
    return registry
