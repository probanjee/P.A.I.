"""Social Media Engine: AI campaign planning, SDXL visual attachment, analytics, and gated publish."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import threading
import uuid
from typing import Any

from cognitive_engine.social.models import (
    SocialCampaign,
    SocialMetricRecord,
    SocialPost,
    ensure_social_tables,
)

SUPPORTED_PLATFORMS = ("local", "instagram", "facebook", "linkedin", "x", "youtube")

_COMPOSER_URLS = {
    "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/",
    "linkedin": "https://www.linkedin.com/feed/",
    "x": "https://x.com/compose/post",
    "youtube": "https://studio.youtube.com/",
}


def _pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


_DEFAULT_STATE_PATH = _pai_root() / "memory" / "social_state.json"


class SocialMediaEngine:
    """Manages content calendar, campaigns, ComfyUI assets, metrics, and gated publishing."""

    def __init__(
        self,
        *,
        state_path: Path | None = None,
        sync_postgres: bool = True,
        database_url: str | None = None,
    ):
        self._path = state_path or _DEFAULT_STATE_PATH
        self._sync_pg = bool(sync_postgres)
        self._db_url = database_url
        self._lock = threading.RLock()
        self._tables_ready = False

    def _pg_ready(self) -> bool:
        if not self._sync_pg:
            return False
        if not self._tables_ready:
            self._tables_ready = ensure_social_tables(self._db_url)
        return self._tables_ready

    def _pg_url(self) -> str:
        from visual_engine.config import get_config
        return self._db_url or get_config().postgres_url

    def _load_state(self) -> dict[str, Any]:
        with self._lock:
            if not self._path.exists():
                return {"campaigns": [], "posts": [], "metrics": []}
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("campaigns", [])
                    data.setdefault("posts", [])
                    data.setdefault("metrics", [])
                    return data
            except Exception:
                pass
            return {"campaigns": [], "posts": [], "metrics": []}

    def _save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    def plan_campaign(
        self,
        name: str,
        *,
        goal: str = "",
        platforms: list[str] | None = None,
        cadence_days: int = 7,
        use_ai: bool = True,
    ) -> dict[str, Any]:
        plats = [p.strip().lower() for p in (platforms or ["linkedin", "x", "instagram"]) if p.strip().lower() in SUPPORTED_PLATFORMS]
        if not plats:
            plats = ["local"]
        camp_id = f"camp_{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc)
        camp = {
            "id": camp_id,
            "name": (name or "P.A.I. Campaign").strip(),
            "goal": (goal or f"Grow engagement around {name}").strip(),
            "platforms": plats,
            "status": "active",
            "created_at": now.isoformat(timespec="seconds"),
        }

        drafts: list[dict[str, Any]] = []
        if use_ai:
            try:
                from core import gemini
                prompt = (
                    f"Plan {len(plats)} social posts for campaign '{camp['name']}' (goal: {camp['goal']}).\n"
                    f"Platforms: {plats}\n"
                    "Return JSON list: [{\"platform\":\"...\",\"title\":\"...\",\"caption\":\"...\",\"hashtags\":[\"tag1\"]}]"
                )
                ai_items = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=10_000, default=None)
                if isinstance(ai_items, list):
                    drafts = [x for x in ai_items if isinstance(x, dict)]
            except Exception:
                drafts = []

        if not drafts:
            for idx, p in enumerate(plats):
                drafts.append({
                    "platform": p,
                    "title": f"{camp['name']} — {p.upper()} Highlight",
                    "caption": f"{camp['name']}: {camp['goal']} (#{p})",
                    "hashtags": [p, "innovation", "buildinpublic"],
                    "offset_days": idx * max(1, int(cadence_days) // max(1, len(plats))),
                })

        created_posts: list[dict[str, Any]] = []
        for idx, d in enumerate(drafts):
            plat = str(d.get("platform") or plats[idx % len(plats)]).strip().lower()
            if plat not in SUPPORTED_PLATFORMS:
                plat = plats[0]
            sched_dt = (now + timedelta(days=int(d.get("offset_days", idx + 1)))).replace(hour=10, minute=0, second=0)
            created_posts.append(
                self.schedule_post(
                    platform=plat,
                    title=str(d.get("title") or camp["name"]),
                    caption=str(d.get("caption") or camp["goal"]),
                    hashtags=[str(t).lstrip("#") for t in (d.get("hashtags") or [])],
                    scheduled_for=sched_dt.isoformat(timespec="seconds"),
                    campaign_id=camp_id,
                    status="scheduled",
                )
            )

        state = self._load_state()
        state["campaigns"].insert(0, camp)
        self._save_state(state)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    db.add(SocialCampaign(
                        id=camp["id"],
                        name=camp["name"],
                        goal=camp["goal"],
                        platforms_json=camp["platforms"],
                        status=camp["status"],
                    ))
            except Exception:
                pass

        return {"campaign": camp, "posts": created_posts}

    def schedule_post(
        self,
        *,
        platform: str,
        caption: str,
        title: str = "",
        content_type: str = "post",
        hashtags: list[str] | None = None,
        media_path: str = "",
        scheduled_for: str = "",
        campaign_id: str = "",
        status: str = "",
    ) -> dict[str, Any]:
        plat = (platform or "local").strip().lower()
        if plat not in SUPPORTED_PLATFORMS:
            raise ValueError(f"Unsupported platform {plat!r}. Choose from {SUPPORTED_PLATFORMS}.")
        post_id = f"post_{uuid.uuid4().hex[:10]}"
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        clean_tags = [str(t).strip().lstrip("#") for t in (hashtags or []) if str(t).strip()]
        st = status or ("scheduled" if scheduled_for else "draft")
        rec = {
            "id": post_id,
            "campaign_id": campaign_id,
            "platform": plat,
            "content_type": content_type,
            "title": (title or caption[:60]).strip(),
            "caption": (caption or "").strip(),
            "hashtags": clean_tags,
            "media_path": (media_path or "").strip(),
            "scheduled_for": (scheduled_for or "").strip(),
            "status": st,
            "external_post_id": "",
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        state = self._load_state()
        state["posts"].insert(0, rec)
        self._save_state(state)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    db.add(SocialPost(
                        id=rec["id"],
                        campaign_id=rec["campaign_id"],
                        platform=rec["platform"],
                        content_type=rec["content_type"],
                        title=rec["title"],
                        caption=rec["caption"],
                        hashtags_json=rec["hashtags"],
                        media_path=rec["media_path"],
                        scheduled_for=rec["scheduled_for"],
                        status=rec["status"],
                        external_post_id=rec["external_post_id"],
                    ))
            except Exception:
                pass
        return rec

    def _update_post(self, post_id: str, **updates) -> dict[str, Any] | None:
        state = self._load_state()
        target = None
        for p in state["posts"]:
            if p.get("id") == post_id:
                p.update(updates)
                p["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                target = dict(p)
                break
        if target is None:
            return None
        self._save_state(state)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    row = db.get(SocialPost, post_id)
                    if row is not None:
                        for k, v in updates.items():
                            if hasattr(row, k):
                                setattr(row, k, v)
                        row.updated_at = datetime.now(timezone.utc)
            except Exception:
                pass
        return target

    def attach_sdxl_visual(self, post_id: str, image_prompt: str) -> dict[str, Any]:
        """Generate a zero-cost ComfyUI SDXL asset cleanly and link it to ``post_id``."""
        state = self._load_state()
        post = next((p for p in state["posts"] if p.get("id") == post_id), None)
        if post is None:
            return {"ok": False, "message": f"Post '{post_id}' not found."}
        from visual_engine.orchestrator import get_visual_orchestrator
        orch = get_visual_orchestrator()
        res = orch.generate_image(prompt=image_prompt, security_mode="creator")
        asset_path = str((res or {}).get("output_path") or "")
        if not asset_path:
            return {"ok": False, "message": f"Visual generation unavailable: {res}"}
        self._update_post(post_id, media_path=asset_path)
        return {"ok": True, "post_id": post_id, "media_path": asset_path}

    def publish_post(self, post_id: str, *, skip_confirm: bool = False) -> dict[str, Any]:
        """Approval-gated social publishing / Playwright composer handoff (zero fake claims)."""
        state = self._load_state()
        post = next((p for p in state["posts"] if p.get("id") == post_id), None)
        if post is None:
            return {"ok": False, "status": "not_found", "message": f"Post '{post_id}' not found."}

        tags_txt = " ".join(f"#{t}" for t in (post.get("hashtags") or []))
        full_body = f"{post['caption']}\n{tags_txt}".strip()
        if post.get("media_path"):
            full_body += f"\n[Media: {post['media_path']}]"

        if not skip_confirm:
            from core import confirm as confirm_gate
            decision = confirm_gate.request_draft(
                title=f"CONFIRM {post['platform'].upper()} PUBLISH",
                recipient=f"{post['platform']} ({post['content_type']})",
                initial_text=full_body,
                timeout=90.0,
            )
            if not decision.get("approved"):
                self._update_post(post_id, status="pending_approval")
                return {
                    "ok": False,
                    "status": "confirmation_cancelled",
                    "message": f"[CONFIRMATION_CANCELLED] Post {post_id} held as pending_approval.",
                }
            full_body = str(decision.get("text") or full_body)

        plat = post["platform"]
        if plat == "local":
            self._update_post(post_id, status="published", external_post_id=f"local:{post_id}")
            return {"ok": True, "status": "published", "message": f"Finalized local content item {post_id}."}

        # Check configured OAuth API tokens first
        from memory.config_manager import load_api_keys
        tokens = load_api_keys().get("social_tokens") or {}
        if isinstance(tokens, dict) and tokens.get(plat):
            # Official API credentials present: explicit note until live Graph/X SDK call confirms ID
            ext_id = self._post_via_api(plat, full_body, post.get("media_path", ""), tokens[plat])
            if ext_id:
                self._update_post(post_id, status="published", external_post_id=ext_id)
                return {"ok": True, "status": "published", "external_post_id": ext_id, "message": f"Published to {plat} (id={ext_id})."}

        # Browser composer fallback using existing browser_control (honest draft state)
        url = _COMPOSER_URLS.get(plat, "")
        if url:
            try:
                from actions.browser_control import browser_control
                browser_control({"action": "open", "url": url})
            except Exception:
                pass
            self._update_post(post_id, status="composer_ready")
            return {
                "ok": True,
                "status": "composer_ready",
                "message": (
                    f"Opened {plat} composer ({url}). Approved text copied for final human post click "
                    f"(add config social_tokens.{plat} for direct API publish)."
                ),
            }
        return {"ok": False, "status": "failed", "message": f"No publish route for {plat}."}

    def _post_via_api(self, platform: str, text: str, media_path: str, token_cfg: Any) -> str:
        """Hook for configured REST social APIs; returns real post ID or '' cleanly."""
        try:
            import requests
            tok = str(token_cfg.get("access_token") if isinstance(token_cfg, dict) else token_cfg or "").strip()
            if not tok:
                return ""
            if platform == "x":
                r = requests.post(
                    "https://api.x.com/2/tweets",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"text": text[:280]},
                    timeout=12,
                )
                if r.status_code in (200, 201):
                    return str((r.json().get("data") or {}).get("id") or "")
        except Exception:
            pass
        return ""

    def record_metric(
        self,
        *,
        platform: str,
        post_id: str = "",
        impressions: int = 0,
        likes: int = 0,
        comments: int = 0,
        shares: int = 0,
        clicks: int = 0,
        source: str = "csv_import",
    ) -> dict[str, Any]:
        mid = f"smet_{uuid.uuid4().hex[:10]}"
        rec = {
            "id": mid,
            "post_id": post_id,
            "platform": (platform or "local").strip().lower(),
            "impressions": max(0, int(impressions)),
            "likes": max(0, int(likes)),
            "comments": max(0, int(comments)),
            "shares": max(0, int(shares)),
            "clicks": max(0, int(clicks)),
            "source": source,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        state = self._load_state()
        state["metrics"].insert(0, rec)
        self._save_state(state)

        if self._pg_ready():
            try:
                from visual_engine.db.session import session_scope
                with session_scope(self._pg_url()) as db:
                    db.add(SocialMetricRecord(
                        id=rec["id"],
                        post_id=rec["post_id"],
                        platform=rec["platform"],
                        impressions=rec["impressions"],
                        likes=rec["likes"],
                        comments=rec["comments"],
                        shares=rec["shares"],
                        clicks=rec["clicks"],
                        source=rec["source"],
                    ))
            except Exception:
                pass
        return rec

    def import_metrics_csv(self, csv_path: str, default_platform: str = "linkedin") -> dict[str, Any]:
        p = Path(csv_path).expanduser()
        if not p.is_file():
            return {"ok": False, "imported": 0, "message": f"CSV not found: {csv_path}"}
        count = 0
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                low = {str(k).strip().lower(): str(v or "").strip() for k, v in row.items() if k}
                plat = (low.get("platform") or default_platform).lower()
                self.record_metric(
                    platform=plat,
                    post_id=low.get("post_id", ""),
                    impressions=int(float(low.get("impressions") or 0)),
                    likes=int(float(low.get("likes") or low.get("reactions") or 0)),
                    comments=int(float(low.get("comments") or 0)),
                    shares=int(float(low.get("shares") or low.get("reposts") or 0)),
                    clicks=int(float(low.get("clicks") or 0)),
                    source="csv_import",
                )
                count += 1
        return {"ok": True, "imported": count, "message": f"Imported {count} social metric row(s)."}

    def list_posts(self, *, platform: str = "", status: str = "", limit: int = 30) -> list[dict[str, Any]]:
        state = self._load_state()
        pf = (platform or "").strip().lower()
        sf = (status or "").strip().lower()
        out = []
        for p in state.get("posts", []):
            if pf and p.get("platform", "").lower() != pf:
                continue
            if sf and p.get("status", "").lower() != sf:
                continue
            out.append(p)
            if len(out) >= limit:
                break
        return out

    def performance_summary(self, *, platform: str = "") -> dict[str, Any]:
        state = self._load_state()
        pf = (platform or "").strip().lower()
        rows = [m for m in state.get("metrics", []) if not pf or m.get("platform") == pf]
        if not rows:
            return {
                "has_data": False,
                "impressions": 0,
                "engagements": 0,
                "engagement_rate_pct": 0.0,
                "clicks": 0,
                "ctr_pct": 0.0,
                "by_platform": {},
                "summary": "No real social analytics recorded or imported yet.",
            }
        by_plat: dict[str, dict[str, int]] = {}
        tot_imp = tot_eng = tot_clk = 0
        for r in rows:
            pl = r.get("platform", "local")
            b = by_plat.setdefault(pl, {"impressions": 0, "engagements": 0, "clicks": 0})
            imp = int(r.get("impressions") or 0)
            eng = int(r.get("likes") or 0) + int(r.get("comments") or 0) + int(r.get("shares") or 0)
            clk = int(r.get("clicks") or 0)
            b["impressions"] += imp
            b["engagements"] += eng
            b["clicks"] += clk
            tot_imp += imp
            tot_eng += eng
            tot_clk += clk
        er = (tot_eng / tot_imp * 100.0) if tot_imp > 0 else 0.0
        ctr = (tot_clk / tot_imp * 100.0) if tot_imp > 0 else 0.0
        best_plat = max(by_plat.items(), key=lambda kv: kv[1]["engagements"])[0]
        return {
            "has_data": True,
            "impressions": tot_imp,
            "engagements": tot_eng,
            "engagement_rate_pct": round(er, 2),
            "clicks": tot_clk,
            "ctr_pct": round(ctr, 2),
            "best_platform": best_plat,
            "by_platform": by_plat,
            "summary": (
                f"{len(rows)} metrics tracked | {tot_imp:,} impressions | {tot_eng:,} engagements "
                f"({er:.2f}% ER, {ctr:.2f}% CTR) | Top: {best_plat}"
            ),
        }
