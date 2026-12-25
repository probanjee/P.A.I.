"""Live weather report action for PAI.

Uses Open-Meteo for real-time current conditions and multi-day forecasts.
When no city is provided (or when the user asks about "here" / "current
location" / "my location"), automatically reads the device GPS / OS location
via actions.location.get_current_location(). Falls back to Google weather search
only if live API retrieval fails or open_browser=True is requested.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus
import webbrowser

import requests

try:
    from .location import get_current_location
except ImportError:
    from actions.location import get_current_location

_REQUEST_HEADERS = {"User-Agent": "PAI-Assistant/1.0"}

_CURRENT_LOCATION_ALIASES = frozenset({
    "here",
    "current",
    "current location",
    "my location",
    "local",
    "gps",
    "nearby",
    "around here",
    "this location",
    "my city",
    "where i am",
})

_WMO_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _describe_wmo(code: Any) -> str:
    try:
        return _WMO_CODES.get(int(code), f"Condition code {code}")
    except (TypeError, ValueError):
        return "Unknown conditions"


def _is_current_location_query(city: str | None) -> bool:
    if not city or not isinstance(city, str):
        return True
    cleaned = city.strip().casefold()
    return not cleaned or cleaned in _CURRENT_LOCATION_ALIASES


def _geocode_city(city: str) -> tuple[float, float, str] | None:
    queries = [city.strip()]
    if "," in city:
        first = city.split(",", 1)[0].strip()
        if first and first not in queries:
            queries.append(first)

    for query in queries:
        try:
            resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": query, "count": 1, "language": "en", "format": "json"},
                headers=_REQUEST_HEADERS,
                timeout=6,
            )
            if resp.status_code != 200:
                continue
            results = resp.json().get("results") or []
            if not results:
                continue
            top = results[0]
            lat = float(top["latitude"])
            lon = float(top["longitude"])
            parts: list[str] = []
            for key in ("name", "admin1", "country"):
                val = str(top.get(key) or "").strip()
                if val and val not in parts:
                    parts.append(val)
            place = ", ".join(parts) or city.strip()
            return lat, lon, place
        except Exception:
            continue
    return None


def _fetch_open_meteo(lat: float, lon: float) -> dict[str, Any] | None:
    try:
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": (
                    "temperature_2m,relative_humidity_2m,apparent_temperature,"
                    "precipitation,weather_code,wind_speed_10m"
                ),
                "daily": (
                    "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max"
                ),
                "timezone": "auto",
                "forecast_days": 5,
            },
            headers=_REQUEST_HEADERS,
            timeout=8,
        )
        if resp.status_code == 200:
            data = resp.json()
            if "current" in data or "daily" in data:
                return data
    except Exception:
        pass
    return None


def _open_browser_fallback(place: str, when: str) -> bool:
    query = f"weather in {place} {when}".strip()
    url = f"https://www.google.com/search?q={quote_plus(query)}"
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _format_card(place: str, data: dict[str, Any], loc_meta: dict[str, Any] | None) -> str:
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    lines: list[str] = [f"Location: {place}"]

    if loc_meta and loc_meta.get("source"):
        acc = loc_meta.get("accuracy_m")
        acc_str = f" (~{int(round(acc))} m)" if acc is not None else ""
        lines.append(
            f"GPS:      {loc_meta['latitude']:.5f}, {loc_meta['longitude']:.5f}"
            f"{acc_str} [{loc_meta['source']}]"
        )

    if current:
        cond = _describe_wmo(current.get("weather_code"))
        temp = current.get("temperature_2m")
        feels = current.get("apparent_temperature")
        hum = current.get("relative_humidity_2m")
        wind = current.get("wind_speed_10m")
        precip = current.get("precipitation")
        lines.append("")
        lines.append(f"Now:      {cond}")
        if temp is not None:
            feels_txt = f" (feels like {feels}°C)" if feels is not None else ""
            lines.append(f"Temp:     {temp}°C{feels_txt}")
        if hum is not None:
            lines.append(f"Humidity: {hum}%")
        if wind is not None:
            lines.append(f"Wind:     {wind} km/h")
        if precip is not None:
            lines.append(f"Precip:   {precip} mm")

    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    t_max = daily.get("temperature_2m_max") or []
    t_min = daily.get("temperature_2m_min") or []
    rain_p = daily.get("precipitation_probability_max") or []

    if dates:
        lines.append("")
        lines.append("Forecast:")
        for i, date_str in enumerate(dates[:5]):
            cond = _describe_wmo(codes[i]) if i < len(codes) else "-"
            hi = f"{t_max[i]}°C" if i < len(t_max) and t_max[i] is not None else "-"
            lo = f"{t_min[i]}°C" if i < len(t_min) and t_min[i] is not None else "-"
            rp = (
                f", rain {rain_p[i]}%"
                if i < len(rain_p) and rain_p[i] is not None
                else ""
            )
            lines.append(f"  {date_str}: {cond}, {lo} – {hi}{rp}")

    return "\n".join(lines)


def _format_spoken_summary(
    place: str,
    when: str,
    data: dict[str, Any],
) -> str:
    when_lower = when.casefold()
    current = data.get("current") or {}
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    t_max = daily.get("temperature_2m_max") or []
    t_min = daily.get("temperature_2m_min") or []
    rain_p = daily.get("precipitation_probability_max") or []

    if "tomorrow" in when_lower and len(dates) >= 2:
        cond = _describe_wmo(codes[1]) if len(codes) > 1 else "Unknown"
        hi = f"{t_max[1]}°C" if len(t_max) > 1 else "N/A"
        lo = f"{t_min[1]}°C" if len(t_min) > 1 else "N/A"
        rp = f", {rain_p[1]}% chance of rain" if len(rain_p) > 1 and rain_p[1] is not None else ""
        return (
            f"Tomorrow's forecast for {place} ({dates[1]}): {cond}, "
            f"high {hi}, low {lo}{rp}."
        )

    if any(k in when_lower for k in ("week", "forecast", "5 day", "five day")) and dates:
        snippets: list[str] = []
        for i in range(min(3, len(dates))):
            cond = _describe_wmo(codes[i]) if i < len(codes) else ""
            hi = f"{t_max[i]}°C" if i < len(t_max) else ""
            lo = f"{t_min[i]}°C" if i < len(t_min) else ""
            snippets.append(f"{dates[i]}: {cond} ({lo} to {hi})")
        return f"Forecast for {place}: " + "; ".join(snippets) + "."

    parts: list[str] = []
    if current:
        cond = _describe_wmo(current.get("weather_code"))
        temp = current.get("temperature_2m")
        feels = current.get("apparent_temperature")
        hum = current.get("relative_humidity_2m")
        wind = current.get("wind_speed_10m")
        summary = f"Current weather in {place}: {cond}, {temp}°C"
        if feels is not None:
            summary += f" (feels like {feels}°C)"
        if hum is not None:
            summary += f", humidity {hum}%"
        if wind is not None:
            summary += f", wind {wind} km/h"
        parts.append(summary + ".")

    if dates and t_max and t_min:
        rp = f", rain chance {rain_p[0]}%" if rain_p and rain_p[0] is not None else ""
        parts.append(f"Today's high {t_max[0]}°C, low {t_min[0]}°C{rp}.")

    return " ".join(parts) if parts else f"Weather data retrieved for {place}."


def weather_action(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    """Fetch live weather for a specified city or the user's current GPS location."""
    params = parameters or {}
    raw_city = params.get("city")
    when = str(params.get("time") or "today").strip() or "today"
    open_browser = bool(params.get("open_browser", False))

    loc_meta: dict[str, Any] | None = None
    if _is_current_location_query(raw_city):
        loc_meta = get_current_location()
        if not loc_meta["ok"]:
            msg = (
                f"Sir, I couldn't get your current GPS location for the weather report: "
                f"{loc_meta['error']}"
            )
            _log(msg, player)
            return msg
        lat = float(loc_meta["latitude"])
        lon = float(loc_meta["longitude"])
        place = loc_meta["display_name"]
    else:
        city = str(raw_city).strip()
        geo = _geocode_city(city)
        if geo is None:
            if _open_browser_fallback(city, when):
                msg = (
                    f"I couldn't resolve '{city}' via the weather API, "
                    f"so I opened Google weather in your browser, sir."
                )
            else:
                msg = f"Sir, I couldn't find weather coordinates for '{city}'."
            _log(msg, player)
            return msg
        lat, lon, place = geo

    weather_data = _fetch_open_meteo(lat, lon)
    if weather_data is None:
        if _open_browser_fallback(place, when):
            msg = (
                f"Live weather API is unavailable right now, "
                f"so I opened the weather for {place} ({when}) in your browser, sir."
            )
        else:
            msg = f"Sir, I couldn't reach the weather service for {place}."
        _log(msg, player)
        return msg

    if open_browser:
        _open_browser_fallback(place, when)

    msg = _format_spoken_summary(place, when, weather_data)
    _log(msg, player)

    if player and hasattr(player, "update_intel_weather"):
        try:
            from core import intel_feed as _feed
            snap = _feed.build_weather_snapshot(place, weather_data)
            player.update_intel_weather(snap, open_dashboard=True)
        except Exception:
            pass
    elif player and hasattr(player, "show_content"):
        try:
            card = _format_card(place, weather_data, loc_meta)
            player.show_content(f"WEATHER — {place.upper()}", card)
        except Exception:
            pass

    if session_memory and hasattr(session_memory, "set_last_search"):
        try:
            session_memory.set_last_search(
                query=f"weather in {place} {when}",
                response=msg,
            )
        except Exception:
            pass

    return msg


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player:
        try:
            player.write_log(f"PAI: {message}")
        except Exception:
            pass


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "weather_report",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Fetches real-time weather conditions and forecast. If 'city' is omitted "
        "or refers to current location ('here', 'my location'), automatically uses "
        "the device GPS / OS Location Services."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {
                "type": "STRING",
                "description": (
                    "Optional city name. Omit or leave empty to check weather at the "
                    "user's current GPS location."
                ),
            },
            "time": {
                "type": "STRING",
                "description": (
                    "Optional timeframe: 'today' (default), 'tomorrow', or 'forecast'."
                ),
            },
            "open_browser": {
                "type": "BOOLEAN",
                "description": (
                    "Set true only if the user explicitly wants to open the weather "
                    "page in their web browser."
                ),
            },
        },
        "required": [],
    },
    "handler": weather_action,
}
