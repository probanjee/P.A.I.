"""Creator-only PAI ∂ 2.0 Developer Mode ("Dev Mode") action tool."""
from __future__ import annotations

from core import confirm as confirm_gate
from core import dev_mode as dm


def dev_mode(parameters: dict, player=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "status").strip().lower()
    workspace = params.get("workspace")
    ws = dm.resolve_workspace_root(workspace)

    if action == "enable":
        idx = dm.index_workspace(ws)
        summary = dm.format_index_summary(idx)
        if player is not None:
            try:
                if hasattr(player, "set_dev_mode"):
                    player.set_dev_mode(True, str(ws))
                if hasattr(player, "show_content"):
                    player.show_content("DEV MODE — WORKSPACE INDEX", summary)
                if hasattr(player, "write_log"):
                    player.write_log(f"SYS: [ Dev mode activated ] — Sys Knot ∇ guarding {ws.name}.")
            except Exception:
                pass
        return f"Developer Mode activated (Cybernetic Crimson HUD + Sys Knot ∇).\n{summary}"

    if action == "disable":
        if player is not None:
            try:
                if hasattr(player, "set_dev_mode"):
                    player.set_dev_mode(False, "")
                if hasattr(player, "write_log"):
                    player.write_log("SYS: Developer Mode deactivated — restored standard HUD.")
            except Exception:
                pass
        return "Developer Mode deactivated. Standard HUD and Sys Knot 4.0.3-V restored."

    if action == "index":
        idx = dm.index_workspace(ws)
        summary = dm.format_index_summary(idx)
        if player is not None and hasattr(player, "show_content"):
            try:
                player.show_content("DEV MODE — AST INDEX", summary)
            except Exception:
                pass
        return summary

    if action == "lint":
        files = params.get("files")
        res = dm.lint_python_files(ws, files=files if isinstance(files, list) else None)
        if res["ok"]:
            msg = f"Lint OK: {res['checked']} Python file(s) checked inside {ws.name} — 0 syntax errors."
        else:
            errs = "\n".join(f"  - {e['file']}:{e['line']} — {e['msg']}" for e in res["errors"][:12])
            msg = f"Lint found {len(res['errors'])} error(s) in {res['checked']} file(s):\n{errs}"
        if player is not None and hasattr(player, "show_content"):
            try:
                player.show_content("DEV MODE — LINT", msg)
            except Exception:
                pass
        return msg

    if action == "run":
        command = str(params.get("command") or "").strip()
        if not command:
            return "Specify a 'command' to run inside the active workspace."
        if dm.is_destructive_command(command):
            _ws = ws
            _cmd = command
            _timeout = int(params.get("timeout") or 60)

            def _run_confirmed() -> str:
                r = dm.run_workspace_command(_cmd, root=_ws, timeout=_timeout)
                return f"Exit code: {r['exit_code']} (cwd={_ws})\n{r['stdout'][-1200:]}\n{r['stderr'][-800:]}".strip()

            return confirm_gate.request(
                key=f"dev_run:{ws.name}:{command[:32]}",
                title="Sys Knot ∇ — Confirm Destructive Command",
                detail=f"Workspace: {ws}\nCommand: {command}",
                run=_run_confirmed,
            )
        res = dm.run_workspace_command(command, root=ws, timeout=int(params.get("timeout") or 60))
        parts = [f"Exit code: {res['exit_code']} (cwd={ws})"]
        if res["stdout"].strip():
            parts.append("STDOUT:\n" + res["stdout"].strip())
        if res["stderr"].strip():
            parts.append("STDERR:\n" + res["stderr"].strip())
        if res["trace"]:
            tr = ", ".join(f"{h['file']}:{h['line']}" for h in res["trace"][:6])
            parts.append(f"Traceback locations: {tr}")
        report = "\n".join(parts)
        if player is not None and hasattr(player, "show_content"):
            try:
                player.show_content("DEV MODE — TERMINAL", report)
            except Exception:
                pass
        return report

    if action == "offline_analyze":
        prompt = str(params.get("prompt") or "").strip()
        if not prompt:
            return "Provide a 'prompt' for the offline local code LLM fallback."
        idx = dm.index_workspace(ws)
        return dm.query_offline_code_llm(prompt, workspace_summary=dm.format_index_summary(idx))

    # Default: status
    idx = dm.index_workspace(ws)
    active = bool(getattr(player, "dev_mode_active", False)) if player is not None else False
    knot = dm.SECURITY_VERSION_DEV if active else dm.SECURITY_VERSION_STD
    return f"Dev Mode: {'ACTIVE' if active else 'INACTIVE'} | Sys Knot {knot}\n{dm.format_index_summary(idx)}"


TOOL = {
    "name": "dev_mode",
    "version": "2.0.0",
    "security_tier": "creator",
    "description": (
        "PAI ∂ 2.0 Developer Mode (Creator-only). Enable/disable Cybernetic Crimson Dev Mode HUD "
        "('[ Dev mode activated ]', Sys Knot ∇ project-root sandbox), AST-index a local codebase, "
        "lint Python files, run workspace-scoped terminal commands with traceback tracing, or query "
        "the offline local code LLM fallback (localhost Ollama)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["enable", "disable", "status", "index", "lint", "run", "offline_analyze"],
                "description": "Developer mode operation to perform.",
            },
            "workspace": {
                "type": "STRING",
                "description": "Optional workspace root directory path (defaults to PAI repo root).",
            },
            "command": {
                "type": "STRING",
                "description": "Shell command to run inside workspace (for action='run').",
            },
            "files": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Optional list of Python files to lint (for action='lint').",
            },
            "prompt": {
                "type": "STRING",
                "description": "Coding query for offline local LLM fallback (for action='offline_analyze').",
            },
        },
        "required": ["action"],
    },
    "handler": dev_mode,
}
