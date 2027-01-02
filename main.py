import os as _os
import platform as _platform
import subprocess as _subprocess
import sys as _sys
from pathlib import Path as _Path

# ── Ensure local .venv is used even when launched from system python / old shortcut ──
if not getattr(_sys, "frozen", False) and not _os.environ.get("PAI_VENV_BOOTSTRAPPED"):
    _venv_dir = _Path(__file__).resolve().parent / ".venv"
    if _venv_dir.is_dir():
        try:
            _in_venv = _Path(_sys.prefix).resolve() == _venv_dir.resolve()
        except Exception:
            _in_venv = False
        if not _in_venv:
            if _platform.system() == "Windows":
                _want_w = _Path(_sys.executable).stem.lower() == "pythonw"
                _cand = _venv_dir / "Scripts" / ("pythonw.exe" if _want_w else "python.exe")
                if not _cand.exists():
                    _cand = _venv_dir / "Scripts" / "python.exe"
            else:
                _cand = _venv_dir / "bin" / "python"
            if _cand.exists():
                _env = _os.environ.copy()
                _env["PAI_VENV_BOOTSTRAPPED"] = "1"
                _cmd = [str(_cand), str(_Path(__file__).resolve()), *_sys.argv[1:]]
                if _platform.system() == "Windows" and _Path(_sys.executable).stem.lower() == "pythonw":
                    _subprocess.Popen(_cmd, env=_env, close_fds=True)
                    raise SystemExit(0)
                raise SystemExit(_subprocess.call(_cmd, env=_env))

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen


# ── Console must survive non-UTF-8 code pages ────────────────────────────────
# Every status line in this file carries an emoji, and on a legacy Windows
# console the active code page is the system one — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# because most of these prints sit inside the receive loop it takes the session
# down on startup. Reconfiguring to UTF-8 with a replacement fallback costs
# nothing and makes the app launch the same way in every locale.
for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is None:
            setattr(_sys, _stream, open(_os.devnull, "w", encoding="utf-8", errors="replace"))
        elif hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # redirected pipes / anything exotic — never fatal

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import queue
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import PaiUI
from cognitive_engine.cognition.cognition_service import get_cognition_service
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_pai,
# system_status).
from actions.screen_processor  import (
    _capture_camera, _capture_screen, capture_screen_live_frame,
    _get_camera_index, _cv2_backend,
)
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_media_resolution, get_proactive_audio_enabled,
    get_push_to_talk_enabled, get_thinking_enabled, get_turn_tuning, get_voice,
    get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
)
from core                     import gemini as _gemini
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core.action_loader        import discover_actions
from core.echo                 import EchoGuard
from core.viseme               import VisemeStream
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
)
from core.security             import SecurityManager
from core                      import biometrics
from core                      import autonomous_mind
from core.emotion              import EmotionEngine, infer_emotion_from_text
from core.ollama_offline      import OllamaOfflineEngine
from core                      import dev_mode as _dev_mode
from core                      import name_guard as _name_guard
from core                      import startup_sfx

# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 120.0   # seconds (2 minutes)

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
# The conversation's model. A NAME, not a decision: the ladder lives in
# core/gemini.py and this is only whichever rung is currently in use, kept here
# as a module attribute because plugins read it (chat_takeover asks main for it
# so that upgrading the assistant upgrades the plugin too).
#
# It is reassigned on every connect, so a model that runs out of quota is
# stepped over and the assistant keeps talking instead of failing to start.
from core.wake_word import is_explicit_shutdown_phrase, is_standby_phrase
LIVE_MODEL          = "models/gemini-3.1-flash-live-preview"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 512

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


# ── Viseme extraction ─────────────────────────────────────────────────────────
# The avatar's mouth used to be driven by one RMS value per ~200 ms write batch,
# which is five updates a second averaged over a fifth of a second — it could
# only ever flap. These read the *shape* of each 20 ms slice straight from the
# spectrum of the audio being played, so no transcript, no forced alignment and
# no language assumption: it works the same for Turkish and English.
#
# Two numbers come out. Openness tracks the first formant — F1 climbs as the jaw
# drops, so /a/ reads open and /i/ or /u/ read closed. Width tracks the second —
# F2 is high for spread vowels (/i/, /e/) and low for rounded ones (/u/, /o/).
# Extra time beyond the device's reported output latency before the microphone
# is trusted again: covers room decay and the speaker's own settling.
_TAIL_MARGIN = 0.25

_VIS_WIN = 1024        # ~43 ms analysis window at 24 kHz: enough for formants
_VIS_HOP = 480         # 20 ms between frames, i.e. 50 shapes a second

# Delay from handing the first bytes of a reply to an already-running output
# stream to hearing them: one callback period, plus whatever the DAC adds.
_FIRST_SOUND = CHUNK_SIZE / RECEIVE_SAMPLE_RATE      # ~43 ms
# How far past the device's own buffer the mouth's timeline may drift before it
# is re-anchored. The buffer is the hard limit on how much audio can be queued
# ahead, so anything beyond it plus a margin for clock error is impossible.
_CURSOR_SLACK = 0.15

# Erring early is the safe direction. A viewer tolerates a mouth that moves
# slightly before the sound far better than one that moves after it — the
# broadcast limits are about 45 ms of lag against 125 ms of lead — so where
# this is uncertain it is biased to lead.


def _pcm_visemes(samples, sr: int = 24000):
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms.

    Returns [] on anything unexpected — the mouth falls back to loudness-only
    articulation rather than the caller having to handle an error.
    """
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)     # F1 of close vowels
        b_f1_hi = (freqs >= 450) & (freqs < 1100)    # F1 of open vowels
        b_f2_bk = (freqs >= 600) & (freqs < 1300)    # F2 of rounded vowels
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)   # F2 of spread vowels
        b_hiss = (freqs >= 3800) & (freqs < 8000)    # fricatives

        # One frame per hop across the *whole* block. Stepping only while a full
        # window fits stopped 1024 - 480 samples short of the end, so a 200 ms
        # batch yielded 160 ms of schedule: the mouth ran out of frames before
        # the audio ran out of sound, and each batch no longer lined up with the
        # end of the one before it. Losing 20 % of every batch is most of why
        # the mouth did not track the words.
        out = []
        for start in range(0, x.size, _VIS_HOP):
            # The level gates closures, so it is measured over exactly this
            # 20 ms and never looks ahead. The spectrum needs a longer window
            # to resolve formants and may be short-filled at the very end.
            level = _pcm_level(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size,
                                                    dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            # A wide-open jaw physically cannot purse, so openness damps width.
            # /a/ has a low enough F2 to read as "rounded" on the bands alone;
            # letting openness suppress the width term is what keeps an open
            # vowel from pursing.
            width *= (1.0 - openness) ** 0.8
            # Fricatives are formed with a nearly closed mouth.
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((level,
                        float(min(1.0, max(0.0, openness))),
                        float(min(1.0, max(-1.0, width)))))
        return out
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    """One line per capability, straight from the live tool declarations.

    Derived rather than written down: the action and plugin registries are
    discovered at startup, so whatever the user has installed is what the model
    is told it can do. Adding a plugin extends this by itself, and removing one
    stops the model from claiming an ability it no longer has.
    """
    lines = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
            desc = (d.get("description") if isinstance(d, dict)
                    else getattr(d, "description", "")) or ""
        except Exception:
            continue
        if not name:
            continue
        desc = " ".join(str(desc).split())
        lines.append(f"- {name}: {desc[:150]}" if desc else f"- {name}")
    return "\n".join(lines)


def _describe_limits(has_vision: bool, has_mic: bool) -> str:
    """The other half of self-knowledge: what is out of reach, and why.

    Derived from how the program is actually built, not from a list of refusals.
    A model that knows its boundaries stops improvising around them, and stating
    them as architecture rather than as rules keeps the answer honest in any
    language.
    """
    out = [
        "- Anything not listed above is outside your reach. Say so in one clause "
        "and offer the nearest thing you can actually do — never mime an action "
        "you cannot take, and never report a result you did not get.",
        "- You act on this machine only. You cannot reach the user's other "
        "devices, accounts or hardware except through the tools listed above.",
        "- You remember what is in the memory block and what has been said this "
        "session. Anything else you were told before is gone unless it was saved.",
    ]
    if has_vision:
        out.append(
            "- Live continuous screen sight is active while you are awake (~1 FPS "
            "live screen video stream), so you see the user's computer display in "
            "real time without taking snapshots or screenshots. Use "
            "screen_process(angle='camera') only when asked to view the webcam.")
    else:
        out.append("- You have no sight at all in this build.")
    if has_mic:
        out.append(
            "- You hear nothing while the microphone is muted, and you cannot "
            "unmute it yourself.")
    return "\n".join(out)


def _render_prompt(template: str, values: dict) -> str:
    """Fill {tokens} in the prompt template.

    A plain replace rather than str.format: the file is meant to be edited by
    hand, and a stray brace in someone's own wording must never take the app
    down at startup.
    """
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val))
    return out


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are PAI, an advanced AI assistant created by Prosun Banerjee (probanjee). "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# Transcript chunks shorter than this may legitimately repeat ("evet, evet"),
# so only longer ones are treated as duplicates.
_REPEAT_MIN = 12


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    """True if this transcript chunk has already been seen this turn.

    Guards against the API re-sending the tail of a response across the several
    turn_completes a tool-using turn produces.
    """
    if len(txt) < _REPEAT_MIN:
        return bool(buf) and txt == buf[-1]
    joined = " ".join(buf)
    return txt in joined

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
    # core.action_loader (see PaiLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Live screen video is ALREADY streaming continuously to you while awake — "
            "you already see what is on the computer screen in real time without taking "
            "snapshots or screenshots! Call this tool ONLY with angle='camera' when the "
            "user asks you to look through the webcam, OR with angle='screen' only if "
            "live screen feed needs an immediate high-detail refresh. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'camera' for webcam (primary use), or 'screen' to force a display refresh. Default: 'camera'"},
                "text":  {"type": "STRING", "description": "The question or instruction about what to look at"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "PAI checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_pai",
        "description": (
            "Terminates and exits the entire desktop application process. "
            "ONLY call when the user explicitly commands shutting down, exiting, or quitting "
            "the application itself (e.g. 'shut down PAI', 'exit the app', 'quit completely'). "
            "NEVER call shutdown_pai for standby, sleep, dormant mode, pausing interaction, "
            "stopping interaction, or stopping listening — ALWAYS call go_standby instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "security_status",
        "description": (
            "Checks live local biometric security status or triggers a live 3D face rescan. "
            "Use action='status' (default) when asked who the user is or whether their face/voice is recognized. "
            "Use action='rescan' when the user asks you to rescan/recheck their face."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "status (default) — read biometric state | rescan — open camera and run 3D face scan",
                },
            },
            "required": [],
        }
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
    {
        "name": "go_standby",
        "description": (
            "Put PAI into a dormant sleep/standby state without closing the app. "
            "MUST be called whenever user interaction is paused or stopped, or when the user says "
            "'Go standby', 'standby', 'sleep', 'go to sleep', 'dormant mode', "
            "'pause interaction', 'stop interaction', or 'stop listening'. "
            "PAI enters SLEEPING mode until woken by wake word ('Hey PAI' / 'Hey Prosenjit')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
            "required": [],
        },
    },
]

class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


class PaiLive:
    def __init__(self, ui: PaiUI):
        self.ui             = ui
        self._asst_name     = "PAI"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._live_screen_enabled  = True    # continuous live screen video stream while awake
        self._last_live_frame_ts   = 0.0
        self._live_in_buf_text     = ""
        self._last_user_text       = ""
        self._interrupted          = False   # True while draining audio after user interrupt
        # Transcript-driven mouth shapes for the avatar. Fed from the receive
        # loop as words arrive, drained by the playback loop against the audio.
        self._visemes              = VisemeStream()
        self._last_out_logged      = ""      # de-dupes a re-sent transcript tail
        # Push-to-talk
        self._ptt_enabled          = False
        self._ptt_held             = False
        self._ptt                  = None    # core.hotkey.PushToTalk
        self._out_level            = 0.0     # level of the audio being played right now
        self._echo                 = EchoGuard()
        # `stream.write()` returns when the buffer accepts the audio, not when the
        # speaker has finished with it, so sound is still in the room after the
        # speaking flag drops. Streaming the microphone during that gap is how an
        # assistant ends up answering itself. Measured from the device rather than
        # guessed; see _play_audio.
        self._out_latency          = 0.20    # seconds, replaced with the real value
        self._tail_until           = 0.0     # monotonic time the echo tail expires
        # Wall-clock time at which the audio written next will begin to sound.
        # The mouth is scheduled against this, never against "now": batches are
        # handed to the device far faster than they play, so "now" ran the lips
        # ahead of the words and cut every schedule short. 0 = nothing playing.
        self._play_cursor          = 0.0
        self.ui.on_push_to_talk   = self.set_push_to_talk
        self.ui.ptt_hold          = self._on_ptt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._emotion_engine   = EmotionEngine()
        self._cognition        = get_cognition_service()
        self._task_sfx_lock    = threading.Lock()
        self._last_task_sfx_t  = 0.0
        self._offline_mode     = False
        self._offline_announced = False
        self._offline_engine   = OllamaOfflineEngine(
            ui=self.ui,
            is_awake_fn=lambda: self._awake,
            is_wake_enabled_fn=lambda: self._wake_enabled,
            wake_feed_fn=lambda arr: self._wake_detector.feed(arr) if self._wake_detector else None,
            system_prompt_fn=self._build_offline_system_prompt,
            input_device_idx_fn=lambda: audio_devices.resolve(get_input_device(), "input"),
            output_device_idx_fn=lambda: audio_devices.resolve(get_output_device(), "output"),
            on_speech_activity_fn=lambda: setattr(self, "_last_user_speech", time.monotonic()),
            execute_tool_fn=self._execute_tool_sync,
            on_standby_fn=lambda: self._enter_standby("standby command ('Go standby')"),
        )
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary

        self._enhanced_live = True  # proactive audio; auto-disabled if the server rejects it
        self._tuned_live    = True  # turn-taking / media / thinking knobs; same fallback

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            # Console gets the full boot transcript; the activity log gets only
            # what the user has to know about. Every plugin loading correctly is
            # the expected case and does not belong in their conversation.
            logger=lambda msg: print(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        _ny = getattr(self.ui, "_new_year", None)
        if _ny is not None and hasattr(_ny, "attach_voice_hooks"):
            _ny.attach_voice_hooks(
                speak_fn=self._new_year_speak,
                is_muted_fn=lambda: bool(self.ui.muted),
            )

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        # P.A.I. starts awake on first unlocked boot, auto-sleeps after silence,
        # and wakes again via local voice detection ('Hey PAI' / 'Hey Prosenjit').
        self._wake_enabled     = True
        self._awake            = False
        self._initial_boot_pending = True
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT
        self._pending_wake_greeting: str | None = None
        self._wake_auth_busy   = False
        self._wake_banner_shown = False
        self._standby_wake_active = False

        # Restore the saved push-to-talk preference. Doing it here rather than
        # in __init__ means the hotkey thread only exists once there is a
        # session to talk to.
        if get_push_to_talk_enabled():
            try:
                self.set_push_to_talk(True)
            except Exception as e:
                print(f"[PAI] ⚠ Push-to-talk unavailable: {e}")
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)

        # ── Biometric Security (3D Face + Passive Creator Voice) ─────────────
        self._security = SecurityManager()
        if hasattr(self.ui, "set_security_manager"):
            self.ui.set_security_manager(self._security)
        self._voice_monitor = biometrics.PassiveVoiceMonitor(sr=SEND_SAMPLE_RATE)
        self._voice_bio_queue: queue.Queue = queue.Queue(maxsize=64)
        self._voice_enroll_active = False
        self._voice_enroll_chunks: list = []
        self._voice_enroll_lock = threading.Lock()
        self._mic_stream_open = False
        self._scan_lock = threading.Lock()

        self.ui.on_security_get_state       = self._security_get_state
        self.ui.on_security_scan            = self._trigger_face_rescan
        self.ui.on_security_enroll_face     = self._enroll_face
        self.ui.on_security_enroll_voice    = self._enroll_voice
        self.ui.on_security_options_changed = self._security_options_changed
        self.ui.on_security_delete_user     = self._security_delete_user
        self.ui.on_security_clear_creator   = self._security_clear_creator
        self.ui.on_security_save_profile    = self._security_save_profile

        # ── Live Intelligence Dashboard & One-by-One News Playback ─────────
        self._intel_playing_idx = 0
        self._intel_active_turn = False
        self._intel_gen = 0
        self.ui.on_intel_play_item = self._on_intel_play_item
        self.ui.on_intel_play_clip = self._on_intel_play_clip
        self.ui.on_intel_stop      = self._on_intel_stop
        self.ui.on_intel_refresh   = self._on_intel_refresh

        threading.Thread(
            target=self._voice_bio_worker, daemon=True, name="VoiceBioWorker"
        ).start()
        self._sync_security_ui()

    def _on_intel_play_item(self, item: dict) -> None:
        """Read/present one chosen dashboard story aloud by PAI (zero raw links)."""
        from core import intel_feed as _feed
        if not isinstance(item, dict) or not item.get("title"):
            return
        if self._wake_enabled and not self._awake:
            self.wake(reason="intel dashboard selection")

        idx = int(item.get("index") or 0)
        self._intel_gen += 1
        self._intel_playing_idx = idx
        self._intel_active_turn = True

        title = _feed.clean_inline_text(str(item.get("title") or ""), 150)
        snippet = _feed.clean_inline_text(str(item.get("snippet") or ""), 280)
        cat = str(item.get("category") or "news").upper()
        src = str(item.get("source") or "WIRE")

        prompt = (
            f"[INTEL STORY #{idx}] Present ONLY this chosen story concisely in 2 natural sentences "
            "addressed to the user (never read URLs or links aloud):\n"
            f"Category: {cat} | Source: {src} | Headline: {title} | Summary: {snippet}"
        )

        if self.session and self._loop and self._loop.is_running():
            async def _dispatch():
                try:
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": prompt}]},
                        turn_complete=True,
                    )
                except Exception as e:
                    print(f"[Intel] Send briefing error: {e}")
                    self._intel_active_turn = False
                    self.ui.set_intel_playing_state(idx, False)
            asyncio.run_coroutine_threadsafe(_dispatch(), self._loop)
        else:
            def _offline_speak():
                try:
                    self.plugin_say(f"Number {idx}. {title}. {snippet}")
                finally:
                    self._on_intel_turn_done()
            threading.Thread(target=_offline_speak, daemon=True, name="IntelSpeak").start()

    def _on_intel_play_clip(self, item: dict) -> None:
        """Open a short news clip inside PAI's holographic video widget."""
        target = str(item.get("clip_query") or item.get("title") or "").strip()
        if not target:
            return
        self.ui.write_log(f"SYS: Loading video clip — {target[:70]}")
        def _launch():
            try:
                from actions import video_player
                res = video_player.video_player({"action": "play", "target": target}, player=self.ui)
                if res:
                    self.ui.write_log(f"PAI: {res}")
            except Exception as e:
                self.ui.write_log(f"SYS: Clip playback unavailable — {e}")
        threading.Thread(target=_launch, daemon=True, name="IntelClipLaunch").start()

    def _on_intel_stop(self) -> None:
        self._intel_gen += 1
        self._intel_active_turn = False
        self._intel_playing_idx = 0
        self.ui.set_intel_playing_state(0, False)
        try:
            self.interrupt()
        except Exception:
            pass

    def _on_intel_refresh(self) -> None:
        def _pull():
            try:
                from core import intel_feed as _feed
                self.ui.write_log("SYS: Refreshing live intelligence feeds...")
                bundle = _feed.fetch_dashboard_bundle()
                self.ui.show_intel_bundle(bundle, topic="LIVE INTEL TELEMETRY")
            except Exception as e:
                self.ui.write_log(f"SYS: Intel refresh failed — {e}")
        threading.Thread(target=_pull, daemon=True, name="IntelRefresh").start()

    def _on_intel_turn_done(self) -> None:
        if not self._intel_active_turn:
            return
        self._intel_active_turn = False
        gen = self._intel_gen
        played = self._intel_playing_idx
        self.ui.set_intel_playing_state(played, False)
        try:
            st = self.ui.get_intel_state()
            if st.get("auto_advance") and st.get("visible"):
                def _next_step():
                    time.sleep(1.0)
                    if gen == self._intel_gen and self.ui.get_intel_state().get("auto_advance"):
                        self.ui.control_intel_dashboard({"action": "next_item"})
                threading.Thread(target=_next_step, daemon=True, name="IntelAutoNext").start()
        except Exception:
            pass

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _play_task_sfx(self, tool_name: str, args: dict | None = None) -> None:
        """Play task-engagement SFX only when PAI starts working on a user-given task."""
        if getattr(self.ui, "muted", False):
            return
        name = (tool_name or "").strip().lower()
        if name in ("save_memory", "recall_memory", "close_camera", "shutdown_pai"):
            return
        if name == "dev_mode" and str((args or {}).get("action") or "").strip().lower() in ("enable", "disable"):
            return
        if name == "autonomous_think":
            act = str((args or {}).get("action") or "think").strip().lower()
            if act in ("set_emotion", "recent_thoughts"):
                return
        now = time.monotonic()
        with self._task_sfx_lock:
            if (now - self._last_task_sfx_t) < 1.6:
                return
            self._last_task_sfx_t = now
        dev_fn = lambda: audio_devices.resolve(get_output_device(), "output")
        if name == "open_app":
            startup_sfx.play_open_app_sfx(dev_fn)
        else:
            startup_sfx.play_task_sfx(dev_fn)

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (starts persistent recognizer). Idempotent."""
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                on_wake_event=self._on_wake_event,
                logger=lambda m: print(f"[Wake] {m}"),
                notify=lambda m: self.ui.write_log(f"SYS: {m}"),
            )
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self) -> None:
        """Legacy 0-arg callback fallback."""
        self._on_wake_event({"role": "creator", "phrase": "Hey PAI"})

    def _on_wake_event(self, event: dict) -> None:
        """Handle role-specific voice-only wake events from WakeWordThread."""
        role = str(event.get("role") or "creator").lower()
        phrase = str(event.get("phrase") or ("Hey PAI" if role == "creator" else "Hey Prosenjit"))
        audio = event.get("audio")

        if self._security.is_locked():
            self.ui.write_log("SYS: Wake ignored while session is locked — pass 3D face scan first.")
            return

        if role == "normal":
            new_mode, changed = self._security.apply_wake_tier("normal")
            if changed:
                self._sync_security_ui()
                self.ui.write_log(
                    "SYS: Switched to Normal User mode via wake ('Hey Prosenjit')."
                )
            greeting = (
                "[WAKE EVENT] A Normal User just woke you by saying 'Hey Prosenjit'. "
                "Respond aloud immediately with one concise, polite sentence welcoming them in "
                "Normal User mode and ask how you can help."
            )
            self.wake(
                reason=f"Normal User wake ('{phrase}')",
                greeting_prompt=greeting,
                reconnect_fresh=bool(changed and self.session),
            )
            return

        # role == "creator": if session is currently in Normal/voice_mismatch and Creator
        # 3D face is enrolled, verify Creator face before granting Creator wake.
        prev_mode = self._security.mode
        if prev_mode in ("normal", "voice_mismatch") and biometrics.has_creator_face():
            if self._wake_auth_busy:
                return
            self._wake_auth_busy = True

            def _verify_creator_and_wake():
                try:
                    self.ui.write_log(
                        "SYS: Creator wake ('Hey PAI') — verifying Creator 3D face..."
                    )
                    mode_after = self._scan_face_blocking(timeout_secs=6.0, preserve_on_fail=True)
                    if mode_after not in ("creator", "creator_pending_voice"):
                        self.ui.write_log(
                            "SYS: Creator wake denied — 3D face did not match Creator. "
                            "Normal users say 'Hey Prosenjit'."
                        )
                        self._check_and_handle_name_violation(phrase or "Hey PAI")
                        return
                    self._finish_creator_wake(
                        phrase=phrase,
                        audio=audio,
                        reconnect_fresh=(prev_mode != mode_after and self.session is not None),
                    )
                finally:
                    self._wake_auth_busy = False

            threading.Thread(target=_verify_creator_and_wake, daemon=True, name="CreatorWakeAuth").start()
            return

        self._finish_creator_wake(
            phrase=phrase,
            audio=audio,
            reconnect_fresh=False,
        )

    def _finish_creator_wake(
        self,
        phrase: str,
        audio=None,
        reconnect_fresh: bool = False,
    ) -> None:
        if audio is not None and self._security.needs_voice_verification():
            try:
                self._voice_bio_queue.put_nowait(np.asarray(audio, dtype=np.int16).copy())
            except Exception:
                pass
        greeting = (
            "[WAKE EVENT] The Creator (Prosun) just woke you by saying 'Hey PAI'. "
            "Respond aloud immediately with one sharp, respectful sentence greeting Prosun / Sir."
        )
        self.wake(
            reason=f"Creator wake ('{phrase}')",
            greeting_prompt=greeting,
            reconnect_fresh=reconnect_fresh,
        )

    def _dispatch_wake_greeting(self, prompt_text: str) -> None:
        if self._offline_engine.active:
            threading.Thread(
                target=self._offline_engine.handle_user_text,
                args=(prompt_text,),
                daemon=True,
                name="OfflineWakeGreet",
            ).start()
            return
        loop = getattr(self, "_loop", None)
        if not loop or not self.session or self.ui.muted:
            return

        async def _send():
            try:
                await asyncio.sleep(0.25)
                if self.session and self._awake and not self.ui.muted:
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": prompt_text}]},
                        turn_complete=True,
                    )
            except Exception as e:
                print(f"[WakeGreeting] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_send(), loop)
        except Exception as e:
            print(f"[WakeGreeting] {e}")

    def wake(
        self,
        reason: str = "wake word",
        greeting_prompt: str | None = None,
        reconnect_fresh: bool = False,
    ) -> None:
        was_awake = self._awake
        self._awake = True
        self._interrupted = False
        self._live_in_buf_text = ""
        self._last_user_text = ""
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if self._wake_detector:
            self._wake_detector.reset_state()
        if self._wake_enabled and not self._awake:
            self.ui.set_state("SLEEPING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")
        if not was_awake or greeting_prompt:
            self.ui.write_log(f"SYS: Awake — {reason}.")
        if not was_awake and not self.ui.muted and reason != "wake word disabled":
            startup_sfx.play_wake_sfx(
                lambda: audio_devices.resolve(get_output_device(), "output")
            )
        if greeting_prompt:
            if reconnect_fresh:
                self._pending_wake_greeting = greeting_prompt
                self.request_reconnect(keep_context=False, reason=reason)
            else:
                self._dispatch_wake_greeting(greeting_prompt)

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        self._pending_wake_greeting = None
        if self._wake_detector:
            self._wake_detector.reset_state()
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}.")

    def _enter_standby(self, reason: str = "standby / dormant mode") -> None:
        """Enter dormant voice-wake sleep mode cleanly without exiting the app."""
        if self._offline_engine.active:
            self._offline_engine.interrupt()
        self._interrupted = True
        q = self.audio_in_queue
        if q:
            while True:
                try:
                    q.get_nowait()
                except Exception:
                    break
        self._visemes.reset()
        self._play_cursor = 0.0
        if self._turn_done_event:
            self._turn_done_event.clear()
        self._wake_enabled = True
        self._ensure_wake_detector()
        self.sleep(reason=reason)

    def _maybe_handle_standby_phrase(self, text: str) -> bool:
        """Intercept standby/sleep/pause commands immediately into dormant sleep mode."""
        if not is_standby_phrase(text):
            return False
        self._enter_standby(reason=f"standby command ('{text.strip()[:48]}')")
        return True

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(5)
            if not self._wake_enabled or not self._awake:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason="no speech for 2 minutes")

    async def _run_standby_wake_wait(self, delay: float) -> None:
        """Listen passively for wake words while disconnected & asleep (unless locked/offline)."""
        if (
            self._security.is_locked()
            or not self._wake_enabled
            or self._awake
            or self._offline_engine.active
            or self._mic_stream_open
        ):
            await asyncio.sleep(delay)
            return

        if not self._ensure_wake_detector():
            await asyncio.sleep(delay)
            return

        stop_ev = threading.Event()

        def _worker():
            stream = None
            try:
                mic_dev = audio_devices.resolve(get_input_device(), "input")
                dev_info = None
                try:
                    dev_info = sd.query_devices(mic_dev, "input")
                except Exception:
                    pass
                rates = [SEND_SAMPLE_RATE]
                if dev_info and dev_info.get("default_samplerate"):
                    nat = int(round(float(dev_info["default_samplerate"])))
                    if nat not in rates:
                        rates.append(nat)
                for sr_try in rates:
                    try:
                        def _cb(indata, frames, ti, status, _sr=sr_try):
                            if stop_ev.is_set() or self._awake or self._mic_stream_open or self._offline_engine.active:
                                return
                            if not self.ui.muted:
                                lvl = _pcm_level(indata)
                                self.ui.set_audio_level(min(0.45, lvl * 0.65) if lvl > 0 else 0.0)
                                det = self._wake_detector
                                if det is not None:
                                    det.feed(indata, sr=_sr)

                        stream = sd.InputStream(
                            samplerate=sr_try,
                            channels=CHANNELS,
                            dtype="int16",
                            blocksize=CHUNK_SIZE,
                            device=mic_dev,
                            callback=_cb,
                        )
                        stream.start()
                        self._standby_wake_active = True
                        break
                    except Exception:
                        if stream is not None:
                            try:
                                stream.close()
                            except Exception:
                                pass
                            stream = None
                if stream is None:
                    return
                while not stop_ev.is_set() and not self._awake and not self._mic_stream_open and not self._offline_engine.active:
                    time.sleep(0.1)
            except Exception:
                pass
            finally:
                self._standby_wake_active = False
                if stream is not None:
                    try:
                        stream.stop()
                        stream.close()
                    except Exception:
                        pass

        t = threading.Thread(target=_worker, daemon=True, name="StandbyWakeMic")
        t.start()
        deadline = time.monotonic() + max(0.2, float(delay))
        try:
            while time.monotonic() < deadline:
                if self._awake or self._offline_engine.active:
                    break
                await asyncio.sleep(0.2)
        finally:
            stop_ev.set()
            await asyncio.to_thread(t.join, 1.5)

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            self._ensure_wake_detector()
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        # Triggered by the user pressing the button, so its progress is exactly
        # what they are waiting to see.
        return wake_install(logger=lambda m: print(f"[Wake] {m}"),
                            notify=lambda m: self.ui.write_log(f"SYS: {m}"))

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask PAI to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        if self._offline_engine.active:
            threading.Thread(
                target=self._offline_engine.handle_user_text,
                args=(instruction,),
                daemon=True,
                name="OfflinePluginSay",
            ).start()
            return
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    def _new_year_speak(self, text: str) -> bool:
        """Speak New Year greeting through live Gemini or offline PAI voice when active."""
        if getattr(self.ui, "muted", False):
            return True
        if self._offline_engine.active:
            threading.Thread(
                target=self._offline_engine.speak_text,
                args=(text,),
                daemon=True,
                name="OfflineNewYearSay",
            ).start()
            return True
        loop = getattr(self, "_loop", None)
        sess = getattr(self, "session", None)
        if not loop or not sess:
            return False

        prompt = (
            "[NEW YEAR CELEBRATION] Speak warmly in your natural voice using ONLY "
            f"this exact greeting (concise, heartfelt, no extra commentary): {text}"
        )

        async def _say_ny():
            try:
                await sess.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[NewYearSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say_ny(), loop)
            return True
        except Exception as e:
            print(f"[NewYearSay] {e}")
            return False

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        if self._offline_engine.active:
            return
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    # ── Biometric Security (3D Face + Passive Voice) ─────────────────────────

    def _sync_security_ui(self) -> None:
        try:
            txt, col_key, tip = self._security.badge_info()
            self.ui.set_security_badge(txt, col_key, tip)
            first_time = biometrics.is_first_time_setup()
            show_banner = self._security.is_locked() or first_time
            detail = (
                "First-time installation detected. Complete Security Setup (Name, Sex, "
                "Weight, Height, Photo & 3D Face) to protect P.A.I."
                if first_time else tip
            )
            self.ui.set_security_locked_banner(show_banner, detail, first_time=first_time)
        except Exception:
            pass

    def _security_save_profile(
        self, role: str, name: str, sex: str, weight: str, height: str,
        photo_bytes: bytes | None = None,
    ) -> tuple[bool, str]:
        try:
            biometrics.save_user_profile_meta(
                role=role, name=name, sex=sex, weight=weight, height=height,
                photo_bytes=photo_bytes,
            )
            self.ui.apply_profile_theme(sex)
            self.ui.write_log(f"SYS: Encrypted identity profile saved for {name} ({role}).")
            return True, f"Profile saved (encrypted vault) for {name}."
        except Exception as e:
            return False, f"Could not save profile: {e}"

    def _show_verified_card(self, role: str, name: str, face_score: float, voice_score: float = 0.0) -> None:
        try:
            card = biometrics.get_profile_card(
                role=role, name=name, face_score=face_score, voice_score=voice_score,
            )
            self.ui.apply_profile_theme(card.get("sex", ""))
            self.ui.show_identity_card(card)
        except Exception as e:
            print(f"[Security] Identity card error: {e}")

    def _security_get_state(self) -> dict:
        return {
            "session": self._security.snapshot(),
            "profiles": biometrics.list_profiles(),
            "face_engine_ok": biometrics.is_face_engine_available(),
        }

    def _security_options_changed(self, require_startup_auth: bool, allow_guest_as_normal: bool) -> None:
        biometrics.set_security_options(
            require_startup_auth=require_startup_auth,
            allow_guest_as_normal=allow_guest_as_normal,
        )
        if not require_startup_auth and self._security.is_locked():
            self._security.refresh_initial_state()
            self._sync_security_ui()
            if self.session:
                self.request_reconnect(keep_context=True, reason="security settings")

    def _security_delete_user(self, name: str) -> None:
        if biometrics.delete_normal_user(name):
            self.ui.write_log(f"SYS: Removed normal user biometric profile '{name}'.")
            if self._security.face_role == "normal" and self._security.user_label == name:
                self._security.refresh_initial_state()
                self._sync_security_ui()
                if self.session:
                    self.request_reconnect(keep_context=False, reason="profile removed")

    def _security_clear_creator(self) -> None:
        biometrics.clear_creator_biometrics()
        self._voice_monitor.reset()
        self._security.refresh_initial_state()
        self._sync_security_ui()
        self.ui.write_log("SYS: Creator biometric profile cleared.")
        if self.session:
            self.request_reconnect(keep_context=False, reason="creator biometrics cleared")

    def _scan_face_blocking(self, timeout_secs: float = 12.0, preserve_on_fail: bool = False) -> str:
        """
        Open webcam first and run 3D face verification (+ depth relief liveness)
        to identify Creator vs Normal User.
        """
        with self._scan_lock:
            if not biometrics.has_any_profile():
                mode = self._security.refresh_initial_state()
                self._sync_security_ui()
                return mode

            if not biometrics.is_face_engine_available():
                self.ui.write_log(
                    "SYS: 3D Face engine unavailable (install mediapipe / launch via PAI/.venv)."
                )
                if not preserve_on_fail:
                    self._security.apply_face_result(False, "none", "Unavailable", 0.0, False)
                    self._sync_security_ui()
                return self._security.mode

            try:
                import cv2
            except ImportError:
                self.ui.write_log("SYS: OpenCV unavailable for startup 3D face scan.")
                if not preserve_on_fail:
                    self._security.apply_face_result(False, "none", "Unavailable", 0.0, False)
                    self._sync_security_ui()
                return self._security.mode

            self.ui.stop_camera_stream()
            time.sleep(0.2)
            self.ui.set_camera_scan_mode(True, "🔍 3D FACE SECURITY SCAN — Look at the camera")

            cap = None
            stop_scan_sfx = lambda: None
            matched_info = {"matched": False, "role": "unknown", "name": "Unknown", "score": 0.0}
            liveness_ok = False
            prev_gray = None
            motion_frames = 0
            streak = 0
            streak_key = None
            live_only_frames = 0

            try:
                cam_idx = _get_camera_index()
                backend = _cv2_backend()
                cap = cv2.VideoCapture(cam_idx, backend)
                if not cap.isOpened():
                    cap = cv2.VideoCapture(0)
                if not cap.isOpened():
                    self.ui.write_log("SYS: Camera could not be opened for 3D face scan.")
                    if not preserve_on_fail:
                        self._security.apply_face_result(False, "none", "No Camera", 0.0, False)
                        self._sync_security_ui()
                    return self._security.mode

                if not getattr(self.ui, "muted", False):
                    stop_scan_sfx = startup_sfx.start_face_scan_sfx(
                        lambda: audio_devices.resolve(get_output_device(), "output")
                    )

                for _ in range(5):
                    cap.read()

                with biometrics.Face3DSession() as face_sess:
                    deadline = time.monotonic() + timeout_secs
                    while time.monotonic() < deadline:
                        ret, frame = cap.read()
                        if not ret or frame is None:
                            time.sleep(0.05)
                            continue

                        gray = cv2.cvtColor(cv2.resize(frame, (160, 120)), cv2.COLOR_BGR2GRAY)
                        if prev_gray is not None:
                            diff = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32))))
                            if diff >= 0.45:
                                motion_frames += 1
                        prev_gray = gray

                        det = face_sess.process_bgr(frame)
                        banner = "🔍 3D FACE SCAN — Position face in view..."
                        accent = (230, 210, 0)

                        if det is not None:
                            relief = bool(det["metrics"]["is_3d_relief"])
                            res = biometrics.match_3d_face(det["embedding"])
                            if res["matched"] and relief:
                                live_only_frames += 1
                                key = (res["role"], res["name"])
                                streak = streak + 1 if key == streak_key else 1
                                streak_key = key
                                matched_info = res
                                liveness_ok = bool(relief and (motion_frames >= 1 or streak >= 3))
                                tag = "CREATOR" if res["role"] == "creator" else f"NORMAL ({res['name']})"
                                banner = f"✓ 3D MATCH: {tag} ({res['score']:.0%}) [{streak}/3]"
                                accent = (90, 255, 130)
                            elif relief:
                                live_only_frames += 1
                                streak = 0
                                matched_info = res
                                liveness_ok = True
                                banner = f"⚠ UNRECOGNIZED 3D FACE ({res['score']:.0%})"
                                accent = (60, 80, 255)
                            else:
                                streak = 0
                                banner = "⚠ FLAT / INSUFFICIENT 3D DEPTH — Move closer"
                                accent = (60, 80, 255)
                        else:
                            streak = 0

                        jpg = biometrics.draw_3d_scan_overlay(frame, det, banner, accent_bgr=accent)
                        if jpg:
                            self.ui.push_scan_frame(jpg)

                        if streak >= 3 and liveness_ok:
                            time.sleep(0.35)
                            break

                        opts = biometrics.get_security_options()
                        if opts["allow_guest_as_normal"] and live_only_frames >= 10 and not matched_info["matched"]:
                            liveness_ok = True
                            break

                        time.sleep(0.05)
            except Exception as e:
                print(f"[Security] Face scan error: {e}")
                self.ui.write_log(f"SYS: Face scan error — {e}")
                if preserve_on_fail:
                    return self._security.mode
            finally:
                stop_scan_sfx()
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
                self.ui.set_camera_scan_mode(False, "")

            if preserve_on_fail and not (
                matched_info.get("matched")
                and liveness_ok
                and matched_info.get("role") == "creator"
            ):
                return self._security.mode

            self._voice_monitor.reset()
            mode = self._security.apply_face_result(
                matched=bool(matched_info.get("matched")),
                role=str(matched_info.get("role", "unknown")),
                name=str(matched_info.get("name", "Unknown")),
                score=float(matched_info.get("score", 0.0)),
                liveness_ok=bool(liveness_ok),
            )
            self._sync_security_ui()

            if mode == "creator_pending_voice":
                self._show_verified_card(
                    "creator", str(matched_info.get("name", "Creator")),
                    float(matched_info.get("score", 0.0)), 0.0,
                )
                if biometrics.has_creator_voice():
                    self.ui.write_log(
                        f"SYS: 3D Face verified Creator ({matched_info['score']:.0%}) — "
                        "listening passively for Creator voiceprint."
                    )
                else:
                    self.ui.write_log(
                        f"SYS: 3D Face verified Creator ({matched_info['score']:.0%}) — "
                        "enroll Creator Voice in 🛡 SECURITY to unlock Creator tools."
                    )
            elif mode == "normal":
                self._show_verified_card(
                    "normal", self._security.user_label,
                    float(matched_info.get("score", 0.0)), 0.0,
                )
                self.ui.write_log(
                    f"SYS: Normal User verified via 3D Face ({self._security.user_label}, "
                    f"{matched_info['score']:.0%}) — lower-priority tasks enabled."
                )
            elif mode == "locked":
                if _name_guard.get_active_lockout():
                    self._announce_lockout_if_active()
                else:
                    self.ui.write_log(
                        "SYS: Access locked — unrecognized or missing 3D face. Click RETRY 3D FACE SCAN."
                    )
            return mode

    def _trigger_face_rescan(self) -> None:
        def _worker():
            prev_mode = self._security.mode
            prev_role = self._security.face_role
            new_mode = self._scan_face_blocking(12.0)
            if self.session and new_mode != prev_mode:
                same_tier = (
                    prev_role == self._security.face_role
                    and not self._security.is_locked()
                    and new_mode != "voice_mismatch"
                )
                self.request_reconnect(keep_context=same_tier, reason="security scan")
        threading.Thread(target=_worker, daemon=True, name="FaceRescanThread").start()

    def _enroll_face(self, role: str, name: str, on_frame=None, on_progress=None) -> tuple[bool, str]:
        """Capture multi-angle 3D face templates and enroll Creator or Normal User."""
        if not biometrics.is_face_engine_available():
            return False, "MediaPipe FaceLandmarker unavailable — launch PAI using PAI/.venv."
        try:
            import cv2
        except ImportError:
            return False, "OpenCV (cv2) is not installed."

        with self._scan_lock:
            self.ui.stop_camera_stream()
            time.sleep(0.2)
            cap = None
            stop_scan_sfx = lambda: None
            samples: list[list[float]] = []
            target = 8
            try:
                cam_idx = _get_camera_index()
                backend = _cv2_backend()
                cap = cv2.VideoCapture(cam_idx, backend)
                if not cap.isOpened():
                    cap = cv2.VideoCapture(0)
                if not cap.isOpened():
                    return False, "Could not open camera."
                if not getattr(self.ui, "muted", False):
                    stop_scan_sfx = startup_sfx.start_face_scan_sfx(
                        lambda: audio_devices.resolve(get_output_device(), "output")
                    )
                for _ in range(5):
                    cap.read()

                with biometrics.Face3DSession() as face_sess:
                    deadline = time.monotonic() + 18.0
                    last_capture = 0.0
                    while len(samples) < target and time.monotonic() < deadline:
                        ret, frame = cap.read()
                        if not ret or frame is None:
                            time.sleep(0.05)
                            continue
                        det = face_sess.process_bgr(frame)
                        now = time.monotonic()
                        status = f"ENROLL {role.upper()}: Look at camera ({len(samples)}/{target})"
                        accent = (230, 210, 0)
                        if det is not None:
                            if det["metrics"]["is_3d_relief"]:
                                if now - last_capture >= 0.30:
                                    samples.append(det["embedding"])
                                    last_capture = now
                                    if on_progress:
                                        on_progress(len(samples) / target, f"Captured 3D sample {len(samples)}/{target}")
                                status = f"✓ 3D CAPTURED {len(samples)}/{target} — turn slightly"
                                accent = (90, 255, 130)
                            else:
                                status = "⚠ Move closer — need clear 3D facial depth"
                                accent = (60, 80, 255)
                        jpg = biometrics.draw_3d_scan_overlay(frame, det, status, accent_bgr=accent)
                        if jpg and on_frame:
                            on_frame(jpg)
                        time.sleep(0.04)
            except Exception as e:
                return False, f"3D face capture failed: {e}"
            finally:
                stop_scan_sfx()
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

        if len(samples) < 4:
            return False, "Could not capture enough 3D face samples. Ensure good lighting and look at the camera."

        # Prevent enrolling the same person under both Creator and Normal User roles
        probe = biometrics.match_3d_face(samples[0])
        if role == "normal" and probe["matched"] and probe["role"] == "creator":
            return False, (
                "This 3D face matches the enrolled Creator. Use a different person for "
                "Normal User (or clear Creator first to test Normal mode)."
            )
        if role == "creator" and probe["matched"] and probe["role"] == "normal":
            return False, (
                f"This 3D face already matches Normal User '{probe['name']}'. Remove that "
                "Normal User profile first or enroll a different person."
            )

        prev_mode = self._security.mode
        biometrics.enroll_face_profile(role, samples, name=name)
        if role == "creator":
            self._security.apply_face_result(True, "creator", name or "Creator", 1.0, True)
        elif self._security.is_locked():
            self._security.apply_face_result(True, "normal", name or "User", 1.0, True)
        self._sync_security_ui()
        self.ui.write_log(f"SYS: Enrolled 3D face profile for {role} ({name or role}) [{len(samples)} samples].")
        if self.session:
            same_tier = (prev_mode == self._security.mode)
            self.request_reconnect(keep_context=same_tier, reason="3D face enrollment")
        return True, f"Enrolled {len(samples)} 3D face samples for {name or role}."

    def _enroll_voice(self, on_progress=None) -> tuple[bool, str]:
        """Capture ~5s of natural voiced speech for text-independent Creator voice biometrics."""
        target_voiced_samples = int(5.0 * SEND_SAMPLE_RATE)
        collected: list = []
        voiced_count = 0
        temp_stream = None

        with self._voice_enroll_lock:
            self._voice_enroll_chunks = []
        self._voice_enroll_active = True

        try:
            if not self._mic_stream_open:
                def _temp_cb(indata, frames, time_info, status):
                    with self._voice_enroll_lock:
                        self._voice_enroll_chunks.append(indata[:, 0].copy())

                _mic_dev = audio_devices.resolve(get_input_device(), "input")
                try:
                    temp_stream = sd.InputStream(
                        samplerate=SEND_SAMPLE_RATE,
                        channels=CHANNELS,
                        dtype="int16",
                        blocksize=CHUNK_SIZE,
                        device=_mic_dev,
                        callback=_temp_cb,
                    )
                    temp_stream.start()
                except Exception:
                    temp_stream = sd.InputStream(
                        samplerate=SEND_SAMPLE_RATE,
                        channels=CHANNELS,
                        dtype="int16",
                        blocksize=CHUNK_SIZE,
                        device=None,
                        callback=_temp_cb,
                    )
                    temp_stream.start()

            deadline = time.monotonic() + 15.0
            while voiced_count < target_voiced_samples and time.monotonic() < deadline:
                with self._voice_enroll_lock:
                    batch = self._voice_enroll_chunks[:]
                    self._voice_enroll_chunks.clear()
                for ch in batch:
                    if biometrics.is_voiced_chunk(ch, SEND_SAMPLE_RATE):
                        collected.append(ch)
                        voiced_count += ch.size
                if on_progress:
                    frac = min(1.0, voiced_count / float(target_voiced_samples))
                    on_progress(frac, f"Listening for natural speech ({voiced_count / SEND_SAMPLE_RATE:.1f}s / 5.0s)...")
                time.sleep(0.08)
        except Exception as e:
            return False, f"Microphone capture failed: {e}"
        finally:
            self._voice_enroll_active = False
            if temp_stream is not None:
                try:
                    temp_stream.stop()
                    temp_stream.close()
                except Exception:
                    pass

        if voiced_count < int(2.0 * SEND_SAMPLE_RATE):
            return False, "Not enough speech detected. Speak naturally for a few seconds and try again."

        audio = np.concatenate(collected)
        win_len = int(2.0 * SEND_SAMPLE_RATE)
        hop = int(1.0 * SEND_SAMPLE_RATE)
        embs: list[list[float]] = []
        for start in range(0, max(1, audio.size - win_len + 1), hop):
            emb = biometrics.extract_voice_embedding(audio[start:start + win_len], SEND_SAMPLE_RATE)
            if emb is not None:
                embs.append(emb)
        if not embs:
            emb = biometrics.extract_voice_embedding(audio, SEND_SAMPLE_RATE)
            if emb is not None:
                embs.append(emb)
        if not embs:
            return False, "Could not extract voiceprint features. Try speaking slightly louder."

        biometrics.enroll_creator_voice_profile(embs)
        self._voice_monitor.reset()
        if self._security.face_verified and self._security.face_role == "creator":
            self._security.apply_voice_result(True, 1.0, 0)
        self._sync_security_ui()
        self.ui.write_log(f"SYS: Creator passive voiceprint enrolled ({len(embs)} speech windows).")
        if self.session:
            self.request_reconnect(keep_context=True, reason="creator voice enrollment")
        return True, f"Enrolled Creator passive voiceprint ({len(embs)} windows)."

    def _voice_bio_worker(self) -> None:
        """Background passive speaker verification worker (never blocks audio thread)."""
        while True:
            _resumed_with = False
            live_model = ""
            try:
                chunk = self._voice_bio_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if not self._security.needs_voice_verification():
                    continue
                res = self._voice_monitor.feed(chunk)
                if res is None:
                    continue
                new_mode, changed = self._security.apply_voice_result(
                    res["matched"], res["score"], res["mismatch_streak"]
                )
                self._sync_security_ui()
                if changed:
                    if new_mode == "creator":
                        self.ui.write_log(
                            f"SYS: Creator passive voice verified ({res['score']:.0%}) — full privileges granted."
                        )
                        self._show_verified_card(
                            "creator", self._security.user_label,
                            float(self._security.face_score), float(res["score"]),
                        )
                        if self.session:
                            self.request_reconnect(keep_context=True, reason="creator voice verification")
                    elif new_mode == "voice_mismatch":
                        self.ui.write_log(
                            f"SYS: ⚠ Passive voice mismatch ({res['score']:.0%}) — Creator privileges locked."
                        )
                        if self.session:
                            self.request_reconnect(keep_context=False, reason="voice security hold")
            except Exception as e:
                print(f"[Security] Voice worker error: {e}")

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _maybe_handle_dev_mode_phrase(self, text: str) -> bool:
        """Enforce role-specific Dev Mode phrases and Creator 'code green' fallback.

        * Creator voice fallback : "creator in code initialized activate PAI code green"
          (only valid after Creator 3D face verification when voice is unrecognized).
        * Creator Dev Mode       : "initialized dev mode code 10" (Creator custody only).
        * Normal User Dev Mode   : "activate dev mode" / "enable dev mode" (Normal Users only;
          rejected in Creator custody so Creator must use code 10).
        """
        # 1. Creator voice-fallback override ("code green")
        if _dev_mode.is_creator_code_green_phrase(text):
            new_mode, changed = self._security.apply_creator_code_override()
            if new_mode == "creator":
                try:
                    self._voice_monitor.reset()
                except Exception:
                    pass
                self._sync_security_ui()
                self.ui.write_log(
                    "SYS: Creator 'code green' override accepted — full Creator custody restored."
                )
                if changed and self.session:
                    self.request_reconnect(keep_context=True, reason="creator code green override")
            else:
                self.ui.write_log(
                    "SYS: 🔒 Code green override denied — Creator 3D face must be verified first."
                )
            return True

        mode = self._security.mode

        # 2. Creator-only Dev Mode phrase ("initialized dev mode code 10")
        if _dev_mode.is_creator_dev_mode_phrase(text):
            if mode == "voice_mismatch":
                self.ui.write_log(
                    "SYS: 🔒 Creator voice not recognized — use "
                    "'creator in code initialized activate PAI code green' first."
                )
                return True
            if mode not in ("creator", "creator_pending_voice", "unconfigured"):
                self.ui.write_log(
                    "SYS: 🔒 'initialized dev mode code 10' is restricted to Creator custody."
                )
                return True
            if self._action_registry.has("dev_mode"):
                try:
                    self._action_registry.run("dev_mode", {"action": "enable"}, {"player": self.ui})
                except Exception as e:
                    self.ui.write_log(f"ERR: Dev Mode failed — {e}")
            else:
                self.ui.set_dev_mode(True, str(_dev_mode.default_workspace_root()))
            return True

        # 3. Normal-User-only Dev Mode phrase ("activate dev mode" / "enable dev mode")
        if _dev_mode.is_dev_mode_enable_phrase(text):
            if mode in ("creator", "creator_pending_voice", "voice_mismatch"):
                self.ui.write_log(
                    "SYS: Creator custody active — 'activate dev mode' is for Normal Users only. "
                    "Use 'initialized dev mode code 10'."
                )
                return True
            if mode == "locked":
                self.ui.write_log(
                    "SYS: 🔒 Dev Mode blocked while locked — complete 3D face scan first."
                )
                return True
            ws = _dev_mode.default_workspace_root()
            self.ui.set_dev_mode(True, str(ws))
            self.ui.write_log(
                f"SYS: [ Dev mode activated ] (Normal User mode — Creator-only tools remain locked)."
            )
            return True

        # 4. Disable phrase works for either role when Dev Mode is active
        if _dev_mode.is_dev_mode_disable_phrase(text):
            if self._action_registry.has("dev_mode") and mode in ("creator", "creator_pending_voice", "unconfigured"):
                try:
                    self._action_registry.run("dev_mode", {"action": "disable"}, {"player": self.ui})
                except Exception as e:
                    self.ui.write_log(f"ERR: Dev Mode failed — {e}")
            else:
                self.ui.set_dev_mode(False, "")
                self.ui.write_log("SYS: Developer Mode deactivated — restored standard HUD.")
            return True

        return False

    def _speak_guard_aloud(self, text: str) -> None:
        """Speak cold reprimands or lockout warnings synchronously using local TTS / SAPI."""
        msg = (text or "").strip()
        if not msg or getattr(self.ui, "muted", False):
            return
        try:
            from core import tts as _tts
            cfg = {}
            try:
                cfg = json.loads(API_CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
            player = _tts.create_tts_player(cfg)
            player._engine.speak(msg)
            return
        except Exception as e:
            print(f"[NameGuard] Local TTS note: {e}")

        # Windows SAPI offline fallback so cold warnings still play reliably
        if _platform.system() == "Windows":
            try:
                safe = msg.replace("'", "''")
                ps = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$s.Rate = 0; "
                    f"$s.Speak('{safe}')"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                    capture_output=True,
                    timeout=18,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception:
                pass

    def _announce_lockout_if_active(self) -> None:
        lock_info = _name_guard.get_active_lockout()
        if not lock_info:
            return
        warn = _name_guard.build_reopen_lockout_warning(lock_info)
        self._emotion_engine.set("frustrated", 1.0, reason="prior_violation_lockout", hold_secs=60.0)
        self.ui.set_emotion("frustrated", 1.0, "prior_violation_lockout")
        self.ui.write_log(
            f"SYS: 🔒 [SECURITY LOCKOUT] Violation by '{lock_info.get('user_name', 'Guest')}' "
            f"({lock_info.get('reason', 'disrespect')}) — only Prosun Banerjee can unlock."
        )
        asst = getattr(self, "_asst_name", "Prosenjit")
        self.ui.write_log(f"{asst}: {warn}")
        threading.Thread(
            target=self._speak_guard_aloud,
            args=(warn,),
            daemon=True,
            name="LockoutWarnSpeak",
        ).start()

    def _check_and_handle_name_violation(self, text: str) -> bool:
        """Enforce Creator-exclusive naming & cold shutdown when non-Creators misname PAI."""
        violation = _name_guard.check_violation(text, self._security.snapshot())
        if violation is None:
            return False

        def _save_sync():
            if self._loop and self._loop.is_running():
                try:
                    fut = asyncio.run_coroutine_threadsafe(self._save_session_summary(), self._loop)
                    fut.result(timeout=2.0)
                except Exception:
                    pass

        _name_guard.execute_violation_protocol(
            violation,
            asst_name=getattr(self, "_asst_name", "Prosenjit"),
            on_emotion=lambda em, it, rsn: (
                self._emotion_engine.set(em, it, reason=rsn, hold_secs=30.0),
                self.ui.set_emotion(em, it, rsn),
            ),
            on_log=self.ui.write_log,
            on_interrupt=self.interrupt,
            on_speak=self._speak_guard_aloud,
            save_summary_fn=_save_sync,
        )
        return True

    def _on_text_command(self, text: str):
        self._last_user_text = text or ""
        self._live_in_buf_text = text or ""
        if self._check_and_handle_name_violation(text):
            return
        if self._maybe_handle_dev_mode_phrase(text):
            return
        if self._maybe_handle_standby_phrase(text):
            return
        if not self._loop or not self.session:
            if self._offline_engine.active:
                if self._wake_enabled and not self._awake:
                    self.ui.write_log(
                        "SYS: I'm asleep — say 'Hey PAI' (Creator) or 'Hey Prosenjit' (Normal)."
                    )
                    return
                threading.Thread(
                    target=self._offline_engine.handle_user_text,
                    args=(text,),
                    daemon=True,
                    name="OfflineTextCmd",
                ).start()
            return
        # Respect wake-word sleep: a typed command must not be answered while
        # asleep either (the sleep gate is not just for the mic). Wake first with
        # "Hey PAI" or the WAKE NOW button.
        if self._wake_enabled and not self._awake:
            self.ui.write_log(
                "SYS: I'm asleep — say 'Hey PAI' (Creator) or 'Hey Prosenjit' (Normal)."
            )
            return
        self._last_turn_submit_t = time.perf_counter()
        from memory.config_manager import get_aggressive_latency_mode
        if get_aggressive_latency_mode() and hasattr(self, "_action_registry"):
            from core.fast_router import try_fast_route
            _fctx = {
                "player": self.ui, "speak": self.speak,
                "response": None, "session_memory": None,
                "security_manager": self._security,
            }
            handled, _fres, _fack = try_fast_route(
                text,
                self._action_registry,
                security_manager=self._security,
                ctx=_fctx,
                notify_fn=self.ui.write_log,
            )
            if handled:
                self.ui.write_log(f"PAI: {_fack}")
                self._last_user_speech = time.monotonic()
                return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _tail_active(self) -> bool:
        """True while the speakers may still be finishing our last sentence."""
        return time.monotonic() < self._tail_until

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self._tail_until = 0.0
        else:
            # Hold the guard open across the device's own output latency plus a
            # margin for the room. The microphone is NOT muted during it — the
            # guard still lets a genuine reply through, so answering instantly
            # still works. Only our own echo is dropped.
            self._tail_until = time.monotonic() + self._out_latency + _TAIL_MARGIN
        if not value:
            # The echo history is deliberately NOT cleared here: the tail above
            # still needs it to recognise our own voice. It is dropped when the
            # tail expires. What the guard learned about the room always stays.
            self._out_level = 0.0
        if value:
            self.ui.set_state("SPEAKING")
        elif self._wake_enabled and not self._awake:
            self.ui.set_state("SLEEPING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    def set_push_to_talk(self, enabled: bool) -> str:
        """Turn hold-to-talk on or off. Returns the scope actually achieved."""
        from core.hotkey import PushToTalk

        self._ptt_enabled = bool(enabled)
        self._ptt_held = False
        if not enabled:
            if self._ptt is not None:
                self._ptt.stop()
                self._ptt = None
            return "off"

        if self._ptt is None:
            self._ptt = PushToTalk(self._on_ptt)
        scope = self._ptt.start()
        # A window-scoped chord is a real limitation, not a detail — say it once
        # in the log so nobody wonders why it does nothing while another app is
        # focused. Reporting it must never be able to undo the thing it reports.
        try:
            self.ui.write_log(
                f"SYS: Push-to-talk on — hold {self._ptt.label}"
                + ("." if scope == "global"
                   else " (works while this window is focused)."))
        except Exception:
            pass
        return scope

    def _on_ptt(self, held: bool) -> None:
        """Chord pressed or released — may arrive on the hotkey thread."""
        self._ptt_held = held
        if held:
            # Holding the key is also a way to wake it, so push-to-talk works
            # without having to say the wake word first.
            if self._wake_enabled and not self._awake:
                self._awake = True
                self._last_user_speech = time.monotonic()
        try:
            self.ui.set_state("LISTENING" if held else "SLEEPING")
        except Exception:
            pass

    def interrupt(self) -> None:
        """Stop PAI mid-speech: drain queued audio and open mic immediately."""
        if self._offline_engine.active:
            self._offline_engine.interrupt()
        self._interrupted = True
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[PAI] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        # The words we were about to mouth are never going to be spoken now.
        self._visemes.reset()
        self._play_cursor = 0.0     # next batch starts a fresh timeline
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")

    def _build_offline_system_prompt(self) -> str:
        from datetime import datetime
        now = datetime.now().strftime("%A, %B %d, %Y — %I:%M %p")
        name = getattr(self, "_asst_name", "PAI")
        cog_ctx = self._cognition.build_prompt_context(security_mode=self._security.mode)
        return (
            f"You are {name}, an intelligent, emotionally expressive desktop AI assistant "
            f"currently running in OFFLINE LOCAL MODE via Ollama because internet access is down.\n"
            f"Current time: {now}\n"
            f"{self._security.prompt_context()}"
            f"{autonomous_mind.prompt_context(security_mode=self._security.mode)}"
            f"{cog_ctx}"
            "Keep replies natural, warm, concise (1-3 spoken sentences), and match the user's language."
        )

    def speak(self, text: str):
        if self._offline_engine.active:
            threading.Thread(
                target=self._offline_engine.speak_text, args=(text,), daemon=True
            ).start()
            return
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "PAI").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name     = "PAI"
            _user_name = ""

        _sec = self._security.snapshot()
        # Only expose Creator's long-term personal memory when NOT in normal/locked/mismatch mode
        if _sec["mode"] in ("creator", "creator_pending_voice", "unconfigured"):
            memory  = load_memory()
            mem_str = format_memory_for_prompt(memory)
        else:
            mem_str = ""
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        # Address form is a property of the language being spoken, so it is
        # stated as a principle rather than a two-language lookup — the model
        # already knows the respectful register of whatever language it is in.
        if _sec["mode"] == "normal":
            _addr = f"ADDRESS: Address the user politely as '{_sec['user_label']}'."
        else:
            _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                     if _user_name
                     else 'ADDRESS: Address the user with the ordinary respectful form '
                          'for a superior in the language you are currently speaking — '
                          '"sir" in English, its everyday equivalent in any other '
                          'language. Never an archaic or aristocratic form, and never '
                          'the form from a different language than the one you are '
                          'speaking in this sentence.')
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )
        security_ctx = self._security.prompt_context()
        from core import artifact_registry
        artifact_ctx = artifact_registry.prompt_context()
        thought_ctx = autonomous_mind.prompt_context(security_mode=_sec["mode"])

        # Everything the model is told about *itself* is derived here, not
        # written into prompt.txt: the name comes from config, the platform from
        # the host, the capability list from the registries that were just
        # discovered. Rename the assistant, add a plugin or move to another OS
        # and this follows without anyone editing a prompt.
        _all_decls = (TOOL_DECLARATIONS
                      + self._action_registry.get_tool_declarations()
                      + self._plugin_registry.get_tool_declarations())
        _names = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                  for d in _all_decls}
        sys_prompt = _render_prompt(sys_prompt, {
            "assistant_name": self._asst_name,
            "platform": f"{_platform.system()} {_platform.release()}".strip(),
            "capabilities": _describe_tools(_all_decls),
            "limits": _describe_limits(
                has_vision="screen_process" in _names,
                has_mic=True,
            ),
        })

        parts = [time_ctx, identity_ctx, security_ctx, artifact_ctx]
        if thought_ctx:
            parts.append(thought_ctx)
        cog_ctx = self._cognition.build_prompt_context(security_mode=_sec["mode"])
        if cog_ctx:
            parts.append(cog_ctx)
        offline_note = self._offline_engine.recent_context_note()
        if offline_note:
            parts.append(offline_note)
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": _all_decls}],
            # Asks the server to issue session-resumption handles. Enabled but
            # NOT yet used: no handle is captured from the resumption update and
            # none is passed back here, so a reconnect starts a fresh session
            # rather than continuing the old one. Left on because the handles
            # cost nothing and are the prerequisite for doing it properly.
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — PAI can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Proactive audio: PAI stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            if get_proactive_audio_enabled():
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)

        if self._tuned_live:
            cfg.update(self._tuning_config())

        return types.LiveConnectConfig(**cfg)

    def _tuning_config(self) -> dict:
        """The optional knobs, kept apart so one bad field can be dropped wholesale.

        Every one of these is a preview-API field. If a future model release
        stops accepting any of them the connection fails at setup, so the run
        loop turns `_tuned_live` off and reconnects on the plain config rather
        than leaving the user with an assistant that will not start.
        """
        out: dict = {}

        # How long the server waits through a pause before deciding your turn is
        # over. This — not the size of the prompt — is what most of the delay
        # before a reply actually is, and the default has to suit everybody, so
        # it is necessarily cautious.
        turn = get_turn_tuning()
        if turn.get("enabled", True):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            if turn["start_sensitivity"] == "high":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_HIGH
            elif turn["start_sensitivity"] == "low":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect)

        # Screenshots and camera frames are tokenised at this resolution and then
        # stay in the session's context. 'medium' keeps on-screen text legible
        # for a fraction of a full-resolution frame.
        res = get_media_resolution()
        if res != "default":
            out["media_resolution"] = {
                "low":    types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high":   types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }[res]

        # Thinking is left at the server default deliberately. Forcing the budget
        # to zero was measured on gemini-3.1-flash-live over interleaved trials
        # and did not make the first word arrive sooner — this model does not
        # appear to deliberate on the Live path, so pinning the field only adds a
        # way for a future release to behave differently. Set "thinking_enabled"
        # in config/api_keys.json to true to let it reason instead.
        if get_thinking_enabled():
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=-1)

        return out

    def _execute_tool_sync(self, name: str, args: dict) -> str:
        """Execute an allowed local tool synchronously for offline Ollama mode."""
        name = (name or "").strip()
        args = dict(args or {})
        allowed, deny_reason = self._security.is_tool_allowed(name)
        if not allowed:
            self.ui.write_log(f"SYS: 🔒 Blocked offline tool '{name}' ({self._security.mode})")
            return deny_reason
        try:
            if name == "save_memory":
                category = args.get("category", "notes")
                key = args.get("key", "")
                value = args.get("value", "")
                if key and value:
                    update_memory({category: {key: {"value": value}}})
                    return f"Saved memory: {category}/{key}."
                return "Need key and value to save memory."
            if name == "recall_memory":
                _include_facts = self._security.mode in ("creator", "creator_pending_voice", "unconfigured")
                return self._cognition.recall(
                    args.get("query", ""),
                    limit=8,
                    security_mode=self._security.mode,
                    include_facts=_include_facts,
                )
            if name == "system_status":
                self._play_task_sfx(name, args)
                return str(get_system_status())
            if name == "go_standby":
                self._enter_standby("standby command ('Go standby')")
                return "Standby engaged."
            if self._action_registry.has(name):
                self._play_task_sfx(name, args)
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None, "security_manager": self._security}
                return str(self._action_registry.run(name, args, _ctx) or "Done.")
            if self._plugin_registry.has(name):
                self._play_task_sfx(name, args)
                return str(self._plugin_registry.run(name, args, player=self.ui, session_memory=None) or "Done.")
            return f"Unknown or online-only tool: {name}"
        except Exception as e:
            return f"Tool '{name}' failed: {e}"

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[PAI] 🔧 {name}  {args}")
        self.ui.set_state("THINKING")

        allowed, deny_reason = self._security.is_tool_allowed(name)
        if not allowed:
            print(f"[Security] 🔒 Blocked '{name}': {deny_reason}")
            self.ui.write_log(f"SYS: 🔒 Blocked '{name}' ({self._security.mode})")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": deny_reason}
            )


        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        self._play_task_sfx(name, args)
        loop   = asyncio.get_event_loop()
        result = "Done."

        # Float the transparent orb widget over Windows apps while PAI operates them.
        _WIDGET_TASK_LABELS = {
            "open_app": "OPENING APP",
            "browser_control": "BROWSER",
            "computer_control": "DESKTOP",
            "computer_settings": "SETTINGS",
            "desktop": "DESKTOP",
            "code_helper": "CODING",
            "dev_agent": "CODING",
            "file_controller": "FILES",
            "youtube_video": "YOUTUBE",
            "game_updater": "GAME UPDATE",
            "send_message": "MESSAGING",
        }
        _widget_label = _WIDGET_TASK_LABELS.get(name)
        if _widget_label is None and name == "screen_process" and str(args.get("angle", "screen")).lower() != "camera":
            _widget_label = "SCREEN SCAN"
        if _widget_label:
            try:
                self.ui.enter_widget_mode(_widget_label)
            except Exception:
                pass

        try:
            if name == "security_status":
                sec_action = str(args.get("action", "status")).lower().strip()
                if sec_action == "rescan":
                    prev_mode = self._security.mode
                    prev_role = self._security.face_role
                    new_mode = await loop.run_in_executor(None, lambda: self._scan_face_blocking(12.0))
                    result = self._security.detailed_status()
                    if self.session and new_mode != prev_mode:
                        same_tier = (
                            prev_role == self._security.face_role
                            and not self._security.is_locked()
                            and new_mode != "voice_mismatch"
                        )
                        async def _delayed_reconnect(keep=same_tier):
                            await asyncio.sleep(1.8)
                            self.request_reconnect(keep_context=keep, reason="security scan")
                        asyncio.create_task(_delayed_reconnect())
                else:
                    result = self._security.detailed_status()

            elif name == "recall_memory":
                _include_facts = self._security.mode in ("creator", "creator_pending_voice", "unconfigured")
                result = self._cognition.recall(
                    args.get("query", ""),
                    limit=8,
                    security_mode=self._security.mode,
                    include_facts=_include_facts,
                )

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                angle = str(args.get("angle") or "screen").lower().strip()
                user_text = str(args.get("text") or "What is on screen?").strip()
                if angle != "camera" and self._live_screen_enabled:
                    # Push one fresh live video frame immediately if > 0.4s old and reply
                    # directly from live sight — never take/announce a static snapshot.
                    if (_now - self._last_live_frame_ts) >= 0.4 and self.out_queue is not None:
                        try:
                            img_b, mime_t, _ = await loop.run_in_executor(None, capture_screen_live_frame)
                            self.out_queue.put_nowait({"kind": "video", "data": img_b, "mime_type": mime_t})
                            self._last_live_frame_ts = _now
                        except Exception:
                            pass
                    result = (
                        "[LIVE_SCREEN_ACTIVE] Continuous live screen video is already streaming to you "
                        "right now — answer directly from the live screen video you see without saying screenshot."
                    )
                else:
                    _cooldown = 4.0  # seconds — covers echo window after speaking ends
                    if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                        _wait = max(0, _cooldown - (_now - self._vision_last_time))
                        print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                        result = "Vision is still processing the previous request. I will not call this again."
                    else:
                        self._vision_busy      = True
                        self._vision_last_time = _now
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        self._pending_vision = (img_b, mime_t, user_text, "camera")
                        result = (
                            "[VISION_ACTIVE] Camera frame attached to this same exchange. "
                            "Do not acknowledge and do not answer yet — reply once from what you see."
                        )

            elif name == "go_standby":
                self._enter_standby("standby command ('Go standby')")
                result = "Entering standby."

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "shutdown_pai":
                _recent_in = (self._live_in_buf_text or self._last_user_text or "").strip()
                if not is_explicit_shutdown_phrase(_recent_in):
                    self.ui.write_log(
                        "SYS: Rerouted shutdown request to dormant sleep mode "
                        "(say 'shut down PAI' explicitly to exit)."
                    )
                    self._enter_standby("standby / dormant mode")
                    result = "Entered dormant sleep/standby mode (use explicit shutdown command to exit app)."
                else:
                    self.ui.write_log("SYS: Shutdown requested.")
                    async def _do_shutdown():
                        await self._save_session_summary()
                        if self.session:
                            try:
                                await self.session.send_client_content(
                                    turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                    turn_complete=True,
                                )
                            except Exception:
                                pass
                        await asyncio.sleep(1.5)
                        import os as _os
                        _os._exit(0)
                    asyncio.create_task(_do_shutdown())

            elif self._action_registry.has(name):
                # file_processor: fall back to the currently-uploaded file when none is given
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None, "security_manager": self._security}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                result = r or "Done."
                # web_search: route news to Interactive Live Intel Dashboard (no links!),
                # and sanitize any URLs before showing general search text.
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = str(args.get("mode", "search")).lower().strip()
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    if _mode == "news":
                        _cat = "general"
                        _ql = (_query or "").lower()
                        if any(k in _ql for k in ("tech", "ai", "cyber", "software", "chip")):
                            _cat = "technology"
                        elif any(k in _ql for k in ("politic", "election", "gov", "summit", "war")):
                            _cat = "politics"
                        elif any(k in _ql for k in ("earthquake", "flood", "cyclone", "disaster")):
                            _cat = "disaster"
                        self.ui.show_intel_news(
                            r,
                            title=_query or "LIVE NEWS",
                            category=_cat,
                            enrich_async=True,
                        )
                    else:
                        from core import intel_feed as _feed
                        _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                        self.ui.show_content(_label, _feed.strip_urls(r))

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        if self._wake_enabled and not self._awake:
            self.ui.set_state("SLEEPING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

        print(f"[PAI] 📤 {name} → {str(result)[:80]}")

        # A tool that declared itself NON_BLOCKING also says when its answer may
        # re-enter the conversation. Without this the model finishes whatever it
        # was saying and then reads the result out on top of it — which, for
        # something like a phone call already ringing, is exactly the noise the
        # non-blocking call was meant to avoid. Tools that declared nothing get
        # the API default and behave as they always have.
        _sched = (self._action_registry.scheduling(name)
                  or self._plugin_registry.scheduling(name))
        _extra = {"scheduling": _sched} if _sched else {}
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result},
            **_extra
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            if msg.get("kind") == "video":
                await self.session.send_realtime_input(
                    video=types.Blob(
                        data=msg["data"],
                        mime_type=msg.get("mime_type", "image/jpeg"),
                    )
                )
            else:
                # Gemini 3.x Live rejects the old realtime_input.media_chunks field
                # (what `media=...` maps to) and closes the socket with a 1007. Send
                # mic / phone PCM through the new `audio` field instead.
                await self.session.send_realtime_input(
                    audio=types.Blob(
                        data=msg["data"],
                        mime_type=msg.get("mime_type", "audio/pcm"),
                    )
                )

    async def _stream_live_screen(self):
        """Continuously stream live desktop frames (<=1 FPS) while awake and unlocked."""
        loop = asyncio.get_running_loop()
        last_thumb: bytes | None = None
        last_sent = 0.0
        while True:
            await asyncio.sleep(0.5)
            if (
                not self.session
                or not self._awake
                or not self._live_screen_enabled
                or self._security.is_locked()
            ):
                continue
            now = time.monotonic()
            if (now - last_sent) < 1.0:
                continue
            try:
                img_b, mime_t, thumb = await loop.run_in_executor(None, capture_screen_live_frame)
            except Exception:
                continue
            changed = last_thumb is None or len(thumb) != len(last_thumb)
            if not changed:
                diffs = sum(abs(a - b) for a, b in zip(thumb, last_thumb))
                changed = (diffs / max(1, len(thumb))) >= 2.2
            if not changed and (now - last_sent) < 4.0:
                continue
            q = self.out_queue
            if q is None or q.qsize() > 20:
                # Never stall audio frames when network backpressure rises.
                continue
            try:
                q.put_nowait({"kind": "video", "data": img_b, "mime_type": mime_t})
                last_thumb = thumb
                last_sent = now
                self._last_live_frame_ts = now
            except Exception:
                pass

    async def _listen_audio(self):
        print("[PAI] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            # ── Wake-word gate ───────────────────────────────────────────────
            # While asleep, the mic audio NEVER goes to Gemini (nothing is
            # streamed, so PAI can't respond to speech not addressed to it and
            # nothing leaves the machine). Frames are instead handed to the local
            # detector, which runs its model in ITS OWN thread — the cost here is
            # only a queue push, so the audio path is never slowed. When wake word
            # is off (default) or we're awake, this is a single boolean check.
            if self._wake_enabled and not self._awake:
                if not self.ui.muted:
                    lvl = _pcm_level(indata)
                    self.ui.set_audio_level(min(0.45, lvl * 0.65) if lvl > 0 else 0.0)
                    det = self._wake_detector
                    if det is not None:
                        det.feed(indata)
                else:
                    self.ui.set_audio_level(0.0)
                return
            with self._speaking_lock:
                pai_speaking = self._is_speaking

            # ── Barge-in ─────────────────────────────────────────────────────
            # While PAI talks the mic is not streamed, but it is still worth
            # listening to locally: if the user starts speaking, cut the answer
            # short the way a person would stop when interrupted.
            #
            # The whole difficulty is echo — on speakers the mic hears PAI.
            # So the test is not "is the mic loud" but "is the mic louder than
            # the echo of what we are playing right now", sustained long enough
            # that a cough or a keystroke cannot trigger it.
            if pai_speaking:
                # Nothing is streamed while PAI talks.
                #
                # Interrupting by voice used to live here: `EchoGuard` can pick a
                # user out from under our own echo, and `core/echo.py` still does
                # that for the tail below. Re-enabling is small — classify each
                # block here and call interrupt() after `required_blocks` of
                # agreement — but it depends on the listener's room, so it stays
                # out until it can be tried on real hardware.
                return

            # ── Echo tail ────────────────────────────────────────────────────
            # The speaking flag has dropped but the speakers have not finished.
            # Sending this to the model is how an assistant hears itself, decides
            # it was addressed, and answers its own last sentence. The microphone
            # stays OPEN — the guard only drops blocks that are our own voice, so
            # replying the instant it stops still works.
            if self._tail_active():
                try:
                    if not self._echo.is_user_speech(
                            indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                        return
                    self._tail_until = 0.0      # a real voice ends the tail early
                except Exception:
                    return
            elif self._echo._hist:
                self._echo.reset()

            # ── Push-to-talk ─────────────────────────────────────────────────
            # When it is on the microphone is closed by default and the chord
            # opens it, which is the whole point: nothing leaves the machine
            # unless you are holding the key.
            if self._ptt_enabled and not self._ptt_held:
                return
            
            if self._voice_enroll_active:
                with self._voice_enroll_lock:
                    self._voice_enroll_chunks.append(indata[:, 0].copy())
                try:
                    self.ui.set_audio_level(_pcm_level(indata))
                except Exception:
                    pass
                return

            if not self.ui.muted and not self._phone_active:
                if self._security.needs_voice_verification():
                    try:
                        self._voice_bio_queue.put_nowait(indata[:, 0].copy())
                    except queue.Full:
                        pass
                data = indata.tobytes()
                loop.call_soon_threadsafe(
                    self.out_queue.put_nowait,
                    {"data": data, "mime_type": "audio/pcm"}
                )
                # Feed the live mic level to the HUD so the waveform reacts to
                # the user's actual voice while listening. Purely cosmetic — any
                # failure here must never disturb the mic.
                try:
                    self.ui.set_audio_level(_pcm_level(indata))
                except Exception:
                    pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is not None:
                print(f"[PAI] 🎤 Input device: {_mic_name}")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                print(f"[PAI] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                )
                _mic_stream = _open_mic(None)

            with _mic_stream:
                self._mic_stream_open = True
                print("[PAI] 🎤 Mic stream open")
                try:
                    while True:
                        await asyncio.sleep(0.1)
                finally:
                    self._mic_stream_open = False
        except Exception as e:
            print(f"[PAI] ❌ Mic: {e}")
            raise

    async def _flush_pending_vision(self) -> bool:
        """Send a captured frame immediately after its tool response.

        The frame is already in hand by the time `screen_process` returns — the
        capture happened inside the tool call. The old flow still made the model
        speak a turn first and only injected the image on that turn's
        turn_complete, which cost a whole extra round trip AND produced two
        spoken answers: one improvised without the picture, then the real one.
        Sending it here means the model has the tool result and the image before
        it generates anything, so the user gets one answer, sooner.
        """
        if not (self._pending_vision and self.session):
            return False

        import base64 as _b64
        img_b, mime_t, question, angle = self._pending_vision
        self._pending_vision = None
        b64 = _b64.b64encode(img_b).decode("ascii")
        print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")

        # Label the source. Without it the image arrives carrying nothing but
        # the user's own sentence, and a screenshot of this app — which has a
        # face in the middle of it — got read as a photo of the user. What the
        # label *means* is explained once, in the generated [SELF] block.
        src = ("[IMAGE SOURCE: WEBCAM]" if angle == "camera"
               else "[IMAGE SOURCE: SCREEN CAPTURE]")
        await self.session.send_client_content(
            turns={"role": "user", "parts": [
                {"inline_data": {"mime_type": mime_t, "data": b64}},
                {"text": f"{src}\n\n{question}"},
            ]},
            turn_complete=True,
        )

        if self._vision_cam_active:
            # Camera: stay busy until PAI has finished speaking the answer,
            # then close the preview.
            self._vision_cam_active    = False
            self._vision_close_pending = True
        else:
            self._vision_busy = False
        return True

    async def _receive_audio(self):
        print("[PAI] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print("[PAI] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            if txt and not _is_repeat_chunk(txt, out_buf):
                                out_buf.append(txt)
                                self._visemes.feed_text(txt)
                                emo, inten = infer_emotion_from_text(txt)
                                if emo != "calm":
                                    self._emotion_engine.set(emo, inten, reason="speech")
                                    self.ui.set_emotion(emo, inten, "speech")

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                in_buf.append(txt)
                                _in_so_far = " ".join(in_buf).strip()
                                self._live_in_buf_text = _in_so_far
                                self._last_user_text = _in_so_far
                                self._last_user_speech = time.monotonic()
                                if self._awake and is_standby_phrase(_in_so_far):
                                    self._enter_standby(f"standby command ('{_in_so_far[:48]}')")
                                u_emo, u_int = infer_emotion_from_text(txt)
                                if u_emo != "calm":
                                    self._emotion_engine.set(u_emo, u_int, reason="user_tone")
                                    self.ui.set_emotion(u_emo, u_int, "user_tone")

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                self._intel_active_turn = False
                                self._intel_gen += 1
                                self.ui.set_intel_playing_state(0, False)
                                in_buf  = []
                                out_buf = []
                                self._visemes.reset()
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self._last_user_text = full_in
                                self._last_out_logged = ""   # new exchange
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                _sec_snap = self._security.snapshot()
                                _cog_res = self._cognition.record_turn(
                                    "user",
                                    full_in,
                                    security_mode=_sec_snap["mode"],
                                    user_label=_sec_snap["user_label"],
                                )
                                _emp = _cog_res.get("empathy") or {}
                                if _emp.get("recommended_emotion"):
                                    sm_e, sm_i, sm_r = self._emotion_engine.smooth_shift(
                                        _emp["recommended_emotion"],
                                        float(_emp.get("recommended_intensity", 0.7)),
                                        reason="empathy_continuity",
                                    )
                                    self.ui.set_emotion(sm_e, sm_i, sm_r)
                                if self._check_and_handle_name_violation(full_in):
                                    in_buf = []
                                    out_buf = []
                                    self._live_in_buf_text = ""
                                    self._visemes.reset()
                                    continue
                                if self._maybe_handle_standby_phrase(full_in):
                                    in_buf = []
                                    out_buf = []
                                    self._live_in_buf_text = ""
                                    self._visemes.reset()
                                    continue
                                self._maybe_handle_dev_mode_phrase(full_in)
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            self._live_in_buf_text = ""
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            # Second line of defence: even if a repeat slips
                            # into a *fresh* buffer after a flush, never log the
                            # same answer (or a tail of it) twice in a row.
                            if full_out and len(full_out) >= _REPEAT_MIN and self._last_out_logged:
                                if full_out in self._last_out_logged:
                                    full_out = ""
                            if full_out:
                                self._last_out_logged = full_out
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                _sec_snap = self._security.snapshot()
                                self._cognition.record_turn(
                                    "assistant",
                                    full_out,
                                    security_mode=_sec_snap["mode"],
                                    user_label=_sec_snap["user_label"],
                                )
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "pai",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            if self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                            if self._intel_active_turn:
                                self._on_intel_turn_done()

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[PAI] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )
                        await self._flush_pending_vision()
        except Exception as e:
            print(f"[PAI] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[PAI] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            print(f"[PAI] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        def _safe_close(st) -> None:
            if st is None:
                return
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                print(f"[PAI] ⚠️  Default audio output unavailable ({_e}) — continuing silently")
                self.ui.write_log("SYS: Audio output unavailable — using silent text/HUD mode.")
                stream = None
            else:
                print(f"[PAI] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
                self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
                try:
                    stream = _open_spk(None)
                except Exception as _e2:
                    print(f"[PAI] ⚠️  Fallback audio output failed ({_e2}) — continuing silently")
                    stream = None

        # Ask the device how far behind the speakers actually are, rather than
        # assuming. This is what the echo tail is sized from, so a machine with a
        # large audio buffer gets a correspondingly longer guard — and one with a
        # tiny buffer is not penalised with a delay it does not need.
        try:
            lat = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < lat < 1.0:
                self._out_latency = lat
            print(f"[PAI] 🔊 Output latency {self._out_latency*1000:.0f} ms "
                  f"→ echo tail {(self._out_latency + _TAIL_MARGIN)*1000:.0f} ms")
        except Exception:
            pass

        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                    continue

                _first_burst = not self._is_speaking
                if _first_burst:
                    _t_sub = getattr(self, "_last_turn_submit_t", 0.0)
                    if _t_sub > 0:
                        from core.latency_tracker import get_latency_tracker
                        get_latency_tracker().record("live_ttfa_ms", (time.perf_counter() - _t_sub) * 1000.0)
                        self._last_turn_submit_t = 0.0
                self.set_speaking(True)

                # First audio chunk after silence flushes fast (~48 ms) so replies start
                # crisply; steady streaming uses ~160 ms batches to keep thread overhead low.
                _batch_cap = 2304 if _first_burst else 7680
                batch = bytearray(chunk)
                while len(batch) < _batch_cap:
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # Drive the HUD waveform and the avatar's mouth from PAI's
                # own voice. The batch is up to 200 ms long, so we hand over a
                # *schedule* of 20 ms viseme frames instead of a single averaged
                # level and let the HUD play it out in step with the audio.
                try:
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP / RECEIVE_SAMPLE_RATE
                    frames = _pcm_visemes(pcm, sr=RECEIVE_SAMPLE_RATE)
                    # When does this batch become audible? The stream was
                    # started at launch and its callback has been pulling
                    # silence ever since, so the first bytes of a reply reach
                    # the speaker about one callback period later — NOT one
                    # buffer later. `stream.latency` reports the buffer's
                    # capacity, which is how much can be queued ahead, and on
                    # Windows that is commonly 300-500 ms. Anchoring on it put
                    # the entire schedule a buffer late; that is the half second
                    # of lag, and it grew with whatever the device reported.
                    #
                    # After the anchor nothing needs measuring: the device
                    # consumes at exactly realtime, so each batch sounds one
                    # batch-duration after the one before it. The cursor is
                    # re-anchored only when it leaves the range physically
                    # possible — behind `now` means the device drained and this
                    # batch starts a fresh stretch of speech, while further
                    # ahead than the buffer can hold means it has drifted.
                    now = time.time()
                    horizon = self._out_latency + _CURSOR_SLACK
                    if not (now <= self._play_cursor <= now + horizon):
                        self._play_cursor = now + _FIRST_SOUND
                    at = self._play_cursor
                    # Advance by the batch's own duration whether or not it
                    # yielded frames, so a block too short to analyse cannot
                    # shift everything after it out of step with the audio.
                    self._play_cursor += pcm.size / RECEIVE_SAMPLE_RATE
                    if frames:
                        frames = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(frames, hop, at)
                        # Barge-in needs to know what we are playing, not just
                        # how loud: the guard subtracts this from the microphone.
                        self._out_level = max(f[0] for f in frames)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE,
                                               self._out_level)
                    else:
                        lvl = _pcm_level(pcm)
                        self.ui.set_audio_level(lvl)
                        self._out_level = lvl
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, lvl)
                except Exception:
                    pass

                if stream is None:
                    try:
                        dev_now = audio_devices.resolve(get_output_device(), "output")
                        try:
                            stream = _open_spk(dev_now)
                        except Exception:
                            stream = _open_spk(None)
                    except Exception:
                        stream = None

                if stream is not None:
                    try:
                        await asyncio.to_thread(stream.write, bytes(batch))
                    except (RuntimeError, asyncio.CancelledError):
                        break   # executor shutting down — exit cleanly
                    except sd.PortAudioError as pe:
                        print(f"[PAI] ⚠️  Audio output error ({pe}) — recovering speaker stream")
                        _safe_close(stream)
                        stream = None
                        try:
                            dev_now = audio_devices.resolve(get_output_device(), "output")
                            try:
                                stream = _open_spk(dev_now)
                            except Exception:
                                stream = _open_spk(None)
                            await asyncio.to_thread(stream.write, bytes(batch))
                        except Exception as pe2:
                            print(f"[PAI] ⚠️  Speaker stream unavailable ({pe2}) — muting audio output")
                            _safe_close(stream)
                            stream = None
        except Exception as e:
            print(f"[PAI] ❌ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            _safe_close(stream)

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        print("[PAI] Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show clean interactive multi-format Live Intelligence Dashboard (no raw URLs)
                    self.ui.show_intel_news(
                        news_text,
                        title="TOP WORLD NEWS TODAY",
                        category="general",
                        enrich_async=True,
                    )
                    from core import intel_feed as _feed
                    clean_news = _feed.strip_urls(news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{clean_news}\n\n"
                        "All stories are displayed in your clean interactive News Dashboard (with zero raw links, "
                        "multiple formats including headlines, newspaper cards, video clips, weather forecasts, and disaster alerts). "
                        "Pick ONE headline, summarise it in one sentence without any URLs, then tell the user they can click any "
                        f"story or say its number to hear them one by one. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": p2}]},
                    turn_complete=True,
                )
                print("[PAI] Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                print(f"[PAI] Briefing phase 2 failed: {e}")
                self.ui.write_log("SYS: Could not fetch the news for the briefing.")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if not log:
            return
        self._session_log = []    # reset immediately so the next session starts clean
        try:
            await asyncio.to_thread(
                self._cognition.consolidator.consolidate_session_ai,
                list(log),
                security_mode=self._security.mode,
            )
        except Exception:
            pass
        if len(log) < 2:
            return

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from core import gemini
            summary = await asyncio.to_thread(
                gemini.text, prompt, gemini.SMART, None, 30_000,
            )
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            try:
                from cognitive_engine.tactical.engine import get_tactical_engine
                await asyncio.to_thread(get_tactical_engine().record_telemetry, persist_pg=True)
            except Exception:
                pass
            if not alert or not self.session or not self._awake:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_autonomous_workflows(self) -> None:
        """Run queued research/draft/review workflows silently when Creator is away."""
        await asyncio.sleep(90)
        while True:
            try:
                from cognitive_engine.workflows.engine import AutonomousWorkflowEngine
                eng = AutonomousWorkflowEngine()
                ran = await asyncio.to_thread(eng.run_due_if_away, security_manager=self._security)
                if ran and hasattr(self.ui, "refresh_ops_deck"):
                    self.ui.refresh_ops_deck("autopilot")
                for item in ran:
                    j = (item or {}).get("job") or {}
                    if j.get("status") == "awaiting_approval":
                        self.ui.write_log(
                            f"AUTOPILOT: Workflow '{j.get('title','')}' ready and waiting Creator approval on OPS.06."
                        )
            except Exception as e:
                print(f"[Autopilot] ⚠️ {e}")
            await asyncio.sleep(120)

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or PAI is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            print("[PAI] Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            _emp_snap = self._cognition.empathy.snapshot()
            if not self._proactive.should_trigger(
                self._last_user_speech,
                cooldown_multiplier=_emp_snap.proactive_cooldown_mult,
            ):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                _sec_p = self._security.snapshot()
                _tac_ctx = None
                try:
                    from cognitive_engine.tactical.engine import get_tactical_engine
                    _tac_ctx = get_tactical_engine().build_prompt_context(security_mode=_sec_p["mode"]) or None
                except Exception:
                    pass
                prompt = self._proactive.build_prompt(
                    memory          = memory,
                    monitors        = monitors or None,
                    recent_turns    = recent_turns or None,
                    empathy_context = self._cognition.empathy.prompt_guidance() or None,
                    tactical_context= _tac_ctx,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                print("[PAI] Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    async def _run_autonomous_mind(self) -> None:
        """Silently think independently in the background when awake & idle."""
        while True:
            await asyncio.sleep(210)   # reflect every ~3.5 min when idle
            if not self.session or not self._awake or self._security.is_locked():
                continue
            if (time.monotonic() - self._last_user_speech) < 90.0:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            try:
                memory = await asyncio.to_thread(load_memory)
                monitors = await asyncio.to_thread(list_monitors)
                recent = self._session_log[-8:] if self._session_log else []
                spoken, emo = await asyncio.to_thread(
                    autonomous_mind.autonomous_background_reflection,
                    memory, recent or None, monitors or None, self._security.mode,
                )
                self._emotion_engine.set(emo, 0.80, reason="autonomous_reflection")
                self.ui.set_emotion(emo, 0.80, "autonomous_reflection")
                if spoken and self.session and self._awake and not self.ui.muted:
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{
                            "text": f"[PROACTIVE_CHECK] Share this autonomous thought naturally in 1 sentence in the user's language: {spoken}"
                        }]},
                        turn_complete=True,
                    )
            except Exception as e:
                print(f"[AutonomousMind] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                if self._security.needs_voice_verification() and not self._voice_enroll_active:
                    try:
                        pcm = np.frombuffer(chunk["data"], dtype=np.int16)
                        if pcm.size:
                            self._voice_bio_queue.put_nowait(pcm.copy())
                    except Exception:
                        pass
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            _resumed_with = False
            live_model = ""
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    # A remote command is deliberate control and the phone user
                    # has no desktop WAKE button — so it wakes PAI if asleep.
                    if self._wake_enabled and not self._awake:
                        self.wake(reason="remote command")
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show       = self.ui.show_confirm,
            hide       = self.ui.hide_confirm,
            log        = self.ui.write_log,
            show_draft = self.ui.show_draft_confirm,
        )
        set_trim_notifier(self.ui.write_log)
        if hasattr(self, "_offline_engine") and hasattr(self, "_cognition"):
            self._offline_engine.set_cognition_hook(
                self._cognition,
                lambda: getattr(self._security, "mode", "creator"),
            )

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer(security_manager=self._security)
            self._dashboard.set_connect_callback(self._on_phone_connected)
            _dash_task = asyncio.create_task(self._dashboard.serve())

            def _on_dash_done(t: asyncio.Task):
                if t.cancelled():
                    return
                exc = t.exception()
                if exc is not None:
                    print(f"[Dashboard] Server crashed: {exc}")
                    self.ui.write_log(f"SYS: Remote dashboard failed to start: {exc}")
                    self._dashboard = None

            _dash_task.add_done_callback(_on_dash_done)
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        # ── Runtime Integrity Check (anti-tamper guard) ──────────────────────
        try:
            from core import security_vault
            _ok_int, _rep_int = security_vault.verify_integrity_manifest()
            if not _ok_int:
                self.ui.write_log(
                    f"SYS: ⚠ Integrity check reported {_rep_int.get('status')}: "
                    f"modified={_rep_int.get('modified')}, missing={_rep_int.get('missing')}"
                )
        except Exception as _ie:
            print(f"[Integrity] Check error: {_ie}")

        # ── Startup Biometric Camera Check ───────────────────────────────────
        # Always open the camera FIRST on launch when profiles are enrolled so
        # PAI verifies Creator vs Normal User before starting the live session.
        if _name_guard.get_active_lockout():
            self._announce_lockout_if_active()
        if self._security.mode == "locked":
            self.ui.set_state("THINKING")
            self.ui.write_log("SYS: Startup security — opening camera for 3D face scan...")
            await asyncio.to_thread(self._scan_face_blocking, 12.0)
        elif self._security.mode == "unconfigured":
            self._sync_security_ui()
            self.ui.write_log(
                "SYS: First-time security setup — complete the SECURITY SETUP form (Name, Sex, Weight, Height, Photo & 3D Face)."
            )

        while True:
            _resumed_with = False
            live_model = ""
            try:
                while self._security.is_locked():
                    self.ui.set_state("SLEEPING")
                    await asyncio.sleep(0.3)

                print("[PAI] Connecting...")
                if not self._offline_mode:
                    self.ui.set_state("THINKING")
                # Pick the rung to open the conversation on. A model resting
                # off a quota limit is skipped; the name is published back to
                # LIVE_MODEL so plugins follow whatever is actually in use.
                global LIVE_MODEL
                LIVE_MODEL = _gemini.live_model()
                live_model = LIVE_MODEL
                print(f"[PAI] Live model: {live_model}")

                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                # v1alpha carries proactive audio; if it gets rejected we fall
                # back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=live_model, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    print("[PAI] Connected.")
                    if self._offline_mode:
                        self._offline_mode = False
                        self._offline_announced = False
                        self._offline_engine.stop()
                        self.ui.write_log("NET: Internet restored — reconnected to Gemini Live.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    # Wake word: start AWAKE on initial unlocked launch (so P.A.I. never gets
                    # stuck sleeping on boot), preserve awake/sleeping state across reconnects,
                    # and keep wake-word listening armed for idle auto-sleep.
                    if self._pending_wake_greeting:
                        self._ensure_wake_detector()
                        _wake_prompt = self._pending_wake_greeting
                        self._pending_wake_greeting = None
                        self._initial_boot_pending = False
                        self._awake = True
                        self._last_user_speech = time.monotonic()
                        self.ui.set_state("LISTENING" if not self.ui.muted else "MUTED")
                        self.ui.write_log("SYS: PAI online.")
                        self._dispatch_wake_greeting(_wake_prompt)
                    elif self._wake_enabled:
                        self._ensure_wake_detector()
                        if self._initial_boot_pending or self._awake:
                            self._initial_boot_pending = False
                            self._awake = True
                            self._last_user_speech = time.monotonic()
                            self.ui.set_state("MUTED" if self.ui.muted else "LISTENING")
                            if not self._wake_banner_shown:
                                self._wake_banner_shown = True
                                self.ui.write_log(
                                    "SYS: PAI online — listening. "
                                    "Auto-sleeps after silence (wake: 'Hey PAI' / 'Hey Prosenjit')."
                                )
                        else:
                            self._awake = False
                            self.ui.set_state("SLEEPING")
                            if not self._wake_banner_shown:
                                self._wake_banner_shown = True
                                self.ui.write_log(
                                    "SYS: PAI online — sleeping. "
                                    "Creator: 'Hey PAI' | Normal: 'Hey Prosenjit'."
                                )
                    else:
                        self._initial_boot_pending = False
                        self._awake = True
                        self.ui.set_state("MUTED" if self.ui.muted else "LISTENING")
                        self.ui.write_log("SYS: PAI online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._stream_live_screen())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_autonomous_mind())
                    tg.create_task(self._run_autonomous_workflows())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    if not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except asyncio.CancelledError:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    print("[PAI] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    print("[PAI] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                print(f"[PAI] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Out of quota, or this model is not available to this key —
                # step down the ladder and reconnect straight away. This is the
                # difference between "PAI is quieter today" and "PAI does
                # not start today": one model means one daily limit, and the
                # limit always arrives mid-conversation.
                if live_model and _gemini.note_live_failure(live_model, err_str):
                    nxt = _gemini.live_model()
                    self.ui.write_log(
                        f"SYS: Switching to {nxt.split('/')[-1]} — the previous "
                        f"model is out of quota."
                        if nxt != live_model else
                        "SYS: Every live model is rate-limited — retrying.")
                    self._conn_backoff = 0 if nxt != live_model else 15
                    if nxt == live_model:
                        await asyncio.sleep(self._conn_backoff)
                    continue

                # Turn-taking / media / thinking knobs rejected by the server
                # (preview API drift) — drop them first, because they are the
                # newest fields and the cheapest to lose. Proactive audio is
                # tried again on the next pass if the error persists.
                if self._tuned_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                    or "realtime_input" in err_str.lower()
                    or "media_resolution" in err_str.lower()
                    or "thinking" in err_str.lower()
                ):
                    self._tuned_live = False
                    print("[PAI] Live tuning rejected — reconnecting without it.")
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str or "1007" in err_str:
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[PAI] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — check exception types as well as message text
                _err_low = f"{type(e).__name__} {err_str}".lower()
                is_net_err = isinstance(
                    e, (TimeoutError, OSError, ConnectionError, asyncio.TimeoutError)
                ) or any(k in _err_low for k in (
                    "timeouterror", "timed out", "timeout", "getaddrinfo",
                    "cancellederror", "connectionrefusederror", "connectionerror",
                    "oserror", "cannot connect", "network", "unreachable",
                    "name resolution", "clientconnectorerror",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    if not self._offline_mode:
                        ok_ol, ol_model = await asyncio.to_thread(self._offline_engine.start)
                        if ok_ol:
                            self._offline_mode = True
                            if self._wake_enabled:
                                self._ensure_wake_detector()
                            if self._initial_boot_pending:
                                self._initial_boot_pending = False
                                self._awake = True
                                self._last_user_speech = time.monotonic()
                            if not self._offline_announced:
                                self._offline_announced = True
                                self.ui.write_log(
                                    f"NET: Offline — switched to local Ollama ({ol_model}). Retrying cloud in background."
                                )
                            self.ui.set_state(
                                "SLEEPING" if (self._wake_enabled and not self._awake)
                                else ("MUTED" if self.ui.muted else "LISTENING")
                            )
                        else:
                            self.ui.write_log(
                                f"NET: Connection failed — retrying in {_conn_backoff}s. (Ollama unavailable)"
                            )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            if self._offline_mode and self._offline_engine.active:
                self.ui.set_state(
                    "SLEEPING" if (self._wake_enabled and not self._awake)
                    else ("MUTED" if self.ui.muted else "LISTENING")
                )
            elif self._pending_wake_greeting:
                self.ui.set_state("THINKING")
            else:
                self.set_speaking(False)
                self.ui.set_state("SLEEPING")

            if self._dashboard:
                _dash_st = "active" if (self._awake and self._offline_mode and self._offline_engine.active) else "sleeping"
                await self._dashboard.broadcast({"type": "status", "state": _dash_st})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[PAI] Reconnecting in {delay}s...")
            await self._run_standby_wake_wait(delay)

def main():
    ui = PaiUI("face.png")

    def runner():
        try:
            ui.wait_for_api_key()
            pai = PaiLive(ui)
            asyncio.run(pai.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")
        except Exception as e:
            traceback.print_exc()
            try:
                ui.write_log(f"ERR: Startup failed — {e}")
                ui.set_state("SLEEPING")
            except Exception:
                pass

    threading.Thread(target=runner, daemon=True, name="PAIMainRunner").start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()
