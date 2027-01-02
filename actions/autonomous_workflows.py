"""Autonomous Workflows action tool: queue, inspect presence, run research/draft/review/schedule while away, approve holds."""
from __future__ import annotations

from cognitive_engine.workflows.engine import AutonomousWorkflowEngine


def autonomous_workflows(
    parameters: dict,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "list").strip().lower()

    if security_manager is not None:
        ok_sec, sec_msg = security_manager.is_tool_allowed("autonomous_workflows")
        if not ok_sec:
            return sec_msg

    eng = AutonomousWorkflowEngine()

    if action == "presence":
        snap = eng._presence.snapshot(
            security_manager=security_manager,
            check_camera=bool(params.get("check_camera", False)),
        )
        return f"Presence: {'AWAY' if snap['away'] else 'ACTIVE'} (idle={snap['idle_seconds']}s, reason={snap['reason']})"

    if action == "enqueue":
        title = str(params.get("title") or "Autonomous Task").strip()
        topic = str(params.get("topic") or title).strip()
        wf_type = str(params.get("workflow_type") or "research_draft").strip().lower()
        ext_tool = str(params.get("external_tool") or "").strip()
        ext = {"tool": ext_tool, "target": str(params.get("target") or "")} if ext_tool else None
        job = eng.enqueue_workflow(
            title,
            topic=topic,
            workflow_type=wf_type,
            require_away=bool(params.get("require_away", True)),
            pending_external_action=ext,
            scheduled_for=str(params.get("scheduled_for") or ""),
        )
        if player and hasattr(player, "write_log"):
            player.write_log(f"[Autopilot] Queued {job['id']}: {job['title']}")
        return f"Queued workflow {job['id']} ({job['title']}) [require_away={job['require_away']}]."

    if action == "run_now":
        jid = str(params.get("job_id") or "").strip()
        if not jid:
            return "Provide 'job_id' to run."
        res = eng.execute_job(jid, security_manager=security_manager, force=bool(params.get("force", True)))
        if res.get("ok"):
            j = res["job"]
            return f"Workflow {jid} -> {j['status']}: {j['draft_output'][:180]}"
        return str(res.get("message") or res)

    if action == "run_unattended":
        res = eng.run_due_if_away(security_manager=security_manager)
        return f"Unattended pass finished: executed {len(res)} due workflow(s)."

    if action == "approve":
        jid = str(params.get("job_id") or "").strip()
        if not jid:
            return "Provide 'job_id' to approve."
        res = eng.approve_pending_job(jid, skip_confirm=bool(params.get("skip_confirm", False)))
        return str(res.get("message") or res)

    if action == "list":
        jobs = eng.list_jobs(status=str(params.get("status") or ""), limit=10)
        if not jobs:
            return "No autonomous workflows queued."
        return "\n".join(
            f"- {j['id']} [{j['status']}] ({j['workflow_type']}) {j['title'][:50]}"
            for j in jobs
        )

    return f"Unknown autonomous_workflows action: {action!r}"


TOOL = {
    "name": "autonomous_workflows",
    "version": "2.0.0",
    "security_tier": "creator",
    "description": (
        "Schedule and execute presence-aware unattended workflows (research, draft, review, schedule) "
        "while Creator is away, holding outbound actions behind Creator confirmation on return."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["enqueue", "run_now", "run_unattended", "approve", "presence", "list"],
                "description": "Autonomous workflow operation.",
            },
            "job_id": {"type": "STRING"},
            "title": {"type": "STRING"},
            "topic": {"type": "STRING"},
            "workflow_type": {"type": "STRING", "enum": ["research_draft", "social_digest", "sales_review", "mail_briefing"]},
            "require_away": {"type": "BOOLEAN"},
            "external_tool": {"type": "STRING", "description": "Optional held outbound tool e.g. phone_call or social_manager"},
            "target": {"type": "STRING"},
            "scheduled_for": {"type": "STRING"},
            "force": {"type": "BOOLEAN"},
        },
        "required": ["action"],
    },
    "handler": autonomous_workflows,
}
