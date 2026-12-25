"""Live Multi-Category Intelligence Feed Aggregator for PAI HUD Dashboard.

Aggregates General News, Technology, Politics, Real-Time Weather & Multi-Day
Forecasts, Disaster Alerts (USGS Seismic + GDACS + News), and Short Video Clips
while stripping ALL raw URLs from displayed headlines, snippets, and spoken
briefings.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import re
import threading
from typing import Any, Callable
import urllib.request
import xml.etree.ElementTree as ET

INTEL_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("all", "ALL FEEDS"),
    ("general", "GENERAL NEWS"),
    ("technology", "TECHNOLOGY"),
    ("politics", "POLITICS"),
    ("weather", "WEATHER & FORECAST"),
    ("disaster", "DISASTER ALERTS"),
)

VIEW_FORMATS: tuple[tuple[str, str], ...] = (
    ("headlines", "HEADLINES"),
    ("newspaper", "NEWSPAPER"),
    ("clips", "VIDEO CLIPS"),
)

_URL_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.IGNORECASE)
_SOURCE_URL_LINE_RE = re.compile(r"^\s*(?:source|link|url)\s*:\s*https?://.*$", re.IGNORECASE)
_TRAILING_BRACKET_SRC_RE = re.compile(r"\s+\[([^\[\]]{2,70})\]\s*$")
_NUM_LINE_RE = re.compile(r"^\s*(\d+)[\.\)\-]\s+(.+)$")

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "disaster": (
        "earthquake", "tsunami", "cyclone", "hurricane", "typhoon", "tornado",
        "flood", "wildfire", "volcano", "landslide", "eruption", "magnitude",
        "evacuation", "emergency alert", "storm surge", "tremor", "seismic",
    ),
    "technology": (
        "ai ", "artificial intelligence", "openai", "google", "microsoft", "apple",
        "nvidia", "spacex", "semiconductor", "chip", "quantum", "cyber", "hack",
        "ransomware", "software", "robot", "startup", "tech", "gadget", "iphone",
        "android", "linux", "cloud", "model", "gpu", "battery", "ev ",
    ),
    "politics": (
        "president", "prime minister", "parliament", "congress", "senate",
        "election", "vote", "minister", "government", "diplomat", "sanction",
        "treaty", "summit", "tariff", "white house", "vatican", "nato", "un ",
        "trump", "war", "ceasefire", "policy", "bill ", "lawmakers",
    ),
    "weather": (
        "weather", "forecast", "temperature", "heatwave", "cold wave", "rainfall",
        "monsoon", "snowfall", "blizzard", "thunderstorm", "humidity", "fog",
    ),
}


@dataclass
class IntelItem:
    index: int
    category: str                  # general | technology | politics | weather | disaster
    title: str
    snippet: str
    source: str = "WORLD WIRE"
    published: str = "LIVE"
    severity: str = "normal"       # normal | advisory | warning | critical
    media_type: str = "article"    # article | clip | weather | alert
    clip_query: str = ""
    duration: str = ""
    location: str = ""
    internal_ref: str = ""         # Internal playback ref only — NEVER rendered as text

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def strip_urls(text: str) -> str:
    """Remove all raw URLs and link lines from any text meant for display or voice."""
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for raw_ln in str(text).splitlines():
        if _SOURCE_URL_LINE_RE.match(raw_ln):
            continue
        ln = _URL_RE.sub("", raw_ln)
        ln = re.sub(r"\s{2,}", " ", ln).strip()
        # Drop orphaned domain/url punctuation remnants
        if not ln or ln in ("-", "•", "Source:", "URL:", "Link:"):
            continue
        cleaned_lines.append(ln)
    return "\n".join(cleaned_lines).strip()


def clean_inline_text(text: str, max_len: int = 320) -> str:
    s = strip_urls(text).replace("\n", " ")
    s = re.sub(r"\s{2,}", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip(" ,;:-") + "…"
    return s


def classify_category(title: str, snippet: str = "", default: str = "general") -> str:
    hay = f" {title} {snippet} ".lower()
    for cat in ("disaster", "weather", "technology", "politics"):
        if any(kw in hay for kw in _CATEGORY_KEYWORDS[cat]):
            return cat
    return default if default in ("general", "technology", "politics", "weather", "disaster") else "general"


def parse_news_text(
    raw_text: str,
    default_category: str = "general",
    topic: str = "",
) -> list[IntelItem]:
    """Parse formatted/numbered news text into structured, link-free IntelItems."""
    if not raw_text:
        return []

    lines = str(raw_text).splitlines()
    items: list[IntelItem] = []
    cur: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal cur
        if not cur:
            return
        title = clean_inline_text(cur["title"], max_len=160)
        source = clean_inline_text(cur.get("source") or "", max_len=48) or "NEWS WIRE"
        snippet = clean_inline_text(" ".join(cur.get("snippets") or []), max_len=280)
        if not title:
            cur = None
            return
        cat = default_category
        if cat in ("all", "general", ""):
            cat = classify_category(title, snippet, default="general")
        items.append(
            IntelItem(
                index=len(items) + 1,
                category=cat,
                title=title,
                snippet=snippet or "Live coverage available — click Play to hear PAI's concise briefing.",
                source=source,
                published="TODAY",
                severity="warning" if cat == "disaster" else "normal",
                media_type="alert" if cat == "disaster" else "article",
                clip_query=f"{title} news report",
                internal_ref=cur.get("internal_ref") or "",
            )
        )
        cur = None

    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        if ln.lower().startswith(("latest news:", "search results for:")):
            continue
        m_num = _NUM_LINE_RE.match(ln)
        if m_num:
            _flush()
            head = m_num.group(2).strip()
            src = ""
            m_src = _TRAILING_BRACKET_SRC_RE.search(head)
            if m_src:
                src = m_src.group(1).strip()
                head = head[: m_src.start()].strip()
            head = re.sub(r"^\*\*|\*\*$", "", head).strip()
            cur = {"title": head, "source": src, "snippets": [], "internal_ref": ""}
            continue

        if cur is not None:
            m_url = _URL_RE.search(ln)
            if m_url and not cur["internal_ref"]:
                cur["internal_ref"] = m_url.group(0)
            cleaned = strip_urls(ln)
            if cleaned:
                cur["snippets"].append(cleaned)

    _flush()

    # Fallback: if Gemini returned bullet or prose paragraphs without numbering
    if not items:
        clean_all = strip_urls(raw_text)
        chunks = [c.strip("•-* ") for c in clean_all.splitlines() if len(c.strip()) > 18]
        for ch in chunks[:8]:
            cat = classify_category(ch, "", default=default_category or "general")
            items.append(
                IntelItem(
                    index=len(items) + 1,
                    category=cat,
                    title=clean_inline_text(ch, max_len=140),
                    snippet=clean_inline_text(topic or ch, max_len=240),
                    source="PAI WIRE",
                    published="LIVE",
                    media_type="article",
                    clip_query=f"{clean_inline_text(ch, 80)} news",
                )
            )

    return items


def _ddg_news_items(query: str, category: str, max_results: int = 6) -> list[IntelItem]:
    try:
        from actions import web_search as ws
        raw = ws._ddg_news(query, max_results=max_results)
    except Exception:
        raw = []

    out: list[IntelItem] = []
    for row in raw:
        title = clean_inline_text(row.get("title") or "", max_len=150)
        if not title:
            continue
        snippet = clean_inline_text(row.get("snippet") or "", max_len=260)
        src = clean_inline_text(row.get("source") or "", max_len=44) or "NEWS WIRE"
        cat = category if category != "all" else classify_category(title, snippet, default="general")
        out.append(
            IntelItem(
                index=0,
                category=cat,
                title=title,
                snippet=snippet or "Developing update — click Play for PAI's spoken summary.",
                source=src,
                published="LIVE",
                severity="warning" if cat == "disaster" else "normal",
                media_type="alert" if cat == "disaster" else "article",
                clip_query=f"{title} news clip",
                internal_ref=str(row.get("url") or ""),
            )
        )
    return out


def _fetch_usgs_quakes(max_items: int = 5) -> list[IntelItem]:
    url = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson"
    req = urllib.request.Request(url, headers={"User-Agent": "PAI-IntelDashboard/1.0"})
    items: list[IntelItem] = []
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        for feat in (data.get("features") or [])[:max_items]:
            props = feat.get("properties") or {}
            mag = props.get("mag")
            place = clean_inline_text(str(props.get("place") or "Global seismic zone"), max_len=90)
            ts_ms = props.get("time")
            ts_str = "RECENT"
            if ts_ms:
                try:
                    ts_str = datetime.fromtimestamp(ts_ms / 1000.0).strftime("%H:%M")
                except Exception:
                    pass
            sev = "critical" if (mag or 0) >= 6.0 else ("warning" if (mag or 0) >= 5.0 else "advisory")
            title = f"M{mag:.1f} Earthquake — {place}" if isinstance(mag, (int, float)) else f"Seismic Activity — {place}"
            tsunami = " Tsunami watch flagged." if props.get("tsunami") else ""
            snippet = (
                f"USGS seismic telemetry detected a magnitude {mag} earthquake near {place}.{tsunami}"
                if mag is not None
                else f"USGS seismic event logged near {place}."
            )
            items.append(
                IntelItem(
                    index=0,
                    category="disaster",
                    title=title,
                    snippet=snippet,
                    source="USGS SEISMIC",
                    published=ts_str,
                    severity=sev,
                    media_type="alert",
                    location=place,
                    clip_query=f"earthquake {place} news",
                )
            )
    except Exception:
        pass
    return items


def _fetch_gdacs_alerts(max_items: int = 4) -> list[IntelItem]:
    url = "https://www.gdacs.org/xml/rss.xml"
    req = urllib.request.Request(url, headers={"User-Agent": "PAI-IntelDashboard/1.0"})
    items: list[IntelItem] = []
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        for it in root.findall(".//item")[:max_items]:
            title = clean_inline_text(it.findtext("title") or "", max_len=140)
            desc = clean_inline_text(re.sub(r"<[^>]+>", " ", it.findtext("description") or ""), max_len=240)
            if not title:
                continue
            low = f"{title} {desc}".lower()
            sev = "critical" if "red" in low else ("warning" if "orange" in low else "advisory")
            items.append(
                IntelItem(
                    index=0,
                    category="disaster",
                    title=title,
                    snippet=desc or "Global Disaster Alert and Coordination System advisory active.",
                    source="GDACS ALERT",
                    published="ACTIVE",
                    severity=sev,
                    media_type="alert",
                    clip_query=f"{title} news report",
                )
            )
    except Exception:
        pass
    return items


def fetch_disaster_alerts(max_items: int = 6) -> list[IntelItem]:
    """Fetch live disaster alerts from USGS + GDACS with news fallback (zero raw URLs)."""
    results: list[IntelItem] = []
    results.extend(_fetch_gdacs_alerts(max_items=3))
    results.extend(_fetch_usgs_quakes(max_items=4))
    if len(results) < 3:
        results.extend(_ddg_news_items("earthquake cyclone flood wildfire disaster alert", "disaster", max_results=4))
    return _dedupe_items(results)[:max_items]


def fetch_weather_snapshot(city: str = "") -> dict[str, Any]:
    """Retrieve live weather + multi-day forecast via Open-Meteo + current GPS."""
    try:
        from actions import location as loc_mod
        from actions import weather_report as wr
    except Exception as e:
        return {"ok": False, "error": str(e), "forecast": [], "items": []}

    place = city.strip()
    lat = lon = None
    if not place:
        loc = loc_mod.get_current_location()
        if loc.get("ok"):
            lat = float(loc["latitude"])
            lon = float(loc["longitude"])
            place = str(loc.get("display_name") or "Local Area")
    if lat is None or lon is None:
        if place:
            geo = wr._geocode_city(place)
            if geo:
                lat, lon, place = geo
    if lat is None or lon is None:
        return {"ok": False, "error": "Location unavailable", "forecast": [], "items": []}

    data = wr._fetch_open_meteo(lat, lon)
    if not data:
        return {"ok": False, "error": "Open-Meteo unreachable", "place": place, "forecast": [], "items": []}

    return build_weather_snapshot(place, data)


def build_weather_snapshot(place: str, data: dict[str, Any]) -> dict[str, Any]:
    """Build structured dashboard weather + 3-day forecast + weather IntelItems."""
    try:
        from actions.weather_report import _describe_wmo, _format_spoken_summary
    except Exception:
        _describe_wmo = lambda code: "Clear"
        _format_spoken_summary = lambda p, w, d: f"Live weather in {p}."

    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    rain_p = daily.get("precipitation_probability_max") or []

    cond = _describe_wmo(cur.get("weather_code"))
    temp_c = cur.get("temperature_2m")
    feels_c = cur.get("apparent_temperature")
    humidity = cur.get("relative_humidity_2m")
    wind_kmh = cur.get("wind_speed_10m")
    precip_mm = cur.get("precipitation")

    forecast: list[dict[str, Any]] = []
    for i, d_str in enumerate(dates[:4]):
        try:
            day_lbl = "TODAY" if i == 0 else datetime.strptime(d_str, "%Y-%m-%d").strftime("%a").upper()
        except Exception:
            day_lbl = f"DAY {i + 1}"
        forecast.append({
            "date": d_str,
            "day_label": day_lbl,
            "cond": _describe_wmo(codes[i]) if i < len(codes) else "—",
            "max_c": tmax[i] if i < len(tmax) else None,
            "min_c": tmin[i] if i < len(tmin) else None,
            "rain_pct": rain_p[i] if i < len(rain_p) else None,
        })

    spoken = _format_spoken_summary(place, "today", data)
    fc_spoken = _format_spoken_summary(place, "forecast", data)

    items: list[IntelItem] = [
        IntelItem(
            index=0,
            category="weather",
            title=f"Live Weather — {place}: {cond}, {temp_c}°C",
            snippet=spoken,
            source="OPEN-METEO LIVE",
            published="NOW",
            media_type="weather",
            location=place,
            clip_query=f"{place} weather forecast today",
        ),
        IntelItem(
            index=0,
            category="weather",
            title=f"Multi-Day Forecast — {place}",
            snippet=fc_spoken,
            source="OPEN-METEO FORECAST",
            published="3-DAY",
            media_type="weather",
            location=place,
            clip_query=f"{place} 5 day weather forecast",
        ),
    ]

    return {
        "ok": True,
        "place": place,
        "condition": cond,
        "temp_c": temp_c,
        "feels_like_c": feels_c,
        "humidity": humidity,
        "wind_kmh": wind_kmh,
        "precip_mm": precip_mm,
        "forecast": forecast,
        "summary": spoken,
        "forecast_summary": fc_spoken,
        "items": items,
    }


def fetch_video_clips(topic: str = "world news", max_items: int = 6) -> list[IntelItem]:
    """Fetch short broadcast news clips (metadata only; never displays raw URLs)."""
    clips: list[IntelItem] = []
    try:
        from actions.web_search import _get_ddgs
        DDGS = _get_ddgs()
        with DDGS() as ddgs:
            for r in ddgs.videos(f"{topic} news highlight", max_results=max_items):
                title = clean_inline_text(r.get("title") or "", max_len=140)
                if not title:
                    continue
                pub = clean_inline_text(r.get("publisher") or r.get("uploader") or "BROADCAST", max_len=36)
                dur = clean_inline_text(str(r.get("duration") or "SHORT"), max_len=14)
                desc = clean_inline_text(r.get("description") or title, max_len=210)
                clips.append(
                    IntelItem(
                        index=0,
                        category=classify_category(title, desc, default="general"),
                        title=title,
                        snippet=desc,
                        source=pub.upper() if pub else "BROADCAST CLIP",
                        published=dur or "CLIP",
                        duration=dur or "SHORT",
                        media_type="clip",
                        clip_query=title,
                        internal_ref=str(r.get("content") or r.get("embed_url") or ""),
                    )
                )
    except Exception:
        pass
    return clips


def _dedupe_items(items: list[IntelItem]) -> list[IntelItem]:
    seen: set[str] = set()
    unique: list[IntelItem] = []
    for it in items:
        key = re.sub(r"[^a-z0-9]+", "", it.title.lower())[:56]
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(it)
    return unique


def reindex_items(items: list[IntelItem]) -> list[IntelItem]:
    for idx, it in enumerate(items, 1):
        it.index = idx
    return items


def fetch_dashboard_bundle(
    seed_items: list[IntelItem] | None = None,
    seed_topic: str = "",
) -> dict[str, Any]:
    """Fetch balanced live updates across all 6 required categories in parallel."""
    buckets: dict[str, Any] = {
        "general": list(seed_items or []),
        "technology": [],
        "politics": [],
        "disaster": [],
        "weather": {"ok": False, "forecast": [], "items": []},
        "clips": [],
    }

    def _run(fn: Callable[[], Any], key: str) -> None:
        try:
            res = fn()
            if res:
                buckets[key] = res
        except Exception:
            pass

    jobs = [
        threading.Thread(target=_run, args=(lambda: _ddg_news_items(seed_topic or "top world news today", "general", 6), "general"), daemon=True),
        threading.Thread(target=_run, args=(lambda: _ddg_news_items("technology AI software cybersecurity news today", "technology", 5), "technology"), daemon=True),
        threading.Thread(target=_run, args=(lambda: _ddg_news_items("world politics government policy summit news", "politics", 5), "politics"), daemon=True),
        threading.Thread(target=_run, args=(lambda: fetch_disaster_alerts(5), "disaster"), daemon=True),
        threading.Thread(target=_run, args=(lambda: fetch_weather_snapshot(""), "weather"), daemon=True),
        threading.Thread(target=_run, args=(lambda: fetch_video_clips(seed_topic or "world news technology", 6), "clips"), daemon=True),
    ]
    if seed_items:
        # Keep caller's primary news items first without replacing them
        jobs = jobs[1:]

    for t in jobs:
        t.start()
    for t in jobs:
        t.join(timeout=5.5)

    weather_snap = buckets["weather"] if isinstance(buckets["weather"], dict) else {}
    weather_items = list(weather_snap.get("items") or [])
    merged = _dedupe_items(
        list(buckets["general"])
        + list(buckets["technology"])
        + list(buckets["politics"])
        + list(buckets["disaster"])
        + weather_items
    )
    reindex_items(merged)

    clips = list(buckets["clips"] or [])
    if not clips and merged:
        # Synthesize playable short-clip broadcast cards from top stories if video search is offline
        for src_it in merged[:6]:
            clips.append(
                IntelItem(
                    index=src_it.index,
                    category=src_it.category,
                    title=src_it.title,
                    snippet=src_it.snippet,
                    source=src_it.source,
                    published="BROADCAST BRIEF",
                    severity=src_it.severity,
                    media_type="clip",
                    duration="VIDEO BRIEF",
                    clip_query=src_it.clip_query or src_it.title,
                    internal_ref=src_it.internal_ref,
                )
            )
    else:
        for i, c in enumerate(clips, 1):
            c.index = i

    return {
        "items": [it.to_dict() for it in merged],
        "clips": [c.to_dict() for c in clips],
        "weather": weather_snap,
        "alerts": [it.to_dict() for it in merged if it.category == "disaster"][:4],
        "updated_at": datetime.now().strftime("%H:%M:%S"),
    }
