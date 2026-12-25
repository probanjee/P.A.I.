"""PAI Live Intelligence & Multi-Format News Dashboard action tool."""
from __future__ import annotations

from core import intel_feed as _feed


def intel_dashboard(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = str(params.get("action") or "open").strip().lower()
    category = str(params.get("category") or "").strip().lower()
    view_format = str(params.get("view_format") or "").strip().lower()
    query = str(params.get("query") or "").strip()
    raw_idx = params.get("item_index")
    item_index = int(raw_idx) if raw_idx not in (None, "", 0) else None

    if action == "close":
        if player and hasattr(player, "control_intel_dashboard"):
            player.control_intel_dashboard({"action": "close"})
        return "Live Intelligence Dashboard hidden."

    if action == "stop_playback":
        if player and hasattr(player, "control_intel_dashboard"):
            player.control_intel_dashboard({"action": "stop_playback"})
        return "Stopped news playback."

    if action in ("open", "refresh"):
        seed = None
        if query:
            if category == "disaster":
                seed = _feed.fetch_disaster_alerts(6)
            else:
                seed = _feed._ddg_news_items(query, category or "general", max_results=6)
        bundle = _feed.fetch_dashboard_bundle(seed_items=seed, seed_topic=query)
        if player and hasattr(player, "show_intel_bundle"):
            player.show_intel_bundle(bundle, topic=query or "LIVE INTEL TELEMETRY")
            if category:
                player.control_intel_dashboard({"action": "filter_category", "category": category})
            if view_format:
                player.control_intel_dashboard({"action": "set_format", "view_format": view_format})
        items = bundle.get("items") or []
        alerts = bundle.get("alerts") or []
        wx = bundle.get("weather") or {}
        wx_str = f" Live weather in {wx.get('place')}: {wx.get('condition')}, {wx.get('temp_c')}°C." if wx.get("ok") else ""
        top_titles = "; ".join(f"#{it['index']} {it['title']}" for it in items[:3])
        return (
            f"Live Intelligence Dashboard opened with {len(items)} clean stories across general news, "
            f"technology, politics, weather, and {len(alerts)} disaster alerts (all raw links hidden).{wx_str} "
            f"Top items: {top_titles}. Say a number or click any story card to hear me present it one by one."
        )

    if action in ("filter_category", "set_format"):
        if player and hasattr(player, "control_intel_dashboard"):
            cmd = {"action": action, "category": category, "view_format": view_format}
            player.control_intel_dashboard(cmd)
        if category == "disaster":
            alerts = _feed.fetch_disaster_alerts(6)
            if player and hasattr(player, "show_intel_bundle"):
                _feed.reindex_items(alerts)
                player.show_intel_bundle(
                    {"items": [a.to_dict() for a in alerts], "alerts": [a.to_dict() for a in alerts]},
                    topic="DISASTER ALERTS",
                )
        return f"Updated Live Intelligence Dashboard ({category or view_format})."

    if action in ("play_item", "next_item", "prev_item"):
        # Ensure dashboard has items loaded before picking an item
        state = player.get_intel_state() if (player and hasattr(player, "get_intel_state")) else {}
        if not state.get("count"):
            bundle = _feed.fetch_dashboard_bundle(seed_topic=query)
            if player and hasattr(player, "show_intel_bundle"):
                player.show_intel_bundle(bundle, topic=query or "LIVE INTEL TELEMETRY")

        if player and hasattr(player, "control_intel_dashboard"):
            picked = player.control_intel_dashboard({
                "action": action,
                "item_index": item_index,
                "query": query,
                "from_tool": True,
            })
            if isinstance(picked, dict) and picked.get("title"):
                return (
                    f"[PLAY_STORY #{picked.get('index', 1)}] Present ONLY this story concisely in 2 sentences "
                    f"with zero links — Category: {picked.get('category', 'news')} | "
                    f"Source: {picked.get('source', '')} | "
                    f"Headline: {picked.get('title')} | "
                    f"Details: {picked.get('snippet', '')}"
                )
        return "No stories currently available on the dashboard — say 'refresh live news' to fetch updates."

    if action == "status":
        state = player.get_intel_state() if (player and hasattr(player, "get_intel_state")) else {}
        return f"Intel Dashboard state: {state}"

    return f"Unknown intel_dashboard action: {action}"


TOOL = {
    "name": "intel_dashboard",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Controls PAI's floating Holographic Live Intelligence Dashboard (replaces plain terminal news text with "
        "clean multi-format visual widgets and zero raw links). Supports categories: general, technology, politics, "
        "weather & forecast, and disaster alerts; view formats: headlines, newspaper, and short video clips; and "
        "one-by-one story playback on user choice (e.g. play story #3, next story, previous story, pause/stop)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "open",
                    "close",
                    "refresh",
                    "filter_category",
                    "set_format",
                    "play_item",
                    "next_item",
                    "prev_item",
                    "stop_playback",
                    "status",
                ],
                "description": "Dashboard operation to execute.",
            },
            "category": {
                "type": "STRING",
                "enum": ["all", "general", "technology", "politics", "weather", "disaster"],
                "description": "Target feed category.",
            },
            "view_format": {
                "type": "STRING",
                "enum": ["headlines", "newspaper", "clips"],
                "description": "Visual display format.",
            },
            "item_index": {
                "type": "INTEGER",
                "description": "1-based story number to play when action is play_item.",
            },
            "query": {
                "type": "STRING",
                "description": "Optional topic or story search keywords to filter or locate.",
            },
        },
        "required": ["action"],
    },
    "handler": intel_dashboard,
}
