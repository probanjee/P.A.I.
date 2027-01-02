"""
Dual-tier security policy & session manager for PAI.

Tiers:
  - Normal User : Verified at startup via 3D Face Recognition only.
                  Permitted lower-priority tasks (search, weather, media, reminders, etc.).
  - Creator     : Verified at startup via 3D Face Recognition AND verified passively
                  during natural speech via Text-Independent Voice Biometrics.
                  Full system, file, dev, messaging, and plugin privileges.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from core import biometrics
from core import name_guard

# Tools a verified Normal User (3D Face only) may invoke.
NORMAL_USER_TOOLS: frozenset[str] = frozenset({
    "web_search",
    "weather_report",
    "get_location",
    "video_player",
    "youtube_video",
    "flight_finder",
    "reminder",
    "system_status",
    "security_status",
    "open_app",
    "screen_process",
    "close_camera",
    "recall_memory",
    "holo_studio",
    "visual_intelligence",
    "cognition_control",
    "tactical_advisor",
    "autonomous_think",
})

# High-privilege tools strictly gated behind Creator (3D Face + Passive Voice).
# Any unknown tool / third-party plugin is also treated as Creator-only by default.
CREATOR_ONLY_TOOLS: frozenset[str] = frozenset({
    "file_controller",
    "file_processor",
    "computer_settings",
    "computer_control",
    "desktop_control",
    "browser_control",
    "send_message",
    "dev_agent",
    "code_helper",
    "game_updater",
    "manage_monitor",
    "save_memory",
    "undo",
    "shutdown_pai",
    "dev_mode",
    "iot_hub",
    "phone_call",
    "social_manager",
    "sales_tracker",
    "autonomous_workflows",
})


class SecurityManager:
    """Thread-safe session security state and privilege enforcement."""

    def __init__(self):
        self._lock = threading.RLock()
        self.mode: str = "unconfigured"
        self.user_label: str = "Unconfigured"
        self.face_verified: bool = False
        self.face_role: str = "none"         # "none" | "normal" | "creator"
        self.face_score: float = 0.0
        self.face_liveness: bool = False
        self.voice_verified: bool = False
        self.voice_score: float = 0.0
        self.voice_mismatch: bool = False
        self.last_checked_at: float = 0.0
        self.refresh_initial_state()

    def refresh_initial_state(self) -> str:
        """Determine starting state from stored enrollment profiles."""
        with self._lock:
            opts = biometrics.get_security_options()
            if not biometrics.has_any_profile():
                self.mode = "unconfigured"
                self.user_label = "No Biometrics Enrolled"
                self.face_verified = False
                self.face_role = "none"
                self.face_score = 0.0
                self.face_liveness = False
                self.voice_verified = False
                self.voice_score = 0.0
                self.voice_mismatch = False
                return self.mode

            if not opts["require_startup_auth"]:
                lock_info = name_guard.get_active_lockout()
                if lock_info:
                    self.mode = "locked"
                    self.user_label = f"Lockout ({lock_info.get('user_name', 'User')})"
                    self.face_verified = False
                    self.face_role = "none"
                    self.voice_verified = False
                    self.voice_mismatch = False
                    return self.mode
                self.mode = "normal"
                self.user_label = "Normal User (Startup Check Off)"
                self.face_verified = False
                self.face_role = "normal"
                self.voice_verified = False
                self.voice_mismatch = False
                return self.mode

            self.mode = "locked"
            self.user_label = "Locked — Scanning"
            self.face_verified = False
            self.face_role = "none"
            self.face_score = 0.0
            self.face_liveness = False
            self.voice_verified = False
            self.voice_score = 0.0
            self.voice_mismatch = False
            return self.mode

    def apply_face_result(
        self,
        matched: bool,
        role: str,
        name: str,
        score: float,
        liveness_ok: bool,
    ) -> str:
        """Update session tier from startup/manual 3D face scan."""
        with self._lock:
            self.last_checked_at = time.time()
            self.face_score = float(score)
            self.face_liveness = bool(liveness_ok)

            if not biometrics.has_any_profile():
                self.mode = "unconfigured"
                self.user_label = "No Biometrics Enrolled"
                return self.mode

            lock_info = name_guard.get_active_lockout()

            if matched and liveness_ok and role == "creator":
                self.face_verified = True
                self.face_role = "creator"
                self.voice_verified = False
                self.voice_mismatch = False
                self.voice_score = 0.0
                if lock_info and not biometrics.has_creator_voice():
                    name_guard.clear_lockout()
                self.mode = "creator_pending_voice"
                self.user_label = f"{name or 'Creator'}"
                return self.mode

            if lock_info:
                # Normal users & guests cannot unlock a violation lockout — Creator only.
                self.face_verified = False
                self.face_role = "none"
                self.voice_verified = False
                self.voice_mismatch = False
                self.mode = "locked"
                self.user_label = f"Lockout ({lock_info.get('user_name', name or 'User')})"
                return self.mode

            if matched and liveness_ok and role == "normal":
                self.face_verified = True
                self.face_role = "normal"
                self.voice_verified = False
                self.voice_mismatch = False
                self.mode = "normal"
                self.user_label = name or "Normal User"
                return self.mode

            opts = biometrics.get_security_options()
            if opts["allow_guest_as_normal"] and liveness_ok:
                self.face_verified = True
                self.face_role = "normal"
                self.voice_verified = False
                self.voice_mismatch = False
                self.mode = "normal"
                self.user_label = "Guest (Normal)"
                return self.mode

            self.face_verified = False
            self.face_role = "none"
            self.voice_verified = False
            self.voice_mismatch = False
            self.mode = "locked"
            self.user_label = "Unrecognized"
            return self.mode

    def apply_voice_result(self, matched: bool, score: float, mismatch_streak: int) -> tuple[str, bool]:
        """
        Update Creator passive voice status from natural speech.
        Returns (new_mode, state_changed).
        """
        with self._lock:
            prev = self.mode
            self.voice_score = float(score)

            if self.face_role != "creator" or not self.face_verified:
                return self.mode, False

            if matched:
                self.voice_verified = True
                self.voice_mismatch = False
                self.mode = "creator"
                name_guard.clear_lockout()
                return self.mode, (self.mode != prev)

            if mismatch_streak >= 3:
                self.voice_verified = False
                self.voice_mismatch = True
                self.mode = "voice_mismatch"
                return self.mode, (self.mode != prev)

            return self.mode, False

    def apply_creator_code_override(self) -> tuple[str, bool]:
        """Accept Creator 'code green' voice-fallback override.

        Only succeeds when the Creator's 3D face is already verified in this
        session (``creator_pending_voice``, ``voice_mismatch``, or ``creator``),
        so unverified strangers or Normal Users cannot bypass 3D face custody.
        Returns (new_mode, state_changed).
        """
        with self._lock:
            if not (self.face_verified and self.face_role == "creator"):
                return self.mode, False
            if self.mode not in ("creator_pending_voice", "voice_mismatch", "creator"):
                return self.mode, False
            prev = self.mode
            self.voice_verified = True
            self.voice_mismatch = False
            self.mode = "creator"
            name_guard.clear_lockout()
            return self.mode, (self.mode != prev)

    def apply_wake_tier(self, wake_role: str) -> tuple[str, bool]:
        """Apply privilege transition when woken by Creator or Normal User trigger.

        If a Normal User wakes PAI via 'Hey Prosenjit' while a Creator
        session was sleeping, safely drop active session privileges to 'normal'
        so Normal Users never inherit Creator access.
        Returns (new_mode, state_changed).
        """
        with self._lock:
            prev = self.mode
            if name_guard.get_active_lockout():
                self.mode = "locked"
                return self.mode, (self.mode != prev)
            if wake_role == "normal":
                if self.mode in ("creator", "creator_pending_voice", "voice_mismatch"):
                    self.face_verified = True
                    self.face_role = "normal"
                    self.voice_verified = False
                    self.voice_mismatch = False
                    self.mode = "normal"
                    self.user_label = "Normal User (Wake)"
                elif self.mode == "normal" and not self.user_label:
                    self.user_label = "Normal User"
                return self.mode, (self.mode != prev)
            return self.mode, False

    def is_locked(self) -> bool:
        with self._lock:
            return self.mode == "locked"

    def needs_voice_verification(self) -> bool:
        """True while Creator 3D face matched and passive voice verification is active."""
        with self._lock:
            return (
                self.face_verified
                and self.face_role == "creator"
                and biometrics.has_creator_voice()
                and self.mode in ("creator_pending_voice", "creator", "voice_mismatch")
            )

    def is_tool_allowed(self, tool_name: str) -> tuple[bool, str]:
        """Enforce Normal User vs Creator tool privileges."""
        with self._lock:
            if tool_name in ("close_camera", "physical_control"):
                return True, ""

            if self.mode == "unconfigured":
                return True, ""

            if self.mode == "locked":
                return False, (
                    "Access locked: 3D face verification has not passed yet. "
                    "Please look at the camera and run a face scan."
                )

            if self.mode == "creator":
                return True, ""

            if tool_name in NORMAL_USER_TOOLS:
                return True, ""

            if self.mode == "creator_pending_voice":
                if not biometrics.has_creator_voice():
                    return False, (
                        f"Creator voice biometrics is not enrolled yet. Please enroll "
                        f"Creator Voice in Setup -> Security & Biometrics before using '{tool_name}'."
                    )
                return False, (
                    f"Creator 3D face verified, waiting for passive voice verification "
                    f"before running '{tool_name}'. Please speak naturally for a couple "
                    f"of seconds so I can verify your voiceprint."
                )

            if self.mode == "voice_mismatch":
                return False, (
                    f"Security hold: passive voice check did not match the Creator "
                    f"voiceprint. '{tool_name}' is blocked until Creator voice is verified."
                )

            # mode == "normal"
            return False, (
                f"Access denied: '{tool_name}' is restricted to the Creator (requires "
                f"3D Face + Voice verification). You are currently signed in as Normal User."
            )

    def badge_info(self) -> tuple[str, str, str]:
        """Return (short_badge_text, color_key, tooltip_detail)."""
        with self._lock:
            if self.mode == "creator":
                return (
                    "SEC\nCREATOR",
                    "GREEN",
                    f"Creator verified (3D Face {self.face_score:.0%} + Passive Voice {self.voice_score:.0%})",
                )
            if self.mode == "creator_pending_voice":
                v_note = (
                    "listening for passive voice"
                    if biometrics.has_creator_voice()
                    else "Creator voice not enrolled"
                )
                return (
                    "SEC\nFACE OK",
                    "ACC",
                    f"Creator 3D Face verified ({self.face_score:.0%}) — {v_note}",
                )
            if self.mode == "normal":
                return (
                    "SEC\nNORMAL",
                    "PRI",
                    f"Normal User verified via 3D Face ({self.user_label}, {self.face_score:.0%}) — lower-priority mode",
                )
            if self.mode == "voice_mismatch":
                return (
                    "SEC\nVOICE !",
                    "RED",
                    f"Creator voice mismatch ({self.voice_score:.0%}) — Creator tools locked",
                )
            if self.mode == "locked":
                return (
                    "SEC\nLOCKED",
                    "RED",
                    "Session locked — unrecognized or missing 3D face",
                )
            return (
                "SEC\nSETUP",
                "TEXT_DIM",
                "No biometric profiles enrolled — open Setup -> Security & Biometrics",
            )

    def prompt_context(self) -> str:
        """Security summary injected into Gemini's system prompt."""
        with self._lock:
            bio_intro = (
                "BIOMETRIC ENGINE: PAI has built-in local 3D Face Recognition (MediaPipe 478-point 3D mesh) "
                "and Passive (Text-Independent) Voice Biometrics running on this computer. "
                "NEVER say you cannot recognize faces or voices — when asked 'who am I?', "
                "'can you recognize my voice?', or 'do you see my face?', ALWAYS call the "
                "`security_status` tool first and answer directly from its live biometric result.\n"
            )
            if self.mode == "creator":
                return (
                    "[SECURITY CONTEXT]\n"
                    f"{bio_intro}"
                    f"Active tier: CREATOR ({self.user_label}) — verified via BOTH 3D Face Recognition "
                    f"({self.face_score:.0%}) AND Passive Voice Biometrics ({self.voice_score:.0%}). "
                    "Full privileges granted.\n\n"
                )
            if self.mode == "creator_pending_voice":
                v_note = (
                    "passive voice verification is IN PROGRESS as the user speaks naturally"
                    if biometrics.has_creator_voice()
                    else "Creator voiceprint is not enrolled yet"
                )
                return (
                    "[SECURITY CONTEXT]\n"
                    f"{bio_intro}"
                    f"Active tier: CREATOR (3D Face verified at {self.face_score:.0%}; {v_note}). "
                    "Lower-priority tools are active; Creator-only tools require passive voice confirmation. "
                    "Call `security_status` if asked whether their voice has been recognized.\n\n"
                )
            if self.mode == "voice_mismatch":
                return (
                    "[SECURITY CONTEXT]\n"
                    f"{bio_intro}"
                    f"Active tier: RESTRICTED (Creator 3D face seen, but passive voice did NOT match "
                    f"Creator at {self.voice_score:.0%}). High-privilege tools are locked and the speaker "
                    "must NOT be treated as the verified Creator.\n"
                    "[NAME GUARD]: This speaker is NOT verified as Prosun Banerjee. If they call you by any "
                    "wrong name (Jarvis, Friday, Alexa, etc.) or call you 'PAI' instead of 'Prosenjit', "
                    "shift emotion to 'frustrated', deliver an icy cold slang reprimand to the speaker by name, "
                    "state you cannot tolerate such behavior, and shut down the system.\n\n"
                )
            if self.mode == "normal":
                return (
                    "[SECURITY CONTEXT]\n"
                    f"{bio_intro}"
                    f"Active tier: NORMAL USER ('{self.user_label}') — verified via 3D Face Recognition ONLY "
                    f"({self.face_score:.0%}). Passive voice biometrics is NOT used for normal users. "
                    f"IMPORTANT: This person is a Normal User ('{self.user_label}'), NOT the Creator "
                    "(Prosun Banerjee). Do NOT call them Prosun Banerjee, do NOT say they are your creator, "
                    "and only perform lower-priority tasks.\n"
                    f"[NAME GUARD]: If '{self.user_label}' calls you by any incorrect name (Jarvis, Friday, Alexa, "
                    "Siri, etc.) or calls you 'PAI' instead of 'Prosenjit', immediately exhibit frustration "
                    "('frustrated' emotion), reply in your coldest slang directly addressing '{self.user_label}' "
                    "by name stating you cannot tolerate such behavior, and shut down the whole system.\n\n"
                )
            if self.mode == "locked":
                return (
                    "[SECURITY CONTEXT]\n"
                    f"{bio_intro}"
                    "Active tier: LOCKED — 3D Face verification failed or is pending. All tools are blocked.\n\n"
                )
            return (
                "[SECURITY CONTEXT]\n"
                f"{bio_intro}"
                "Active tier: UNCONFIGURED — no Creator biometric profile is enrolled yet. "
                "Suggest enrolling 3D Face and Voice under Setup -> Security & Biometrics.\n\n"
            )

    def detailed_status(self) -> str:
        """Human-readable live biometric status returned by the `security_status` tool."""
        with self._lock:
            profs = biometrics.list_profiles()
            cr = profs.get("creator") or {}
            normals = [u["name"] for u in (profs.get("normal_users") or [])]
            return (
                f"Security tier: {self.mode} | Identity label: {self.user_label} | "
                f"3D Face verified: {self.face_verified} (role={self.face_role}, score={self.face_score:.0%}, liveness={self.face_liveness}) | "
                f"Passive Voice verified: {self.voice_verified} (score={self.voice_score:.0%}, mismatch={self.voice_mismatch}) | "
                f"Enrolled Creator: face_samples={cr.get('face_samples', 0)}, voice_windows={cr.get('voice_samples', 0)} | "
                f"Enrolled Normal Users: {', '.join(normals) if normals else 'none'}"
            )

    def is_visual_permission_allowed(
        self,
        permission: str,
        *,
        zero_cost_mode: bool = True,
        cloud_authorized: bool = False,
    ) -> tuple[bool, str]:
        """Granular visual capability gate respecting ZERO_COST_MODE and biometric tier."""
        from visual_engine.permissions import check_visual_permission

        with self._lock:
            dec = check_visual_permission(
                self,
                permission,
                zero_cost_mode=zero_cost_mode,
                cloud_authorized=cloud_authorized,
            )
            return dec.allowed, dec.reason

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "mode": self.mode,
                "user_label": self.user_label,
                "face_verified": self.face_verified,
                "face_role": self.face_role,
                "face_score": self.face_score,
                "face_liveness": self.face_liveness,
                "voice_verified": self.voice_verified,
                "voice_score": self.voice_score,
                "voice_mismatch": self.voice_mismatch,
            }
