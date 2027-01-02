"""Social Media Manager action tool: plan campaigns, schedule posts, attach SDXL visuals, publish, review analytics."""
from __future__ import annotations

from cognitive_engine.social.engine import SocialMediaEngine


def social_manager(
    parameters: dict,
    player=None,
    session_memory=None,
    security_manager=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "list_posts").strip().lower()

    if security_manager is not None:
        ok_sec, sec_msg = security_manager.is_tool_allowed("social_manager")
        if not ok_sec:
            return sec_msg

    eng = SocialMediaEngine()

    if action == "plan_campaign":
        name = str(params.get("campaign_name") or params.get("title") or "P.A.I. Campaign").strip()
        goal = str(params.get("goal") or "").strip()
        raw_plats = params.get("platforms")
        plats = raw_plats if isinstance(raw_plats, list) else (
            [p.strip() for p in str(params.get("platform") or "linkedin,x,instagram").split(",") if p.strip()]
        )
        res = eng.plan_campaign(name, goal=goal, platforms=plats, cadence_days=int(params.get("cadence_days") or 7))
        if player and hasattr(player, "write_log"):
            player.write_log(f"[Social] Planned campaign '{name}' ({len(res['posts'])} posts)")
        return f"Planned campaign '{res['campaign']['name']}' with {len(res['posts'])} scheduled posts."

    if action == "schedule_post":
        plat = str(params.get("platform") or "linkedin").strip().lower()
        cap = str(params.get("caption") or params.get("text") or "").strip()
        if not cap:
            return "Provide 'caption' text for schedule_post."
        post = eng.schedule_post(
            platform=plat,
            caption=cap,
            title=str(params.get("title") or ""),
            hashtags=params.get("hashtags") if isinstance(params.get("hashtags"), list) else None,
            media_path=str(params.get("media_path") or ""),
            scheduled_for=str(params.get("scheduled_for") or ""),
            campaign_id=str(params.get("campaign_id") or ""),
        )
        if player and hasattr(player, "write_log"):
            player.write_log(f"[Social] Scheduled {plat} post ({post['id']})")
        return f"Saved {plat} post {post['id']} (status={post['status']})."

    if action == "attach_visual":
        pid = str(params.get("post_id") or "").strip()
        prompt = str(params.get("image_prompt") or "").strip()
        if not pid or not prompt:
            return "Provide both 'post_id' and 'image_prompt'."
        res = eng.attach_sdxl_visual(pid, prompt)
        return f"Attached visual to {pid}: {res.get('media_path')}" if res.get("ok") else str(res.get("message"))

    if action == "publish_post":
        pid = str(params.get("post_id") or "").strip()
        if not pid:
            return "Provide 'post_id' to publish."
        res = eng.publish_post(pid, skip_confirm=bool(params.get("skip_confirm", False)))
        return str(res.get("message") or res)

    if action == "import_metrics":
        csv_p = str(params.get("csv_path") or "").strip()
        res = eng.import_metrics_csv(csv_p, default_platform=str(params.get("platform") or "linkedin"))
        return str(res.get("message") or res)

    if action == "performance":
        perf = eng.performance_summary(platform=str(params.get("platform") or ""))
        return str(perf.get("summary") or perf)

    if action == "list_posts":
        posts = eng.list_posts(
            platform=str(params.get("platform") or ""),
            status=str(params.get("status") or ""),
            limit=12,
        )
        if not posts:
            return "No social posts planned yet."
        return "\n".join(
            f"- {p['id']} [{p['platform']}] ({p['status']}) {p['title'][:50]} @ {p['scheduled_for'] or 'unscheduled'}"
            for p in posts
        )

    return f"Unknown social_manager action: {action!r}"


TOOL = {
    "name": "social_manager",
    "version": "2.0.0",
    "security_tier": "creator",
    "description": (
        "Plan campaigns, schedule posts across Instagram/Facebook/LinkedIn/X/YouTube/Local, "
        "generate ComfyUI SDXL visuals, publish behind confirmation, and review real performance metrics."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["plan_campaign", "schedule_post", "attach_visual", "publish_post", "import_metrics", "performance", "list_posts"],
                "description": "Social media action to execute.",
            },
            "campaign_name": {"type": "STRING"},
            "goal": {"type": "STRING"},
            "platform": {"type": "STRING", "description": "local | instagram | facebook | linkedin | x | youtube"},
            "platforms": {"type": "ARRAY", "items": {"type": "STRING"}},
            "post_id": {"type": "STRING"},
            "title": {"type": "STRING"},
            "caption": {"type": "STRING"},
            "media_path": {"type": "STRING"},
            "image_prompt": {"type": "STRING"},
            "scheduled_for": {"type": "STRING", "description": "ISO datetime YYYY-MM-DDTHH:MM:SS"},
            "csv_path": {"type": "STRING", "description": "CSV analytics export path for import_metrics"},
        },
        "required": ["action"],
    },
    "handler": social_manager,
}
