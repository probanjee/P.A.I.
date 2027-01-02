"""Thread-safe rolling latency telemetry for P.A.I. voice, offline, and side calls."""
from __future__ import annotations

from collections import deque
import threading
import time
from typing import Any


class LatencyTracker:
    """Tracks recent latency samples (in milliseconds) per execution path."""

    def __init__(self, window: int = 32):
        self._lock = threading.Lock()
        self._samples: dict[str, deque[float]] = {}
        self._last: dict[str, float] = {}
        self._baselines: dict[str, float] = {
            "side_call_ms": 5266.9,
            "offline_ttfa_ms": 4470.0,
            "fast_path_ms": 1800.0,
            "discovery_ms": 1355.3,
        }
        self._window = max(4, int(window))

    def record(self, key: str, ms: float) -> None:
        if ms < 0:
            return
        val = float(ms)
        with self._lock:
            buf = self._samples.get(key)
            if buf is None:
                buf = deque(maxlen=self._window)
                self._samples[key] = buf
            buf.append(val)
            self._last[key] = val

    def last(self, key: str) -> float | None:
        with self._lock:
            return self._last.get(key)

    def avg(self, key: str) -> float | None:
        with self._lock:
            buf = self._samples.get(key)
            if not buf:
                return None
            return sum(buf) / len(buf)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            out: dict[str, Any] = {}
            for k, buf in self._samples.items():
                if not buf:
                    continue
                avg_v = sum(buf) / len(buf)
                last_v = self._last.get(k, avg_v)
                base_v = self._baselines.get(k)
                gain = ((base_v - avg_v) / base_v * 100.0) if (base_v and base_v > 0) else None
                out[k] = {
                    "last_ms": round(last_v, 1),
                    "avg_ms": round(avg_v, 1),
                    "count": len(buf),
                    "baseline_ms": base_v,
                    "reduction_pct": round(gain, 1) if gain is not None else None,
                }
            return out

    def badge_text(self) -> str:
        with self._lock:
            live = self._last.get("live_ttfa_ms")
            off = self._last.get("offline_ttfa_ms")
            fast = self._last.get("fast_path_ms")
            parts = []
            if fast is not None:
                parts.append(f"FAST {fast:.0f}ms")
            if live is not None:
                parts.append(f"LIVE {live:.0f}ms")
            elif off is not None:
                parts.append(f"LOCAL {off:.0f}ms")
            return " | ".join(parts)


_GLOBAL_TRACKER = LatencyTracker()


def get_latency_tracker() -> LatencyTracker:
    return _GLOBAL_TRACKER


class timed:
    """Context manager recording elapsed wall-clock ms into LatencyTracker."""

    def __init__(self, key: str, tracker: LatencyTracker | None = None):
        self.key = key
        self.tracker = tracker or _GLOBAL_TRACKER
        self._t0 = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "timed":
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, *args) -> None:
        self.elapsed_ms = (time.perf_counter() - self._t0) * 1000.0
        self.tracker.record(self.key, self.elapsed_ms)
