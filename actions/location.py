"""Device GPS / OS Location Services action for PAI.

Retrieves live device coordinates via OS location providers (Windows WinRT
Geolocator primary, .NET GeoCoordinateWatcher secondary, macOS/Linux hooks,
with IP geolocation fallback) and reverse-geocodes them into a readable
locality, city, region, and country.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
from typing import Any

import requests

_CACHE_TTL_SECONDS = 120.0
_cache_lock = threading.Lock()
_cached_location: dict[str, Any] | None = None
_cached_at: float = 0.0

_REQUEST_HEADERS = {"User-Agent": "PAI-Assistant/1.0"}


_WINRT_GEOLOCATOR_PS = r"""
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        $netTask.Result
    }
    [Windows.Devices.Geolocation.Geolocator, Windows.Devices.Geolocation, ContentType = WindowsRuntime] | Out-Null
    [Windows.Devices.Geolocation.GeolocationAccessStatus, Windows.Devices.Geolocation, ContentType = WindowsRuntime] | Out-Null

    $access = Await ([Windows.Devices.Geolocation.Geolocator]::RequestAccessAsync()) ([Windows.Devices.Geolocation.GeolocationAccessStatus])
    if ($access -ne [Windows.Devices.Geolocation.GeolocationAccessStatus]::Allowed) {
        @{ ok = $false; error = "Windows Location Services access is $access." } | ConvertTo-Json -Compress
        exit 0
    }

    $geo = New-Object Windows.Devices.Geolocation.Geolocator
    $geo.DesiredAccuracy = [Windows.Devices.Geolocation.PositionAccuracy]::High
    $pos = Await ($geo.GetGeopositionAsync([TimeSpan]::FromMinutes(2), [TimeSpan]::FromSeconds(12))) ([Windows.Devices.Geolocation.Geoposition])
    $coord = $pos.Coordinate
    @{
        ok = $true
        latitude = [double]$coord.Point.Position.Latitude
        longitude = [double]$coord.Point.Position.Longitude
        accuracy_m = [double]$coord.Accuracy
        pos_source = "$($coord.PositionSource)"
    } | ConvertTo-Json -Compress
} catch {
    @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
}
"""

_GEOWATCHER_PS = r"""
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Device
    $watcher = New-Object System.Device.Location.GeoCoordinateWatcher([System.Device.Location.GeoPositionAccuracy]::High)
    $watcher.Start()
    $deadline = [DateTime]::UtcNow.AddSeconds(5)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($watcher.Status -eq 'Ready' -and -not $watcher.Position.Location.IsUnknown) {
            break
        }
        Start-Sleep -Milliseconds 150
    }
    $loc = $watcher.Position.Location
    $status = "$($watcher.Status)"
    $watcher.Stop()
    $watcher.Dispose()
    if (-not $loc.IsUnknown) {
        @{
            ok = $true
            latitude = [double]$loc.Latitude
            longitude = [double]$loc.Longitude
            accuracy_m = [double]$loc.HorizontalAccuracy
        } | ConvertTo-Json -Compress
    } else {
        @{ ok = $false; error = "GeoCoordinateWatcher status=$status" } | ConvertTo-Json -Compress
    }
} catch {
    @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
}
"""


def _subprocess_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _run_powershell_json(script: str, timeout: float = 16.0) -> dict[str, Any] | None:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_subprocess_flags(),
        )
    except Exception:
        return None

    stdout = (proc.stdout or "").strip()
    if not stdout:
        return None
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except Exception:
                pass
    return None


def _windows_winrt_location() -> dict[str, Any] | None:
    data = _run_powershell_json(_WINRT_GEOLOCATOR_PS, timeout=18.0)
    if not data or not data.get("ok"):
        return None
    try:
        lat = float(data["latitude"])
        lon = float(data["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    acc = data.get("accuracy_m")
    pos_src = str(data.get("pos_source") or "").strip().lower()
    source = "windows_gps_wifi"
    if pos_src:
        source = f"windows_winrt_{pos_src}"
    return {
        "latitude": lat,
        "longitude": lon,
        "accuracy_m": float(acc) if acc is not None else None,
        "source": source,
    }


def _windows_geowatcher_location() -> dict[str, Any] | None:
    data = _run_powershell_json(_GEOWATCHER_PS, timeout=9.0)
    if not data or not data.get("ok"):
        return None
    try:
        lat = float(data["latitude"])
        lon = float(data["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    acc = data.get("accuracy_m")
    return {
        "latitude": lat,
        "longitude": lon,
        "accuracy_m": float(acc) if acc is not None else None,
        "source": "windows_geowatcher",
    }


def _macos_location() -> dict[str, Any] | None:
    swift_code = (
        "import CoreLocation; import Foundation; "
        "class D: NSObject, CLLocationManagerDelegate { "
        "let m = CLLocationManager(); "
        "override init() { super.init(); m.delegate = self; "
        "if let l = m.location { "
        "print(\"{\\\"ok\\\":true,\\\"latitude\\\":\\(l.coordinate.latitude),"
        "\\\"longitude\\\":\\(l.coordinate.longitude),\\\"accuracy_m\\\":\\(l.horizontalAccuracy)}\"); "
        "exit(0) } "
        "m.requestWhenInUseAuthorization(); m.startUpdatingLocation() } "
        "func locationManager(_ manager: CLLocationManager, didUpdateLocations locs: [CLLocation]) { "
        "if let l = locs.last { "
        "print(\"{\\\"ok\\\":true,\\\"latitude\\\":\\(l.coordinate.latitude),"
        "\\\"longitude\\\":\\(l.coordinate.longitude),\\\"accuracy_m\\\":\\(l.horizontalAccuracy)}\"); "
        "exit(0) } } "
        "func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) { exit(1) } }; "
        "_ = D(); RunLoop.main.run(until: Date(timeIntervalSinceNow: 5))"
    )
    try:
        proc = subprocess.run(
            ["swift", "-e", swift_code],
            capture_output=True,
            text=True,
            timeout=8.0,
        )
        line = (proc.stdout or "").strip().splitlines()[-1]
        data = json.loads(line)
        if data.get("ok"):
            return {
                "latitude": float(data["latitude"]),
                "longitude": float(data["longitude"]),
                "accuracy_m": float(data.get("accuracy_m", 0.0)),
                "source": "macos_corelocation",
            }
    except Exception:
        pass
    return None


def _linux_geoclue_location() -> dict[str, Any] | None:
    for binary in ("/usr/libexec/geoclue-2.0/demos/where-am-i", "where-am-i"):
        try:
            proc = subprocess.run(
                [binary, "-t", "5"],
                capture_output=True,
                text=True,
                timeout=7.0,
            )
            lat = lon = acc = None
            for line in (proc.stdout or "").splitlines():
                lower = line.lower()
                if "latitude:" in lower:
                    lat = float(line.split(":", 1)[1].strip().rstrip("°"))
                elif "longitude:" in lower:
                    lon = float(line.split(":", 1)[1].strip().rstrip("°"))
                elif "accuracy:" in lower:
                    acc_str = line.split(":", 1)[1].strip().split()[0]
                    acc = float(acc_str)
            if lat is not None and lon is not None:
                return {
                    "latitude": lat,
                    "longitude": lon,
                    "accuracy_m": acc,
                    "source": "linux_geoclue",
                }
        except Exception:
            continue
    return None


def _ip_fallback_location() -> dict[str, Any] | None:
    try:
        resp = requests.get("https://ipwho.is/", headers=_REQUEST_HEADERS, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("success", True) and "latitude" in data and "longitude" in data:
                return {
                    "latitude": float(data["latitude"]),
                    "longitude": float(data["longitude"]),
                    "accuracy_m": 5000.0,
                    "source": "ip_fallback",
                    "city": str(data.get("city") or "").strip(),
                    "locality": "",
                    "region": str(data.get("region") or "").strip(),
                    "country": str(data.get("country") or "").strip(),
                }
    except Exception:
        pass

    try:
        resp = requests.get("https://ipapi.co/json/", headers=_REQUEST_HEADERS, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if "latitude" in data and "longitude" in data and not data.get("error"):
                return {
                    "latitude": float(data["latitude"]),
                    "longitude": float(data["longitude"]),
                    "accuracy_m": 5000.0,
                    "source": "ip_fallback",
                    "city": str(data.get("city") or "").strip(),
                    "locality": "",
                    "region": str(data.get("region") or "").strip(),
                    "country": str(data.get("country_name") or "").strip(),
                }
    except Exception:
        pass

    return None


def _reverse_geocode(lat: float, lon: float) -> dict[str, str]:
    try:
        resp = requests.get(
            "https://api.bigdatacloud.net/data/reverse-geocode-client",
            params={"latitude": lat, "longitude": lon, "localityLanguage": "en"},
            headers=_REQUEST_HEADERS,
            timeout=5,
        )
        if resp.status_code == 200:
            data = resp.json()
            city = str(data.get("city") or "").strip()
            locality = str(data.get("locality") or "").strip()
            region = str(data.get("principalSubdivision") or "").strip()
            country = str(data.get("countryName") or "").strip()
            if city or locality or region or country:
                return {
                    "city": city,
                    "locality": locality,
                    "region": region,
                    "country": country,
                }
    except Exception:
        pass

    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"format": "jsonv2", "lat": lat, "lon": lon, "accept-language": "en"},
            headers=_REQUEST_HEADERS,
            timeout=5,
        )
        if resp.status_code == 200:
            addr = resp.json().get("address", {}) or {}
            locality = str(
                addr.get("suburb")
                or addr.get("neighbourhood")
                or addr.get("town")
                or addr.get("village")
                or ""
            ).strip()
            city = str(
                addr.get("city")
                or addr.get("town")
                or addr.get("state_district")
                or addr.get("county")
                or ""
            ).strip()
            region = str(addr.get("state") or "").strip()
            country = str(addr.get("country") or "").strip()
            return {
                "city": city,
                "locality": locality,
                "region": region,
                "country": country,
            }
    except Exception:
        pass

    return {"city": "", "locality": "", "region": "", "country": ""}


def _format_display_name(locality: str, city: str, region: str, country: str) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    for raw in (locality, city, region, country):
        val = (raw or "").strip()
        if not val:
            continue
        key = val.casefold()
        if key not in seen:
            seen.add(key)
            parts.append(val)
    return ", ".join(parts)


def get_current_location(fresh: bool = False) -> dict[str, Any]:
    """Fetch device GPS/Wi-Fi location with OS providers and IP fallback.

    Args:
        fresh: Bypass the short 120-second location cache when True.

    Returns:
        Dictionary with keys: ok, latitude, longitude, accuracy_m, source,
        city, locality, region, country, display_name, error.
    """
    global _cached_location, _cached_at

    if not fresh:
        with _cache_lock:
            if (
                _cached_location is not None
                and _cached_location.get("ok")
                and (time.monotonic() - _cached_at) < _CACHE_TTL_SECONDS
            ):
                return dict(_cached_location)

    raw: dict[str, Any] | None = None
    if sys.platform == "win32":
        raw = _windows_winrt_location() or _windows_geowatcher_location()
    elif sys.platform == "darwin":
        raw = _macos_location()
    elif sys.platform.startswith("linux"):
        raw = _linux_geoclue_location()

    if raw is None:
        raw = _ip_fallback_location()

    if raw is None:
        return {
            "ok": False,
            "latitude": None,
            "longitude": None,
            "accuracy_m": None,
            "source": "",
            "city": "",
            "locality": "",
            "region": "",
            "country": "",
            "display_name": "",
            "error": (
                "Could not read device GPS or network location. "
                "Please ensure Windows Location Services and internet access are enabled."
            ),
        }

    lat = float(raw["latitude"])
    lon = float(raw["longitude"])
    geo = _reverse_geocode(lat, lon)

    city = geo.get("city") or str(raw.get("city") or "").strip()
    locality = geo.get("locality") or str(raw.get("locality") or "").strip()
    region = geo.get("region") or str(raw.get("region") or "").strip()
    country = geo.get("country") or str(raw.get("country") or "").strip()

    display_name = _format_display_name(locality, city, region, country)
    if not display_name:
        display_name = f"{lat:.4f}, {lon:.4f}"

    result: dict[str, Any] = {
        "ok": True,
        "latitude": lat,
        "longitude": lon,
        "accuracy_m": raw.get("accuracy_m"),
        "source": str(raw.get("source") or "unknown"),
        "city": city,
        "locality": locality,
        "region": region,
        "country": country,
        "display_name": display_name,
        "error": "",
    }

    with _cache_lock:
        _cached_location = dict(result)
        _cached_at = time.monotonic()

    return result


def location_action(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    """Action handler returning the user's current GPS/OS location."""
    fresh = bool((parameters or {}).get("fresh", False))
    loc = get_current_location(fresh=fresh)

    if not loc["ok"]:
        msg = f"Sir, I couldn't determine your current location: {loc['error']}"
        _log(msg, player)
        return msg

    place = loc["display_name"]
    lat = loc["latitude"]
    lon = loc["longitude"]
    acc = loc["accuracy_m"]
    src = loc["source"]

    acc_text = f" (~{int(round(acc))} m accuracy)" if acc is not None else ""
    msg = (
        f"Your current location is {place} "
        f"(latitude {lat:.5f}, longitude {lon:.5f}{acc_text}, source: {src})."
    )
    _log(msg, player)

    if player and hasattr(player, "show_content"):
        try:
            detail_lines = [
                f"Place:       {place}",
                f"Locality:    {loc['locality'] or '-'}",
                f"City:        {loc['city'] or '-'}",
                f"Region:      {loc['region'] or '-'}",
                f"Country:     {loc['country'] or '-'}",
                f"Coordinates: {lat:.5f}, {lon:.5f}",
                f"Accuracy:    {int(round(acc))} m" if acc is not None else "Accuracy:    -",
                f"Source:      {src}",
            ]
            player.show_content("CURRENT LOCATION (GPS)", "\n".join(detail_lines))
        except Exception:
            pass

    if session_memory and hasattr(session_memory, "set_last_search"):
        try:
            session_memory.set_last_search(query="current gps location", response=msg)
        except Exception:
            pass

    return msg


def _log(message: str, player=None) -> None:
    print(f"[Location] {message}")
    if player:
        try:
            player.write_log(f"PAI: {message}")
        except Exception:
            pass


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "get_location",
    "version": "1.0.0",
    "security_tier": "normal",
    "description": (
        "Gets the user's current real-time geographic location using device "
        "GPS / OS Location Services (with Wi-Fi and IP fallback) and returns "
        "the place name, city, region, country, and coordinates."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "fresh": {
                "type": "BOOLEAN",
                "description": (
                    "Set true to bypass the short location cache and query GPS again."
                ),
            }
        },
        "required": [],
    },
    "handler": location_action,
}
