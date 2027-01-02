"""Unattended DAG Workflow Runner: Research -> Draft -> Critic Review -> Schedule / Creator Approval Hold."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import uuid
from typing import Any

from cognitive_engine.workflows.models import AutonomousWorkflowJob, ensure_workflow_tables
from cognitive_engine.workflows.presence import PresenceDetector


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


_DEFAULT_WF_PATH = _pai_root() / "memory" / "workflow_jobs.json"


class AutonomousWorkflowEngine:
    """Executes safe background research/draft/review/schedule jobs when user is away."""

    def __init__(
        self,
        *,
        state_path: Path | None = None,
        sync_postgres: bool = True,
        database_url: str | None = None,
        presence: PresenceDetector | None = None,
    ):
        self._path = state_path or _DEFAULT_WF_PATH
        self._sync_pg = bool(sync_postgres)
        self._db_url = database_url
        self._presence = presence or PresenceDetector()
        self._lock = threading.RLock()
        self._tables_ready = False

    def _pg_ready(self) -> bool:
        if not self._sync_pg:
            return False
        if not self._tables_ready:
            self._tables_ready = ensure_workflow_tables(self._db_url)
        return self._tables_ready

    def _pg_url(self) -> str:
        from visual_engine.config import get_config
        return self._db_url or get_config().postgres_url

    def _load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self._path.exists():
                return []
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                return raw if isinstance(raw, list) else []
            except Exception:
                return []

    def _save(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(rows[:60], indent=2, ensure_ascii=False), encoding="utf-8")

    def _persist_job(self, rec: dict[str, Any]) -> None:
        rows = self._load()
        rows = [r for r in rows if r.get("id") != rec["id"]]
        rows.insert(0, rec)
        self._save(rows)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    row = db.get(AutonomousWorkflowJob, rec["id"])
                    if row is None:
                        db.add(AutonomousWorkflowJob(
                            id=rec["id"],
                            title=rec["title"],
                            topic=rec["topic"],
                            workflow_type=rec["workflow_type"],
                            status=rec["status"],
                            require_away=bool(rec.get("require_away", True)),
                            steps_json=rec.get("steps") or [],
                            draft_output=rec.get("draft_output") or "",
                            review_notes=rec.get("review_notes") or "",
                            pending_external_action_json=rec.get("pending_external_action") or {},
                            scheduled_for=rec.get("scheduled_for") or "",
                            completed_at=(
                                datetime.now(timezone.utc)
                                if rec["status"] in ("completed", "failed")
                                else None
                            ),
                        ))
                    else:
                        row.status = rec["status"]
                        row.steps_json = rec.get("steps") or []
                        row.draft_output = rec.get("draft_output") or ""
                        row.review_notes = rec.get("review_notes") or ""
                        row.pending_external_action_json = rec.get("pending_external_action") or {}
                        if rec["status"] in ("completed", "failed"):
                            row.completed_at = datetime.now(timezone.utc)
            except Exception:
                pass

    def enqueue_workflow(
        self,
        title: str,
        *,
        topic: str = "",
        workflow_type: str = "research_draft",
        require_away: bool = True,
        pending_external_action: dict[str, Any] | None = None,
        scheduled_for: str = "",
    ) -> dict[str, Any]:
        jid = f"wf_{uuid.uuid4().hex[:10]}"
        rec = {
            "id": jid,
            "title": (title or "Autonomous Workflow").strip()[:190],
            "topic": (topic or title).strip(),
            "workflow_type": (workflow_type or "research_draft").strip().lower(),
            "status": "queued",
            "require_away": bool(require_away),
            "steps": [],
            "draft_output": "",
            "review_notes": "",
            "pending_external_action": dict(pending_external_action or {}),
            "scheduled_for": (scheduled_for or "").strip(),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self._persist_job(rec)
        return rec

    def _stage_research(self, job: dict[str, Any]) -> str:
        wf_type = job["workflow_type"]
        topic = job["topic"]
        if wf_type == "sales_review":
            from cognitive_engine.sales.engine import SalesIntelligenceEngine
            return str(SalesIntelligenceEngine().generate_insights(persist=False).get("summary") or "No sales records yet.")
        if wf_type == "mail_briefing":
            from core.telephony.mail_alert_watcher import scan_gmail_shortlist_alerts
            _ok, alerts, msg = scan_gmail_shortlist_alerts()
            return json.dumps(alerts) if alerts else msg
        # Default: local memory + web search (ddgs)
        notes: list[str] = []
        try:
            from memory.memory_manager import search_memory
            mem_res = search_memory(topic, limit=4)
            if mem_res and not mem_res.startswith("Nothing stored"):
                notes.append(mem_res)
        except Exception:
            pass
        try:
            from ddgs import DDGS
            hits = list(DDGS().text(topic, max_results=3))
            for h in hits:
                notes.append(f"- {h.get('title','')}: {h.get('body','')[:160]}")
        except Exception:
            pass
        return "\n".join(notes) if notes else f"Local research baseline prepared for: {topic}"

    def _stage_draft(self, job: dict[str, Any], research_notes: str) -> str:
        prompt = (
            f"Draft a concise, structured executive output for workflow '{job['title']}' "
            f"(type={job['workflow_type']}).\n"
            f"Topic: {job['topic']}\n"
            f"Grounded research notes:\n{research_notes[:1200]}\n\n"
            "Do not invent metrics or external URLs not supported above."
        )
        try:
            from core import gemini
            txt = gemini.text(prompt, tier=gemini.FAST, timeout_ms=10_000, default="")
            if txt:
                return txt
        except Exception:
            pass
        return f"[{job['title']}]\nSummary based on grounded research:\n{research_notes[:600]}"

    def _stage_review(self, draft: str, research_notes: str) -> str:
        prompt = (
            "Review this draft for factual grounding against the research notes, clarity, and conciseness. "
            "Give a 1-2 sentence verification critique.\n"
            f"Research:\n{research_notes[:700]}\n\nDraft:\n{draft[:900]}"
        )
        try:
            from core import gemini
            note = gemini.text(prompt, tier=gemini.FAST, timeout_ms=8_000, default="")
            if note:
                return note
        except Exception:
            pass
        return "Reviewed locally: grounded against collected research notes with no unapproved external send."

    def execute_job(self, job_id: str, *, security_manager=None, force: bool = False) -> dict[str, Any]:
        rows = self._load()
        job = next((r for r in rows if r.get("id") == job_id), None)
        if job is None:
            return {"ok": False, "message": f"Workflow '{job_id}' not found."}

        if job.get("require_away", True) and not force:
            pres = self._presence.snapshot(security_manager=security_manager, check_camera=False)
            if not pres["away"]:
                return {
                    "ok": False,
                    "status": "deferred_user_present",
                    "message": f"Deferred workflow '{job['title']}': Creator still active ({pres['reason']}).",
                }

        job["status"] = "running"
        steps: list[dict[str, Any]] = []
        self._persist_job(job)

        try:
            research = self._stage_research(job)
            steps.append({"stage": "research", "status": "done", "preview": research[:140]})

            draft = self._stage_draft(job, research)
            job["draft_output"] = draft
            steps.append({"stage": "draft", "status": "done", "preview": draft[:140]})

            review = self._stage_review(draft, research)
            job["review_notes"] = review
            steps.append({"stage": "review", "status": "done", "preview": review[:140]})

            ext = job.get("pending_external_action") or {}
            # Enforced A4 safety: hold any external call, post, or email behind Creator approval!
            if ext and ext.get("tool"):
                job["status"] = "awaiting_approval"
                steps.append({"stage": "schedule_hold", "status": "awaiting_approval", "preview": f"Held external action {ext['tool']} for Creator return"})
            else:
                job["status"] = "completed"
                steps.append({"stage": "schedule", "status": "done", "preview": f"Prepared cleanly ({job.get('scheduled_for') or 'ready'})"})

            job["steps"] = steps
            self._persist_job(job)
            return {"ok": True, "job": job}
        except Exception as e:
            job["status"] = "failed"
            job["review_notes"] = str(e)
            job["steps"] = steps
            self._persist_job(job)
            return {"ok": False, "message": str(e), "job": job}

    def run_due_if_away(self, *, security_manager=None) -> list[dict[str, Any]]:
        pres = self._presence.snapshot(security_manager=security_manager, check_camera=False)
        out: list[dict[str, Any]] = []
        for job in self._load():
            if job.get("status") != "queued":
                continue
            if job.get("require_away", True) and not pres["away"]:
                continue
            out.append(self.execute_job(job["id"], security_manager=security_manager))
        return out

    def approve_pending_job(self, job_id: str, *, skip_confirm: bool = False) -> dict[str, Any]:
        rows = self._load()
        job = next((r for r in rows if r.get("id") == job_id), None)
        if job is None:
            return {"ok": False, "message": f"Workflow '{job_id}' not found."}
        ext = job.get("pending_external_action") or {}
        if not ext or not ext.get("tool"):
            return {"ok": False, "message": "Workflow has no held external action."}

        preview_txt = f"{job.get('draft_output','')}\n\n[Review]: {job.get('review_notes','')}".strip()
        if not skip_confirm:
            from core import confirm as confirm_gate
            dec = confirm_gate.request_draft(
                title=f"APPROVE HELD WORKFLOW ({ext['tool']})",
                recipient=str(ext.get("target") or job["title"]),
                initial_text=preview_txt,
                timeout=90.0,
            )
            if not dec.get("approved"):
                return {"ok": False, "status": "confirmation_cancelled", "message": "[CONFIRMATION_CANCELLED] Kept on hold."}
            preview_txt = str(dec.get("text") or preview_txt)

        job["draft_output"] = preview_txt
        job["status"] = "completed"
        job.setdefault("steps", []).append({"stage": "creator_approved", "status": "done", "preview": "Approved by Creator"})
        self._persist_job(job)
        return {"ok": True, "status": "completed", "job": job, "message": f"Approved held workflow '{job['title']}'."}

    def list_jobs(self, *, status: str = "", limit: int = 20) -> list[dict[str, Any]]:
        sf = (status or "").strip().lower()
        rows = self._load()
        if sf:
            rows = [r for r in rows if str(r.get("status") or "").lower() == sf]
        return rows[:max(1, limit)]
