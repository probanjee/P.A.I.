"""Tests verifying P.A.I. starts awake (not SLEEPING) and hears voice wakes reliably."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

import numpy as np

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import ollama_offline
from core import wake_word
from core.wake_word import (
    SAMPLE_RATE,
    WakeWordDetector,
    is_explicit_shutdown_phrase,
    is_standby_phrase,
    match_wake_phrase,
)


def _synth_wav_int16(phrase: str, rate: int = 0) -> np.ndarray:
    """Synthesize real Windows PCM16 speech via System.Speech (only on win32)."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wpath = tf.name
    ps_tts = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.Rate = {int(rate)}; "
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
        "16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono); "
        f"$s.SetOutputToWaveFile('{wpath}', $fmt); "
        f"$s.Speak('{phrase}'); "
        "$s.SetOutputToNull(); $s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_tts], check=True)
    try:
        with wave.open(wpath, "rb") as wf:
            return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).copy()
    finally:
        try:
            Path(wpath).unlink()
        except Exception:
            pass


class _StopRunLoop(BaseException):
    pass


class _DummyUI:
    def __init__(self):
        self.muted = False
        self.states: list[str] = []
        self.logs: list[str] = []
        self.levels: list[float] = []
        self.emotions: list[tuple] = []
        self.security_calls: list[tuple] = []
        self._ready = True
        self.on_push_to_talk = None
        self.ptt_hold = None
        self.on_text_command = None
        self.on_remote_clicked = None
        self.on_interrupt = None
        self.on_voice_change = None
        self.on_audio_device_change = None
        self.on_wake_toggle = None
        self.on_wake_manual = None
        self.on_wake_install = None
        self.get_wake_state = None
        self.on_security_retry = None
        self.on_security_enroll_face = None
        self.on_security_enroll_voice = None
        self.on_security_options_changed = None
        self.on_security_delete_user = None
        self.on_security_clear_creator = None
        self.on_security_save_profile = None
        self.get_plugins = None
        self.get_plugin_settings = None
        self.request_say = None
        self.on_intel_play_item = None
        self.on_intel_play_clip = None
        self.on_intel_stop = None
        self.on_intel_refresh = None
        self.root = type("_R", (), {"mainloop": lambda s: None})()

    def set_state(self, state: str):
        self.states.append(state)

    def write_log(self, msg: str):
        self.logs.append(msg)

    def set_audio_level(self, lvl: float):
        self.levels.append(float(lvl))

    def set_emotion(self, emo: str, intensity: float = 0.85, reason: str = ""):
        self.emotions.append((emo, intensity, reason))

    def set_security_state(self, *args, **kwargs):
        self.security_calls.append((args, kwargs))

    def apply_accent_color(self, *_):
        pass

    def show_biometric_card(self, *_args, **_kwargs):
        pass

    def set_audio_metrics(self, *_):
        pass

    def notify_phone_connected(self):
        pass

    def show_confirm(self, *args, **kwargs):
        pass

    def __getattr__(self, _name: str):
        return lambda *args, **kwargs: None


class TestWakeWordRulesAndVoice(unittest.TestCase):
    def test_match_wake_phrase_classification(self):
        self.assertEqual(match_wake_phrase("hey pai", grammar="creator", conf=0.90), "creator")
        self.assertEqual(match_wake_phrase("um hey pai", grammar="creator_wrap", conf=0.80), "creator")
        self.assertIsNone(match_wake_phrase("okay hey pi sir", grammar="creator_wrap", conf=0.62))
        self.assertEqual(match_wake_phrase("hey prosenjit", grammar="normal", conf=0.92), "normal")
        self.assertEqual(match_wake_phrase("hey prosenjit please", grammar="normal_wrap", conf=0.85), "normal")
        self.assertIsNone(match_wake_phrase("okay everyone lets go", grammar="ignore", conf=0.95))

    def test_is_standby_phrase_matches_commands_and_rejects_noise(self):
        for cmd in (
            "Go standby",
            "go standby.",
            "go to standby",
            "Hey PAI, go standby",
            "PAI go standby please",
            "Prosenjit go to standby now",
            "standby now",
            "enter dormant mode",
            "go dormant",
            "go to sleep",
            "pause interaction",
            "stop interaction",
            "stop listening",
        ):
            self.assertTrue(is_standby_phrase(cmd), f"Expected standby match for {cmd!r}")
        for non_cmd in (
            "What is standby mode on Windows?",
            "Hello PAI",
            "Stand by me",
            "Hey PAI wake up",
            "when does my laptop go to standby",
            "pause the video please",
        ):
            self.assertFalse(is_standby_phrase(non_cmd), f"Unexpected standby match for {non_cmd!r}")

    def test_is_explicit_shutdown_phrase_blocks_standby_and_allows_explicit_exit(self):
        for s_cmd in (
            "Go standby",
            "pause interaction",
            "stop interaction",
            "stop listening",
            "go to sleep",
            "enter dormant mode",
            "close app to sleep",
            "",
        ):
            self.assertFalse(is_explicit_shutdown_phrase(s_cmd), f"Should NOT shutdown on {s_cmd!r}")
        for x_cmd in ("shut down PAI", "shutdown now", "exit the app", "quit PAI", "close the application"):
            self.assertTrue(is_explicit_shutdown_phrase(x_cmd), f"Should allow explicit shutdown on {x_cmd!r}")

    @unittest.skipUnless(sys.platform == "win32" and wake_word._sapi_available(), "Windows SAPI required")
    def test_detector_hears_quiet_fast_wrapped_and_resampled_wake_speech(self):
        rng = np.random.default_rng(7)
        worker = wake_word._SapiPhraseWorker()
        self.assertTrue(worker.start())
        try:
            cases = [
                ("Hey PAI", 0, 0.12, 0.0015, "creator"),
                ("Hey PAI", 2, 0.25, 0.0020, "creator"),
                ("um Hey PAI", 0, 0.30, 0.0020, "creator"),
                ("Hey PAI please", 0, 0.30, 0.0020, "creator"),
                ("Hey Prosenjit", 0, 0.14, 0.0015, "normal"),
                ("Hey Prasenjit", 0, 0.30, 0.0020, "normal"),
                ("what time is it", 0, 1.00, 0.0020, None),
                ("okay everyone lets go", 0, 1.00, 0.0020, None),
                ("okay I think so", 0, 1.00, 0.0020, None),
            ]
            for phrase, rate, scale, noise, expected in cases:
                pcm = _synth_wav_int16(phrase, rate=rate)
                pad = np.zeros(int(SAMPLE_RATE * 0.7), dtype=np.int16)
                full = np.concatenate([pad, pcm, pad]).astype(np.float32) * scale
                if noise > 0:
                    full = full + rng.normal(0.0, noise * 32768.0, size=full.shape)
                full_i16 = np.clip(full, -32767, 32767).astype(np.int16)

                events: list[dict] = []
                det = WakeWordDetector(on_wake_event=events.append, logger=lambda _m: None)
                det._sapi = worker
                for i in range(0, len(full_i16), 256):
                    det.process_pcm_sync(full_i16[i : i + 256])
                got = events[0]["role"] if events else None
                self.assertEqual(got, expected, f"Failed for phrase={phrase!r} rate={rate} scale={scale}")

            # Verify non-16kHz feed() resamples and fires creator wake via live queue
            pcm_16k = _synth_wav_int16("Hey PAI", rate=0)
            pad_16k = np.zeros(int(SAMPLE_RATE * 0.7), dtype=np.int16)
            full_16k = np.concatenate([pad_16k, pcm_16k, pad_16k]).astype(np.float32)
            # Upsample cleanly to 48kHz (3x)
            xp = np.linspace(0.0, 1.0, num=full_16k.size, endpoint=False)
            xq = np.linspace(0.0, 1.0, num=full_16k.size * 3, endpoint=False)
            full_48k = np.clip(np.interp(xq, xp, full_16k) * 0.25, -32767, 32767).astype(np.int16)

            live_events: list[dict] = []
            det_live = WakeWordDetector(on_wake_event=live_events.append, logger=lambda _m: None)
            self.assertTrue(det_live.start())
            try:
                for i in range(0, len(full_48k), 3072):
                    det_live.feed(full_48k[i : i + 3072], sr=48000)
                for _ in range(40):
                    if live_events:
                        break
                    time.sleep(0.1)
            finally:
                det_live.stop()
            self.assertEqual(len(live_events), 1)
            self.assertEqual(live_events[0]["role"], "creator")
        finally:
            worker.stop()


class TestPaiStartupAwakeAndOfflineState(unittest.TestCase):
    def setUp(self):
        import main
        self._orig_bio_worker = main.PaiLive._voice_bio_worker
        main.PaiLive._voice_bio_worker = lambda _self: None

    def tearDown(self):
        import main
        main.PaiLive._voice_bio_worker = self._orig_bio_worker

    def test_startup_connect_wakes_and_reconnects_preserve_state(self):
        import main

        ui = _DummyUI()
        with patch("core.biometrics.has_any_profile", return_value=False):
            pai = main.PaiLive(ui)
            pai._security.mode = "creator"
            pai._security.face_verified = True

        self.assertTrue(pai._initial_boot_pending)
        self.assertFalse(pai._awake)

        observed_awake_at_connect: list[tuple[bool, list[str]]] = []
        connect_calls = 0

        class _FakeSession:
            async def send_client_content(self, *args, **kwargs):
                return None

            async def send_realtime_input(self, *args, **kwargs):
                return None

        @asynccontextmanager
        async def _fake_connect(*args, **kwargs):
            nonlocal connect_calls
            connect_calls += 1
            if connect_calls >= 4:
                raise KeyboardInterrupt()
            yield _FakeSession()

        class _FakeLive:
            def connect(self, *args, **kwargs):
                return _fake_connect(*args, **kwargs)

        class _FakeAio:
            live = _FakeLive()

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                self.aio = _FakeAio()

        async def _park_forever():
            await asyncio.sleep(60.0)

        async def _driver():
            await asyncio.sleep(0.05)
            observed_awake_at_connect.append((pai._awake, list(ui.states)))
            if connect_calls == 1:
                # Simulate losing connection without a resumption handle while awake
                pai.request_reconnect(keep_context=False, reason="blip1")
                await asyncio.sleep(60.0)
            elif connect_calls == 2:
                # Reconnected awake; now put P.A.I. to sleep and reconnect once more
                pai.sleep("no speech for 2 minutes")
                pai.request_reconnect(keep_context=False, reason="blip2")
                await asyncio.sleep(60.0)
            else:
                pai.request_reconnect(keep_context=False, reason="done")
                await asyncio.sleep(60.0)

        pai._send_realtime = _driver
        pai._stream_live_screen = _park_forever
        pai._listen_audio = _park_forever
        pai._receive_audio = _park_forever
        pai._play_audio = _park_forever
        pai._run_system_monitor = _park_forever
        pai._run_background_monitor = _park_forever
        pai._run_proactive_mode = _park_forever
        pai._run_autonomous_mind = _park_forever
        pai._run_sleep_watch = _park_forever
        pai._relay_phone_audio = _park_forever
        pai._ensure_wake_detector = lambda: True

        async def _noop_sleep(_delay):
            return None

        pai._run_standby_wake_wait = _noop_sleep

        with patch.object(main.genai, "Client", _FakeClient), \
             patch.object(main, "get_brief_enabled", return_value=False), \
             patch.object(main, "_get_api_key", return_value="dummy-key-1234567890"), \
             patch.object(main.audio_devices, "prefetch", lambda: None), \
             patch.dict("sys.modules", {"dashboard.server": None}), \
             patch("memory.config_manager.is_configured", return_value=True):
            with self.assertRaises(KeyboardInterrupt):
                asyncio.run(pai.run())

        self.assertEqual(len(observed_awake_at_connect), 3)
        # 1st boot: MUST start awake & LISTENING (not SLEEPING)
        self.assertTrue(observed_awake_at_connect[0][0])
        self.assertEqual(observed_awake_at_connect[0][1][-1], "LISTENING")
        # 2nd connect after non-resumed blip while awake: MUST stay awake
        self.assertTrue(observed_awake_at_connect[1][0])
        self.assertEqual(observed_awake_at_connect[1][1][-1], "LISTENING")
        # 3rd connect after explicit sleep(): MUST stay asleep
        self.assertFalse(observed_awake_at_connect[2][0])
        self.assertEqual(observed_awake_at_connect[2][1][-1], "SLEEPING")

        # Voice wake while asleep restores _awake and LISTENING and clears _interrupted
        pai._interrupted = True
        pai._on_wake_event({"role": "creator", "phrase": "Hey PAI"})
        self.assertTrue(pai._awake)
        self.assertFalse(pai._interrupted)
        self.assertEqual(ui.states[-1], "LISTENING")

    def test_go_standby_command_across_text_tool_and_offline(self):
        import main

        ui = _DummyUI()
        with patch("core.biometrics.has_any_profile", return_value=False):
            pai = main.PaiLive(ui)
            pai._security.mode = "creator"
            pai._security.face_verified = True

        pai._ensure_wake_detector = lambda: True

        # 1. Text command "Go standby" while awake
        pai._awake = True
        ui.set_state("LISTENING")
        pai._on_text_command("Go standby")
        self.assertFalse(pai._awake)
        self.assertEqual(ui.states[-1], "SLEEPING")
        self.assertTrue(any("Go standby" in lg for lg in ui.logs))

        # Wake back up clears _interrupted
        pai._on_wake_event({"role": "creator", "phrase": "Hey PAI"})
        self.assertTrue(pai._awake)
        self.assertFalse(pai._interrupted)
        self.assertEqual(ui.states[-1], "LISTENING")

        # 2. Offline / synchronous tool call 'go_standby'
        res = pai._execute_tool_sync("go_standby", {})
        self.assertIn("standby", res.lower())
        self.assertFalse(pai._awake)
        self.assertEqual(ui.states[-1], "SLEEPING")

        # 3. OfflineEngine.handle_user_text('Go standby') invokes standby without LLM call
        pai._on_wake_event({"role": "creator", "phrase": "Hey PAI"})
        self.assertTrue(pai._awake)
        pai._offline_engine._active = True
        with patch.object(pai._offline_engine, "chat", side_effect=AssertionError("Should not call LLM")):
            pai._offline_engine.handle_user_text("Go standby")
        self.assertFalse(pai._awake)
        self.assertEqual(ui.states[-1], "SLEEPING")

    def test_shutdown_pai_tool_reroutes_standby_to_sleep_without_exit(self):
        import os as _os
        import main

        ui = _DummyUI()
        with patch("core.biometrics.has_any_profile", return_value=False):
            pai = main.PaiLive(ui)
            pai._security.mode = "creator"
            pai._security.face_verified = True
        pai._ensure_wake_detector = lambda: True

        async def _call_tool(name: str, args: dict):
            fc = type("_FC", (), {"id": "1", "name": name, "args": args})()
            return await pai._execute_tool(fc)

        for phrase in ("Go standby", "pause interaction", "stop listening", "go to sleep", ""):
            pai._awake = True
            pai._live_in_buf_text = phrase
            pai._last_user_text = phrase
            ui.set_state("LISTENING")
            with patch.object(_os, "_exit", side_effect=AssertionError("Must not exit on standby")):
                resp = asyncio.run(_call_tool("shutdown_pai", {}))
            self.assertFalse(pai._awake, f"Expected dormant SLEEPING for phrase={phrase!r}")
            self.assertEqual(ui.states[-1], "SLEEPING")
            self.assertIn("dormant", resp.response["result"].lower())

    def test_live_screen_streaming_sends_video_blobs_and_pauses_in_standby(self):
        from actions import screen_processor as sp
        import main

        ui = _DummyUI()
        with patch("core.biometrics.has_any_profile", return_value=False):
            pai = main.PaiLive(ui)
            pai._security.mode = "creator"
            pai._security.face_verified = True
        pai._ensure_wake_detector = lambda: True

        sent_calls: list[dict] = []

        class _MockSession:
            async def send_realtime_input(self, **kwargs):
                sent_calls.append(kwargs)
                if len(sent_calls) >= 2:
                    raise asyncio.CancelledError()

        pai.session = _MockSession()
        pai.out_queue = asyncio.Queue(maxsize=20)
        pai._awake = True

        # Verify _send_realtime routes video blobs and audio blobs properly
        pai.out_queue.put_nowait({"kind": "video", "data": b"jpegbytes", "mime_type": "image/jpeg"})
        pai.out_queue.put_nowait({"data": b"pcmbytes", "mime_type": "audio/pcm"})
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(pai._send_realtime())
        self.assertEqual(len(sent_calls), 2)
        self.assertIsNotNone(sent_calls[0].get("video"))
        self.assertEqual(sent_calls[0]["video"].data, b"jpegbytes")
        self.assertEqual(sent_calls[0]["video"].mime_type, "image/jpeg")
        self.assertIsNotNone(sent_calls[1].get("audio"))

        # Verify live screen capture avoids slow PNG snapshots & returns compressed JPEG + thumb
        fake_shot = type("_Shot", (), {"size": (160, 90), "rgb": b"\x80\x90\xa0" * (160 * 90)})()
        with patch.object(sp, "_grab_primary_monitor", return_value=fake_shot):
            jpg, mime, thumb = sp.capture_screen_live_frame()
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(jpg.startswith(b"\xff\xd8"))
        self.assertEqual(len(thumb), 48 * 27)

        # Verify screen_process reads live screen feed without pending screenshot snapshot
        pai.out_queue = asyncio.Queue(maxsize=20)
        pai._last_live_frame_ts = time.monotonic()
        with patch.object(sp, "_grab_primary_monitor", return_value=fake_shot):
            fc = type("_FC", (), {"id": "2", "name": "screen_process", "args": {"angle": "screen", "text": "What do you see?"}})()
            resp = asyncio.run(pai._execute_tool(fc))
        self.assertIn("LIVE_SCREEN_ACTIVE", resp.response["result"])
        self.assertIsNone(pai._pending_vision)

        # Standby pauses live screen stream cleanly
        pai._enter_standby("standby command ('Go standby')")
        self.assertFalse(pai._awake)
        self.assertEqual(ui.states[-1], "SLEEPING")

    def test_offline_startup_wakes_and_does_not_clobber_ui_to_sleeping(self):
        import main

        ui = _DummyUI()
        with patch("core.biometrics.has_any_profile", return_value=False):
            pai = main.PaiLive(ui)
            pai._security.mode = "creator"
            pai._security.face_verified = True

        pai._ensure_wake_detector = lambda: True

        @asynccontextmanager
        async def _offline_connect(*args, **kwargs):
            raise TimeoutError("offline network test")
            yield None

        class _FakeLive:
            def connect(self, *args, **kwargs):
                return _offline_connect(*args, **kwargs)

        class _FakeAio:
            live = _FakeLive()

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                self.aio = _FakeAio()

        def _fake_ol_start():
            pai._offline_engine._active = True
            return True, "llama3:8b"

        pai._offline_engine.start = _fake_ol_start

        async def _stop_after_wait(_delay):
            raise _StopRunLoop()

        pai._run_standby_wake_wait = _stop_after_wait

        with patch.object(main.genai, "Client", _FakeClient), \
             patch.object(main, "_get_api_key", return_value="dummy-key-1234567890"), \
             patch.dict("sys.modules", {"dashboard.server": None}), \
             patch.object(main.audio_devices, "prefetch", lambda: None):
            with self.assertRaises(_StopRunLoop):
                asyncio.run(pai.run())

        self.assertTrue(pai._offline_mode)
        self.assertTrue(pai._awake)
        self.assertEqual(ui.states[-1], "LISTENING")

    def test_offline_engine_mic_cb_feeds_wake_when_sleeping_and_uses_sensitive_vad(self):
        ui = _DummyUI()
        fed: list[int] = []
        eng = ollama_offline.OllamaOfflineEngine(
            ui=ui,
            is_awake_fn=lambda: False,
            is_wake_enabled_fn=lambda: True,
            wake_feed_fn=lambda arr: fed.append(len(arr)),
            system_prompt_fn=lambda: "sys",
            input_device_idx_fn=lambda: None,
            output_device_idx_fn=lambda: None,
        )
        eng._active = True
        pcm = (np.ones((256, 1), dtype=np.float32) * 300.0).astype(np.int16)
        eng._mic_cb(pcm, 256, None, None)
        self.assertEqual(fed, [256])
        self.assertTrue(any(lvl > 0 for lvl in ui.levels))

        # Muted mic must not feed wake detector
        fed.clear()
        ui.muted = True
        eng._mic_cb(pcm, 256, None, None)
        self.assertEqual(fed, [])

        # Soft voice (~0.007 RMS) should trigger speech segmentation offline when awake
        eng._is_awake = lambda: True
        ui.muted = False
        eng._noise_rms = 0.001
        quiet_voice = (np.sin(np.linspace(0, 20, 256)) * 320.0).astype(np.int16)
        eng._process_subframe(quiet_voice)
        self.assertTrue(eng._speech_active)


if __name__ == "__main__":
    unittest.main()
