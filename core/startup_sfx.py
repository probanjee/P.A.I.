"""Task and application-launch sound effects for PAI."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable
import wave

import numpy as np

_SYNTH_SAMPLE_RATE = 24000
_SOUND_DIR = Path(__file__).resolve().parent.parent / "sound"
_SOUND_PATH = _SOUND_DIR / "task_sfx.wav"
_OPEN_APP_SOUND_PATH = _SOUND_DIR / "open_app_sfx.wav"
_WAKE_SOUND_PATH = _SOUND_DIR / "wake_sfx.wav"
_FACE_SCAN_SOUND_PATH = _SOUND_DIR / "face_scan_sfx.wav"
_DEV_MODE_SOUND_PATH = _SOUND_DIR / "dev_mode_sfx.wav"
_DEV_MODE_OFF_SOUND_PATH = _SOUND_DIR / "dev_mode_off_sfx.wav"
_CACHE: dict[Path, tuple[np.ndarray, int]] = {}
_LOCK = threading.Lock()
_SCAN_LOCK = threading.Lock()
_ACTIVE_SCAN_STOP: threading.Event | None = None


def _build_synth_wave() -> tuple[np.ndarray, int]:
    sr = _SYNTH_SAMPLE_RATE
    dur = 0.44
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    f_sub = 130.0 - 42.0 * np.clip(t / 0.08, 0.0, 1.0)
    ph_sub = 2.0 * np.pi * np.cumsum(f_sub) / sr
    env_sub = (np.maximum(0.0, np.sin(np.pi * np.clip(t / 0.09, 0.0, 1.0))) ** 1.2) * np.exp(-t * 14.0)
    sub = 0.42 * np.sin(ph_sub) * env_sub

    env_1 = (1.0 - np.exp(-t * 180.0)) * np.exp(-t * 9.5)
    t2 = np.maximum(0.0, t - 0.055)
    gate_2 = np.where(t >= 0.055, 1.0 - np.exp(-t2 * 160.0), 0.0)
    env_2 = gate_2 * np.exp(-t2 * 7.8)

    tone_1 = env_1 * (0.34 * np.sin(2.0 * np.pi * 587.33 * t) + 0.14 * np.sin(2.0 * np.pi * 1174.66 * t))
    tone_2 = env_2 * (
        0.36 * np.sin(2.0 * np.pi * 880.0 * t2)
        + 0.24 * np.sin(2.0 * np.pi * 1174.66 * t2)
        + 0.10 * np.sin(2.0 * np.pi * 1760.0 * t2)
    )
    stereo = np.stack([sub + tone_1 + tone_2, sub + tone_1 + tone_2], axis=1)
    peak = float(np.max(np.abs(stereo))) or 1.0
    return (stereo / peak * 0.34).astype(np.float32), sr


def _load_wav_cached(sound_path: Path) -> tuple[np.ndarray, int]:
    cached = _CACHE.get(sound_path)
    if cached is not None:
        return cached

    if sound_path.is_file():
        try:
            with wave.open(str(sound_path), "rb") as wf:
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                sr = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
            if sw == 2:
                arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            elif sw == 4:
                arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
            else:
                arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            arr = arr.reshape(-1, ch)
            if ch == 1:
                arr = np.repeat(arr, 2, axis=1)
            elif ch > 2:
                arr = arr[:, :2]
            arr = np.clip(arr, -1.0, 1.0).astype(np.float32)
            _CACHE[sound_path] = (arr, int(sr))
            return _CACHE[sound_path]
        except Exception as e:
            print(f"[SFX] Failed to read {sound_path}: {e}")

    fallback = _build_synth_wave()
    _CACHE[sound_path] = fallback
    return fallback


def _load_task_wave() -> tuple[np.ndarray, int]:
    return _load_wav_cached(_SOUND_PATH)


def _load_open_app_wave() -> tuple[np.ndarray, int]:
    return _load_wav_cached(_OPEN_APP_SOUND_PATH)


def _load_wake_wave() -> tuple[np.ndarray, int]:
    return _load_wav_cached(_WAKE_SOUND_PATH)


def _build_task_wave() -> np.ndarray:
    arr, _ = _load_task_wave()
    return arr


def _play_wav_async(
    sound_path: Path,
    output_device_idx_fn: Callable[[], int | None] | None = None,
    thread_name: str = "PAISFX",
) -> None:
    def _worker() -> None:
        with _LOCK:
            try:
                import sounddevice as sd

                arr, sr = _load_wav_cached(sound_path)
                dev = output_device_idx_fn() if output_device_idx_fn else None

                def _try_play(d) -> bool:
                    try:
                        with sd.OutputStream(
                            samplerate=sr,
                            channels=arr.shape[1],
                            dtype="float32",
                            device=d,
                        ) as st:
                            st.write(arr)
                        return True
                    except Exception:
                        return False

                if not _try_play(dev) and dev is not None:
                    _try_play(None)
            except Exception as e:
                print(f"[SFX] Note: {e}")

    threading.Thread(target=_worker, daemon=True, name=thread_name).start()


def play_task_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the general user-task engagement sound effect."""
    _play_wav_async(_SOUND_PATH, output_device_idx_fn, thread_name="PAITaskSFX")


def play_open_app_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the application-launch sound effect when PAI opens an app."""
    _play_wav_async(_OPEN_APP_SOUND_PATH, output_device_idx_fn, thread_name="PAIOpenAppSFX")


def play_wake_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the wakeup sound effect when PAI wakes up."""
    _play_wav_async(_WAKE_SOUND_PATH, output_device_idx_fn, thread_name="PAIWakeSFX")


def play_dev_mode_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the Cybernetic Crimson Dev Mode activation sound effect."""
    _play_wav_async(_DEV_MODE_SOUND_PATH, output_device_idx_fn, thread_name="PAIDevModeSFX")


def play_dev_mode_off_sfx(output_device_idx_fn: Callable[[], int | None] | None = None) -> None:
    """Play the sound effect when Dev Mode deactivates back to standard HUD."""
    _play_wav_async(_DEV_MODE_OFF_SOUND_PATH, output_device_idx_fn, thread_name="PAIDevModeOffSFX")


def start_face_scan_sfx(
    output_device_idx_fn: Callable[[], int | None] | None = None,
    pause_s: float = 0.22,
) -> Callable[[], None]:
    """Continuously pulse the 3D face scan sound effect until stop() is called."""
    global _ACTIVE_SCAN_STOP
    stop_ev = threading.Event()
    with _SCAN_LOCK:
        if _ACTIVE_SCAN_STOP is not None:
            _ACTIVE_SCAN_STOP.set()
        _ACTIVE_SCAN_STOP = stop_ev

    def _worker() -> None:
        try:
            import sounddevice as sd

            arr, sr = _load_wav_cached(_FACE_SCAN_SOUND_PATH)
            chunk = max(1, int(sr * 0.04))  # 40ms responsive slice
            dev = output_device_idx_fn() if output_device_idx_fn else None

            def _open_stream(d):
                return sd.OutputStream(
                    samplerate=sr,
                    channels=arr.shape[1],
                    dtype="float32",
                    device=d,
                )

            try:
                stream = _open_stream(dev)
            except Exception:
                if dev is not None:
                    stream = _open_stream(None)
                else:
                    raise

            with stream:
                while not stop_ev.is_set():
                    for start in range(0, len(arr), chunk):
                        if stop_ev.is_set():
                            break
                        stream.write(arr[start : start + chunk])
                    if stop_ev.is_set():
                        break
                    if pause_s > 0:
                        stop_ev.wait(pause_s)
        except Exception as e:
            print(f"[SFX] Face scan SFX note: {e}")

    threading.Thread(target=_worker, daemon=True, name="PAIFaceScanSFX").start()

    def _stop() -> None:
        stop_ev.set()

    return _stop


# Compatibility aliases
_build_startup_wave = _build_task_wave
play_startup_sfx = play_task_sfx
