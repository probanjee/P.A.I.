"""Persistent Redis job queue, per-node GPU leases, cancellation & failure recovery."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

import redis
from sqlalchemy import select

from visual_engine.config import ZERO_COST_MODE, assert_zero_cost, get_config
from visual_engine.db.models import (
    VisualJob,
    VisualJobAttempt,
    VisualNode,
    VisualPrompt,
    VisualUsage,
)
from visual_engine.db.session import session_scope

TASK_CAPABILITY_MAP: dict[str, str] = {
    "text_to_image": "image_gen",
    "image_to_image": "image_gen",
    "inpaint": "image_gen",
    "outpaint": "image_gen",
    "bg_remove": "image_gen",
    "upscale": "image_gen",
    "understand": "vlm",
    "prompt_enhance": "vlm",
    "segment": "segment",
    "reconstruct_3d": "mesh_3d",
    "mesh_process": "mesh_proc",
    "rig_inspect": "mesh_proc",
    "export": "mesh_proc",
}

EVENTS_CHANNEL = "visual:events"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _node_queue_key(node_id: str) -> str:
    return f"visual:queue:node:{node_id}"


def _cap_queue_key(capability: str) -> str:
    return f"visual:queue:cap:{capability}"


def _cancel_key(job_id: str) -> str:
    return f"visual:cancel:{job_id}"


def _gpu_lease_key(node_id: str) -> str:
    return f"visual:lock:gpu:{node_id}"


def _job_hash_key(job_id: str) -> str:
    return f"visual:job:{job_id}"


class RedisVisualBroker:
    """Orchestrates persistent jobs across PostgreSQL and Redis."""

    def __init__(
        self,
        *,
        redis_url: str | None = None,
        database_url: str | None = None,
        heartbeat_timeout_s: float | None = None,
        max_disconnect_retries: int = 2,
    ):
        cfg = get_config()
        self.redis_url = redis_url or cfg.redis_url
        self.database_url = database_url or cfg.postgres_url
        self.heartbeat_timeout_s = (
            float(heartbeat_timeout_s)
            if heartbeat_timeout_s is not None
            else cfg.heartbeat_timeout_s
        )
        self.max_disconnect_retries = max_disconnect_retries
        self.redis = redis.Redis.from_url(self.redis_url, decode_responses=True)
        self._local_listeners: set[Callable[[dict], None]] = set()
        self._listener_lock = threading.Lock()

    def healthcheck(self) -> bool:
        try:
            return bool(self.redis.ping())
        except Exception:
            return False

    def add_event_listener(self, cb: Callable[[dict], None]) -> None:
        with self._listener_lock:
            self._local_listeners.add(cb)

    def remove_event_listener(self, cb: Callable[[dict], None]) -> None:
        with self._listener_lock:
            self._local_listeners.discard(cb)

    def publish_event(self, event_type: str, payload: dict) -> dict:
        event = {
            "event": event_type,
            "timestamp": _utcnow().isoformat(),
            **payload,
        }
        raw = json.dumps(event, default=str)
        try:
            self.redis.publish(EVENTS_CHANNEL, raw)
        except Exception:
            pass
        with self._listener_lock:
            listeners = list(self._local_listeners)
        for cb in listeners:
            try:
                cb(event)
            except Exception:
                pass
        return event

    def enqueue_job(
        self,
        *,
        task_type: str,
        input_payload: dict,
        user_label: str = "local",
        security_mode: str = "normal",
        target_node_id: str | None = None,
        resource_profile: str = "high",
        raw_prompt: str | None = None,
        enhanced_prompt: str | None = None,
        negative_prompt: str | None = None,
        style_intent: str = "natural",
        provider_id: str | None = None,
        endpoint_url: str | None = None,
    ) -> dict:
        """Persist a new job in PostgreSQL and push onto the validated Redis queue."""
        if provider_id or endpoint_url:
            assert_zero_cost(
                provider_id or "custom_job_provider",
                endpoint_url,
                zero_cost_mode=ZERO_COST_MODE,
            )

        capability = TASK_CAPABILITY_MAP.get(task_type, "general")
        job_id = str(uuid.uuid4())
        now = _utcnow()

        with session_scope(self.database_url) as db:
            job = VisualJob(
                id=job_id,
                user_label=user_label,
                security_mode=security_mode,
                task_type=task_type,
                status="queued",
                progress_pct=0.0,
                stage="queued",
                target_node_id=target_node_id,
                assigned_node_id=None,
                resource_profile=resource_profile,
                zero_cost_verified=bool(ZERO_COST_MODE),
                input_payload_json=dict(input_payload or {}),
                created_at=now,
                updated_at=now,
            )
            db.add(job)
            if raw_prompt is not None:
                db.add(
                    VisualPrompt(
                        job_id=job_id,
                        raw_prompt=raw_prompt,
                        enhanced_prompt=enhanced_prompt,
                        negative_prompt=negative_prompt,
                        optimizer_model=None,
                        style_intent=style_intent,
                        created_at=now,
                    )
                )

        queue_item = json.dumps(
            {
                "job_id": job_id,
                "task_type": task_type,
                "capability": capability,
                "target_node_id": target_node_id,
                "resource_profile": resource_profile,
                "input_payload": input_payload,
            }
        )
        pipe = self.redis.pipeline()
        pipe.hset(
            _job_hash_key(job_id),
            mapping={
                "job_id": job_id,
                "task_type": task_type,
                "capability": capability,
                "status": "queued",
                "progress_pct": "0.0",
                "stage": "queued",
                "target_node_id": target_node_id or "",
                "payload_json": queue_item,
                "retries": "0",
            },
        )
        qkey = _node_queue_key(target_node_id) if target_node_id else _cap_queue_key(capability)
        pipe.rpush(qkey, job_id)
        pipe.execute()

        self.publish_event(
            "visual.job.queued",
            {
                "job_id": job_id,
                "task_type": task_type,
                "capability": capability,
                "target_node_id": target_node_id,
                "status": "queued",
                "progress_pct": 0.0,
            },
        )
        return self.get_job(job_id)

    def purge_jobs_from_queues(self, job_ids: list[str] | tuple[str, ...]) -> None:
        """Remove specific job IDs from all Redis node and capability queues."""
        ids = [str(j) for j in (job_ids or ()) if j]
        if not ids:
            return
        for qkey in self.redis.keys("visual:queue:*"):
            try:
                if self.redis.type(qkey) == "list":
                    for jid in ids:
                        self.redis.lrem(qkey, 0, jid)
            except Exception:
                pass

    def claim_next_job(self, node_id: str, capabilities: list[str]) -> dict | None:
        """Atomically assign the next queued job matching this node's capabilities."""
        # Never assign a second GPU-heavy job to a node that already holds a lease.
        if self.redis.get(_gpu_lease_key(node_id)):
            return None

        candidate_queues = [_node_queue_key(node_id)] + [
            _cap_queue_key(cap) for cap in capabilities
        ]

        lease_ttl = max(30, int(self.heartbeat_timeout_s * 2))
        job_id: str | None = None
        payload: dict = {}

        for qkey in candidate_queues:
            while True:
                popped = self.redis.lpop(qkey)
                if not popped:
                    break
                if self.is_cancel_requested(popped):
                    self._mark_cancelled_in_db(popped, reason="Cancelled before assignment.")
                    continue

                # Acquire per-node exclusive GPU lease with TTL tied to heartbeat timeout.
                acquired = self.redis.set(_gpu_lease_key(node_id), popped, nx=True, ex=lease_ttl)
                if not acquired:
                    # Push back onto the original queue cleanly if another thread raced for this node's lease.
                    self.redis.lpush(qkey, popped)
                    return None

                now = _utcnow()
                payload_raw = self.redis.hget(_job_hash_key(popped), "payload_json")
                payload = json.loads(payload_raw) if payload_raw else {}

                claimed_ok = False
                with session_scope(self.database_url) as db:
                    job = db.get(VisualJob, popped)
                    if job is None or job.cancel_requested or job.status in (
                        "cancelled",
                        "completed",
                        "failed",
                        "running",
                    ):
                        if (
                            job is not None
                            and job.cancel_requested
                            and job.status not in ("cancelled", "completed", "failed")
                        ):
                            job.status = "cancelled"
                            job.stage = "cancelled"
                            job.completed_at = now
                            job.updated_at = now
                    else:
                        attempt_num = len(job.attempts) + 1
                        job.status = "running"
                        job.stage = "assigned"
                        job.assigned_node_id = node_id
                        if job.started_at is None:
                            job.started_at = now
                        job.updated_at = now

                        attempt = VisualJobAttempt(
                            job_id=popped,
                            attempt_num=attempt_num,
                            node_id=node_id,
                            model_id="",
                            profile_used=job.resource_profile,
                            status="running",
                            started_at=now,
                        )
                        db.add(attempt)

                        node = db.get(VisualNode, node_id)
                        if node is not None:
                            node.active_job_id = popped
                            node.last_heartbeat_at = now
                        claimed_ok = True

                if not claimed_ok:
                    # Discard stale/orphan/terminal queue entries and continue claiming the next valid job.
                    self.redis.delete(_gpu_lease_key(node_id))
                    continue

                job_id = popped
                break
            if job_id:
                break

        if not job_id:
            return None

        self.redis.hset(
            _job_hash_key(job_id),
            mapping={
                "status": "running",
                "stage": "assigned",
                "assigned_node_id": node_id,
            },
        )
        self.publish_event(
            "visual.job.assigned",
            {
                "job_id": job_id,
                "node_id": node_id,
                "status": "running",
                "stage": "assigned",
                "progress_pct": 0.0,
            },
        )
        return {
            "job_id": job_id,
            "task_type": payload.get("task_type"),
            "capability": payload.get("capability"),
            "resource_profile": payload.get("resource_profile", "high"),
            "input_payload": payload.get("input_payload", {}),
        }

    def refresh_node_lease(self, node_id: str, active_job_id: str | None = None) -> list[str]:
        """Extend node GPU lease on heartbeat and return any job IDs flagged for cancellation."""
        lease_ttl = max(30, int(self.heartbeat_timeout_s * 2))
        if active_job_id:
            cur = self.redis.get(_gpu_lease_key(node_id))
            if cur == active_job_id:
                self.redis.expire(_gpu_lease_key(node_id), lease_ttl)

        cancel_ids: list[str] = []
        if active_job_id and self.is_cancel_requested(active_job_id):
            cancel_ids.append(active_job_id)
        return cancel_ids

    def update_progress(
        self,
        job_id: str,
        node_id: str,
        progress_pct: float,
        stage: str,
        message: str = "",
    ) -> dict:
        pct = max(0.0, min(100.0, float(progress_pct)))
        now = _utcnow()
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            if job.status in ("completed", "failed", "cancelled"):
                return self.get_job(job_id)
            job.progress_pct = pct
            job.stage = stage[:64]
            job.updated_at = now

        self.redis.hset(
            _job_hash_key(job_id),
            mapping={"progress_pct": str(pct), "stage": stage[:64]},
        )
        self.publish_event(
            "visual.job.progress",
            {
                "job_id": job_id,
                "node_id": node_id,
                "progress_pct": pct,
                "stage": stage,
                "message": message,
            },
        )
        return self.get_job(job_id)

    def complete_job(
        self,
        job_id: str,
        node_id: str,
        result_summary: dict,
        *,
        model_id: str = "",
        provider_type: str = "local",
        profile_used: str = "high",
        vram_peak_mb: int = 0,
        ram_peak_mb: int = 0,
        duration_ms: int = 0,
        cpu_offload_used: bool = False,
    ) -> dict:
        now = _utcnow()
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            job.status = "completed"
            job.progress_pct = 100.0
            job.stage = "completed"
            job.result_summary_json = dict(result_summary or {})
            job.completed_at = now
            job.updated_at = now

            if job.attempts:
                att = job.attempts[-1]
                att.status = "completed"
                att.model_id = model_id
                att.profile_used = profile_used
                att.vram_peak_mb = int(vram_peak_mb)
                att.ram_peak_mb = int(ram_peak_mb)
                att.duration_ms = int(duration_ms)
                att.cpu_offload_used = bool(cpu_offload_used)
                att.finished_at = now

            db.add(
                VisualUsage(
                    job_id=job_id,
                    node_id=node_id,
                    model_id=model_id or "local_model",
                    provider_type=provider_type,
                    is_zero_cost=True,
                    cost_usd=0.0,
                    duration_ms=int(duration_ms),
                    vram_peak_mb=int(vram_peak_mb),
                    ram_peak_mb=int(ram_peak_mb),
                    recorded_at=now,
                )
            )

            node = db.get(VisualNode, node_id)
            if node is not None and node.active_job_id == job_id:
                node.active_job_id = None

        self.redis.delete(_gpu_lease_key(node_id))
        self.redis.hset(
            _job_hash_key(job_id),
            mapping={"status": "completed", "progress_pct": "100.0", "stage": "completed"},
        )
        self.publish_event(
            "visual.job.completed",
            {
                "job_id": job_id,
                "node_id": node_id,
                "status": "completed",
                "progress_pct": 100.0,
                "result_summary": result_summary,
                "vram_peak_mb": vram_peak_mb,
                "duration_ms": duration_ms,
            },
        )
        return self.get_job(job_id)

    def fail_job(
        self,
        job_id: str,
        node_id: str,
        error_code: str,
        error_message: str,
        *,
        model_id: str = "",
        profile_used: str = "high",
        vram_peak_mb: int = 0,
        ram_peak_mb: int = 0,
        duration_ms: int = 0,
        oom_detected: bool = False,
        cpu_offload_used: bool = False,
    ) -> dict:
        now = _utcnow()
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            job.status = "failed"
            job.stage = "failed"
            job.error_code = error_code[:64]
            job.error_message = error_message
            job.completed_at = now
            job.updated_at = now

            if job.attempts:
                att = job.attempts[-1]
                att.status = "failed"
                att.model_id = model_id
                att.profile_used = profile_used
                att.vram_peak_mb = int(vram_peak_mb)
                att.ram_peak_mb = int(ram_peak_mb)
                att.duration_ms = int(duration_ms)
                att.oom_detected = bool(oom_detected)
                att.cpu_offload_used = bool(cpu_offload_used)
                att.error_detail = error_message
                att.finished_at = now

            node = db.get(VisualNode, node_id)
            if node is not None and node.active_job_id == job_id:
                node.active_job_id = None

        self.redis.delete(_gpu_lease_key(node_id))
        self.redis.hset(
            _job_hash_key(job_id),
            mapping={"status": "failed", "stage": "failed", "error_code": error_code[:64]},
        )
        self.publish_event(
            "visual.job.failed",
            {
                "job_id": job_id,
                "node_id": node_id,
                "status": "failed",
                "error_code": error_code,
                "error_message": error_message,
                "oom_detected": oom_detected,
            },
        )
        return self.get_job(job_id)

    def is_cancel_requested(self, job_id: str) -> bool:
        return bool(self.redis.get(_cancel_key(job_id)))

    def _mark_cancelled_in_db(self, job_id: str, reason: str = "Cancelled by user.") -> dict:
        now = _utcnow()
        assigned_node = None
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            assigned_node = job.assigned_node_id
            job.cancel_requested = True
            job.status = "cancelled"
            job.stage = "cancelled"
            job.error_code = "CANCELLED"
            job.error_message = reason
            job.completed_at = now
            job.updated_at = now
            if job.attempts and job.attempts[-1].status == "running":
                job.attempts[-1].status = "cancelled"
                job.attempts[-1].error_detail = reason
                job.attempts[-1].finished_at = now
            if assigned_node:
                node = db.get(VisualNode, assigned_node)
                if node is not None and node.active_job_id == job_id:
                    node.active_job_id = None
        if assigned_node:
            self.redis.delete(_gpu_lease_key(assigned_node))
        self.redis.hset(_job_hash_key(job_id), mapping={"status": "cancelled", "stage": "cancelled"})
        self.publish_event(
            "visual.job.cancelled",
            {"job_id": job_id, "status": "cancelled", "reason": reason},
        )
        return self.get_job(job_id)

    def request_cancel(self, job_id: str, reason: str = "Cancelled by user.") -> dict:
        """Mark job cancelled immediately if queued, or flag running worker to abort."""
        self.redis.set(_cancel_key(job_id), "1", ex=3600)
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            if job.status in ("completed", "failed", "cancelled"):
                return self.get_job(job_id)
            was_queued = job.status == "queued"
            job.cancel_requested = True
            job.updated_at = _utcnow()

        if was_queued:
            return self._mark_cancelled_in_db(job_id, reason=reason)

        self.publish_event(
            "visual.job.cancelling",
            {"job_id": job_id, "status": "cancelling", "reason": reason},
        )
        return self.get_job(job_id)

    def mark_cancelled_ack(self, job_id: str, node_id: str) -> dict:
        return self._mark_cancelled_in_db(job_id, reason=f"Cancelled cleanly on node '{node_id}'.")

    def reclaim_stale_nodes(self, *, now: datetime | None = None) -> dict:
        """Detect disconnected worker nodes and recover or fail their active jobs."""
        cur_now = now or _utcnow()
        cutoff = cur_now - timedelta(seconds=self.heartbeat_timeout_s)
        offline_nodes: list[str] = []
        recovered_jobs: list[str] = []
        failed_jobs: list[str] = []

        with session_scope(self.database_url) as db:
            nodes = db.scalars(
                select(VisualNode).where(VisualNode.status == "online")
            ).all()

            for node in nodes:
                hb = node.last_heartbeat_at
                if hb.tzinfo is None:
                    hb = hb.replace(tzinfo=timezone.utc)
                if hb >= cutoff:
                    continue

                node.status = "offline"
                active_job_id = node.active_job_id
                node.active_job_id = None
                offline_nodes.append(node.node_id)
                self.redis.delete(_gpu_lease_key(node.node_id))

                if active_job_id:
                    job = db.get(VisualJob, active_job_id)
                    if job is not None and job.status in ("running", "assigned", "retrying"):
                        if job.attempts and job.attempts[-1].status == "running":
                            job.attempts[-1].status = "disconnected"
                            job.attempts[-1].error_detail = (
                                f"Node '{node.node_id}' missed heartbeat deadline ({self.heartbeat_timeout_s}s)."
                            )
                            job.attempts[-1].finished_at = cur_now

                        retries = int(self.redis.hget(_job_hash_key(active_job_id), "retries") or 0)
                        can_requeue = (
                            not job.cancel_requested
                            and retries < self.max_disconnect_retries
                            and job.target_node_id != node.node_id
                        )
                        if can_requeue:
                            job.status = "queued"
                            job.stage = "requeued_after_disconnect"
                            job.assigned_node_id = None
                            job.updated_at = cur_now
                            cap = TASK_CAPABILITY_MAP.get(job.task_type, "general")
                            self.redis.hset(
                                _job_hash_key(active_job_id),
                                mapping={
                                    "status": "queued",
                                    "stage": "requeued_after_disconnect",
                                    "retries": str(retries + 1),
                                },
                            )
                            self.redis.rpush(_cap_queue_key(cap), active_job_id)
                            recovered_jobs.append(active_job_id)
                        else:
                            job.status = "failed"
                            job.stage = "failed_node_disconnected"
                            job.error_code = "NODE_DISCONNECTED"
                            job.error_message = (
                                f"Assigned worker '{node.node_id}' disconnected and did not reconnect within "
                                f"{self.heartbeat_timeout_s:.0f}s."
                            )
                            job.completed_at = cur_now
                            job.updated_at = cur_now
                            self.redis.hset(
                                _job_hash_key(active_job_id),
                                mapping={
                                    "status": "failed",
                                    "stage": "failed_node_disconnected",
                                    "error_code": "NODE_DISCONNECTED",
                                },
                            )
                            failed_jobs.append(active_job_id)

        for nid in offline_nodes:
            self.publish_event("visual.node.offline", {"node_id": nid, "status": "offline"})
        for jid in recovered_jobs:
            self.publish_event("visual.job.recovered", {"job_id": jid, "status": "queued"})
        for jid in failed_jobs:
            self.publish_event(
                "visual.job.failed",
                {"job_id": jid, "status": "failed", "error_code": "NODE_DISCONNECTED"},
            )

        return {
            "offline_nodes": offline_nodes,
            "recovered_jobs": recovered_jobs,
            "failed_jobs": failed_jobs,
        }

    def get_job(self, job_id: str) -> dict:
        with session_scope(self.database_url) as db:
            job = db.get(VisualJob, job_id)
            if job is None:
                raise KeyError(f"Unknown job '{job_id}'")
            return {
                "id": job.id,
                "task_type": job.task_type,
                "status": job.status,
                "progress_pct": job.progress_pct,
                "stage": job.stage,
                "target_node_id": job.target_node_id,
                "assigned_node_id": job.assigned_node_id,
                "resource_profile": job.resource_profile,
                "zero_cost_verified": job.zero_cost_verified,
                "input_payload": job.input_payload_json,
                "result_summary": job.result_summary_json,
                "error_code": job.error_code,
                "error_message": job.error_message,
                "cancel_requested": job.cancel_requested,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
                "attempts": [
                    {
                        "attempt_num": a.attempt_num,
                        "node_id": a.node_id,
                        "model_id": a.model_id,
                        "profile_used": a.profile_used,
                        "status": a.status,
                        "vram_peak_mb": a.vram_peak_mb,
                        "ram_peak_mb": a.ram_peak_mb,
                        "duration_ms": a.duration_ms,
                        "oom_detected": a.oom_detected,
                        "cpu_offload_used": a.cpu_offload_used,
                        "error_detail": a.error_detail,
                    }
                    for a in job.attempts
                ],
            }

    def list_jobs(self, limit: int = 30) -> list[dict]:
        with session_scope(self.database_url) as db:
            jobs = db.scalars(
                select(VisualJob).order_by(VisualJob.created_at.desc()).limit(limit)
            ).all()
            return [
                {
                    "id": j.id,
                    "task_type": j.task_type,
                    "status": j.status,
                    "progress_pct": j.progress_pct,
                    "stage": j.stage,
                    "assigned_node_id": j.assigned_node_id,
                    "target_node_id": j.target_node_id,
                    "error_code": j.error_code,
                    "created_at": j.created_at.isoformat() if j.created_at else None,
                }
                for j in jobs
            ]
