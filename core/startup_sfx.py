"""Synthesized Stark Arc-Reactor startup chime played once when PAI starts work."""
from __future__ import annotations

import threading
from typing import Callable

import numpy as np

_SAMPLE_RATE = 24000
_CACHED_WAVE: np.ndarray | None = None
_LOCK = threading.Lock()


def _build_startup_wave() -> np.ndarray:
    global _CACHED_WAVE
    if _CACHED_WAVE is not None:
        return _CACHED_WAVE

    sr = _SAMPLE_RATE
    dur = 0.88
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    # 1. Warm sub-core power-up swell (92 Hz -> 184 Hz)
    f_sub = 92.0 + 92.0 * np.clip(t / 0.24, 0.0, 1.0)
    phase_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
    env_sub = (np.maximum(0.0, np.sin(np.pi * np.clip(t / 0.28, 0.0, 1.0))) ** 1.4) * np.exp(-np.maximum(0.0, t - 0.14) * 5.2)
    sub = (0.38 * np.sin(phase_sub) + 0.16 * np.sin(2.0 * phase_sub)) * env_sub

    # 2. Luminous Stark harmonic lock chord (starts smoothly at ~0.12s)
    t_ch = np.maximum(0.0, t - 0.12)
    gate = np.where(t >= 0.12, 1.0 - np.exp(-t_ch * 45.0), 0.0)
    decay = np.exp(-t_ch * 4.4)
    chord = gate * decay * (
        0.26 * np.sin(2.0 * np.pi * 440.0 * t_ch)
        + 0.22 * np.sin(2.0 * np.pi * 659.25 * t_ch)
        + 0.20 * np.sin(2.0 * np.pi * 880.0 * t_ch)
        + 0.14 * np.sin(2.0 * np.pi * 1108.73 * t_ch)
        + 0.08 * np.sin(2.0 * np.pi * 1760.0 * t_ch) * np.exp(-t_ch * 7.5)
    )

    # Gentle stereo shimmer offset across L/R
    left = sub + chord
    right = sub + chord * (1.0 - 0.06 * np.sin(2.0 * np.pi * 6.0 * t))
    stereo = np.stack([left, right], axis=1)

    # Smooth fade-out tail & conservative gain
    fade_n = int(sr * 0.08)
    stereo[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]
    peak = float(np.max(np.abs(stereo))) or 1.0
    stereo = (stereo / peak * 0.36).astype(np.float32)

    _CACHED_WAVE = stereo
    return stereo


def play_startup_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the startup chime asynchronously on a daemon thread (never throws)."""

    def _worker() -> None:
        with _LOCK:
            try:
                import sounddevice as sd

                wave = _build_startup_wave()
                dev = output_device_idx_fn() if output_device_idx_fn else None

                def _try_play(d) -> bool:
                    try:
                        with sd.OutputStream(
                            samplerate=_SAMPLE_RATE,
                            channels=2,
                            dtype="float32",
                            device=d,
                        ) as st:
                            st.write(wave)
                        return True
                    except Exception:
                        return False

                if not _try_play(dev) and dev is not None:
                    _try_play(None)
            except Exception as e:
                print(f"[StartupSFX] Note: {e}")

    threading.Thread(target=_worker, daemon=True, name="PAIStartupSFX").start()
