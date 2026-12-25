"""Automated test suite for Approval-Gated Auto-Reply, Christmas Protocol,
DraftConfirmBanner HUD gate, and 3D Scan / Dev Mode sound effects.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_PAI_DIR = Path(__file__).resolve().parent.parent
if str(_PAI_DIR) not in sys.path:
    sys.path.insert(0, str(_PAI_DIR))

from core import auto_reply as ar
from core import confirm as confirm_gate
from core import gmail_channel as gc
from core import plugin_loader
from core import startup_sfx
from core import whatsapp_channel as wc


def _cfg(**overrides) -> dict:
    base = {
        "enabled": True,
        "quiet_hours": {"enabled": False, "start": "23:00", "end": "07:00"},
        "gmail": {
            "poll_seconds": 90,
            "label_after_reply": "PAI/replied",
            "query": "is:unread in:inbox newer_than:1d",
            "max_thread_messages": 5,
        },
        "whatsapp": {
            "route": "desktop-whatsapp-web",
            "browser_profile": "pai-whatsapp",
            "poll_seconds": 5,
            "groups": "notify-only",
        },
        "allowlist": [
            {"channel": "gmail", "contact": "alice@example.com", "persona": "prosun"},
            {"channel": "gmail", "contact": "@company.com", "persona": "formal"},
            {"channel": "whatsapp", "contact": "Riya", "persona": "pai"},
        ],
        "draft_keywords": ["otp", "password", "pin", "cvv", "payment link"],
    }
    base.update(overrides)
    return base


class TestPolicyFilter(unittest.TestCase):
    def test_ignores_disabled_and_outgoing(self):
        ev = ar.InboundMessage("gmail", "alice@example.com", "Alice", "t1", "m1", "Hey!")
        self.assertEqual(ar.evaluate_policy(ev, _cfg(enabled=False)).action, "ignore")
        ev_self = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "m2", "Hi", is_from_me=True)
        self.assertEqual(ar.evaluate_policy(ev_self, _cfg()).action, "ignore")

    def test_ignores_automated_noreply(self):
        ev = ar.InboundMessage("gmail", "no-reply@github.com", "GitHub", "t1", "m1", "Alert")
        dec = ar.evaluate_policy(ev, _cfg())
        self.assertEqual(dec.action, "ignore")
        self.assertEqual(dec.reason, "automated_or_noreply_sender")

    def test_sensitive_keywords_and_word_boundary(self):
        cfg = _cfg()
        ev_otp = ar.InboundMessage("gmail", "alice@example.com", "Alice", "t1", "m1", "Your OTP is 492817")
        self.assertEqual(ar.evaluate_policy(ev_otp, cfg).action, "notify_only")

        # 'pin' inside 'opinions' must NOT trigger false positive
        ev_ok = ar.InboundMessage("gmail", "alice@example.com", "Alice", "t1", "m2", "Would love your opinions today")
        dec = ar.evaluate_policy(ev_ok, cfg)
        self.assertEqual(dec.action, "draft")
        self.assertEqual(dec.persona, "prosun")

    def test_allowlist_domain_and_unlisted(self):
        cfg = _cfg()
        ev_dom = ar.InboundMessage("gmail", "hr@company.com", "HR", "t2", "m3", "Interview slot?")
        dec = ar.evaluate_policy(ev_dom, cfg)
        self.assertEqual(dec.action, "draft")
        self.assertEqual(dec.persona, "formal")

        ev_stranger = ar.InboundMessage("gmail", "random@unknown.org", "Stranger", "t3", "m4", "Hi")
        self.assertEqual(ar.evaluate_policy(ev_stranger, cfg).action, "ignore")

    def test_quiet_hours_wrap_midnight(self):
        cfg = _cfg(quiet_hours={"enabled": True, "start": "23:00", "end": "07:00"})
        ev = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "m5", "Awake?")
        self.assertEqual(ar.evaluate_policy(ev, cfg, now_dt=datetime(2026, 12, 26, 1, 30)).action, "queue_morning")
        self.assertEqual(ar.evaluate_policy(ev, cfg, now_dt=datetime(2026, 12, 26, 14, 0)).action, "draft")

    def test_whatsapp_group_notify_only(self):
        ev = ar.InboundMessage("whatsapp", "Family Group", "Family Group", "g1", "m6", "Dinner?", is_group=True)
        dec = ar.evaluate_policy(ev, _cfg())
        self.assertEqual(dec.action, "notify_only")
        self.assertEqual(dec.reason, "group_chat_notify_only")


class TestAuditAndDedupe(unittest.TestCase):
    def test_redacted_audit_and_dedupe_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            audit_p = Path(td) / "audit.jsonl"
            dedupe_p = Path(td) / "seen.json"
            ev = ar.InboundMessage("gmail", "alice@example.com", "Alice", "t1", "m99", "My OTP: 918273 pin=4321")
            ar.append_audit("drafted", ev, draft_text="Token Bearer secretToken12345", audit_path=audit_p)

            rows = ar.read_audit_log(10, audit_path=audit_p)
            self.assertEqual(len(rows), 1)
            raw = audit_p.read_text(encoding="utf-8")
            self.assertNotIn("918273", raw)
            self.assertNotIn("4321", raw)
            self.assertNotIn("secretToken12345", raw)
            self.assertIn("[REDACTED]", raw)

            d1 = ar.DedupeStore(dedupe_p)
            self.assertFalse(d1.has_seen("gmail", "m99"))
            d1.mark("gmail", "m99", "sent")

            # Simulated restart with fresh instance
            d2 = ar.DedupeStore(dedupe_p)
            self.assertTrue(d2.has_seen("gmail", "m99"))


class TestChristmasProtocol(unittest.TestCase):
    def test_verbatim_lines_and_reciprocal_pai_draft(self):
        expected_general = (
            "Seasonal protocol activated. This unit transmits Christmas greetings on behalf of the creator. "
            "May your systems remain stable, your battery remain charged, and your cake supply remain uninterrupted. "
            "Merry Christmas."
        )
        self.assertEqual(ar.CHRISTMAS_PROTOCOL_LINES["general"], expected_general)
        self.assertIn("one (1) Merry Christmas", ar.CHRISTMAS_PROTOCOL_LINES["friend"])
        self.assertIn("Distance noted", ar.CHRISTMAS_PROTOCOL_LINES["family"])
        self.assertIn("Reciprocal protocol engaged", ar.CHRISTMAS_PROTOCOL_LINES["reply"])

        ev = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "x1", "Merry Christmas PAI!")
        draft = ar.generate_reply_draft(ev, persona="pai")
        self.assertEqual(draft, ar.CHRISTMAS_PROTOCOL_LINES["reply"])


class TestGmailChannel(unittest.TestCase):
    def test_scopes_subject_and_threaded_mime(self):
        self.assertNotIn("https://mail.google.com/", gc.GMAIL_SCOPES)
        self.assertEqual(gc.normalize_reply_subject("Budget Q1"), "Re: Budget Q1")
        self.assertEqual(gc.normalize_reply_subject("Re: Budget Q1"), "Re: Budget Q1")

        mime = gc.build_threaded_reply_mime(
            to_addr="alice@example.com",
            subject="Budget Q1",
            body_text="Approved.",
            source_message_id="<msg1@mail.example.com>",
            source_references="<root@mail.example.com> <msg1@mail.example.com>",
            thread_id="thr_abc",
        )
        self.assertEqual(mime["threadId"], "thr_abc")
        self.assertTrue(gc.verify_gmail_recipient("alice@example.com", "Alice <ALICE@example.com>"))
        self.assertFalse(gc.verify_gmail_recipient("alice@example.com", "Bob <bob@example.com>"))

    def test_send_aborts_on_recipient_mismatch_and_sends_when_matched(self):
        sent_calls = []
        mod_calls = []

        class _FakeSvc:
            def __init__(self, from_hdr):
                self._from = from_hdr

            def users(self):
                svc = self

                class _Users:
                    def messages(self):
                        class _Msgs:
                            def get(self, **kw):
                                return types.SimpleNamespace(
                                    execute=lambda: {
                                        "payload": {
                                            "headers": [
                                                {"name": "From", "value": svc._from},
                                                {"name": "Subject", "value": "Hello"},
                                                {"name": "Message-ID", "value": "<id1@x>"},
                                            ]
                                        }
                                    }
                                )

                            def send(self, **kw):
                                sent_calls.append(kw)
                                return types.SimpleNamespace(execute=lambda: {"id": "sent_1"})

                            def modify(self, **kw):
                                mod_calls.append(kw)
                                return types.SimpleNamespace(execute=lambda: {})

                        return _Msgs()

                    def labels(self):
                        class _Labels:
                            def list(self, **kw):
                                return types.SimpleNamespace(execute=lambda: {"labels": [{"id": "LBL_1", "name": "PAI/replied"}]})

                        return _Labels()

                return _Users()

        ev = ar.InboundMessage("gmail", "alice@example.com", "Alice", "thr1", "m10", "Hey")

        ok_bad, msg_bad = gc.send_threaded_reply(_FakeSvc("Mallory <evil@attacker.io>"), ev, "Hi")
        self.assertFalse(ok_bad)
        self.assertIn("mismatch", msg_bad.lower())
        self.assertEqual(len(sent_calls), 0)

        ok_good, _ = gc.send_threaded_reply(_FakeSvc("Alice <alice@example.com>"), ev, "Hi back")
        self.assertTrue(ok_good)
        self.assertEqual(len(sent_calls), 1)
        self.assertEqual(len(mod_calls), 1)
        self.assertIn("UNREAD", mod_calls[0]["body"]["removeLabelIds"])


class TestWhatsAppAndApprovalGate(unittest.TestCase):
    def tearDown(self):
        confirm_gate.bind(None, None)

    def test_header_verification(self):
        self.assertTrue(wc.verify_whatsapp_header("Riya", "Riya Sharma"))
        self.assertFalse(wc.verify_whatsapp_header("Riya", "Rahul Verma"))
        self.assertFalse(wc.verify_whatsapp_header("Riya", ""))

    def test_headless_cancel_timeout_and_edit_confirm(self):
        sent: list[tuple[str, str]] = []

        def fake_sender(ev, text):
            sent.append((ev.contact_id, text))
            return True, f"Sent to {ev.contact_id}"

        with tempfile.TemporaryDirectory() as td:
            audit_p = Path(td) / "audit.jsonl"
            dedupe = ar.DedupeStore(Path(td) / "seen.json")
            ev = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "w1", "Meet at 6?")

            # 1. Headless mode -> must refuse & send nothing
            confirm_gate.bind(None, None)
            res_hl = ar.stage_draft_for_approval(ev, "Sure!", fake_sender, dedupe=dedupe, audit_path=audit_p)
            self.assertIn("nothing was sent", res_hl.lower())
            self.assertIn("hud", res_hl.lower())
            self.assertEqual(sent, [])

            # 2. User cancels -> sends nothing, records cancelled in dedupe & audit
            ev2 = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "w2", "Coffee?")
            shown_payloads: list[dict] = []
            confirm_gate.bind(
                show=lambda t, d: None,
                hide=lambda: None,
                log=lambda m: None,
                show_draft=lambda p: shown_payloads.append(p),
            )
            with patch.object(confirm_gate, "DRAFT_TIMEOUT_SECONDS", 2.0):
                res_cancel = ar.stage_draft_for_approval(ev2, "Yes!", fake_sender, dedupe=dedupe, audit_path=audit_p)
                self.assertIn("confirmation_pending", res_cancel.lower())
                self.assertEqual(len(shown_payloads), 1)
                confirm_gate.resolve(False)
                time.sleep(0.05)
            self.assertEqual(sent, [])
            self.assertTrue(dedupe.has_seen("whatsapp", "w2"))

            # 3. Timeout -> auto-cancels, sends nothing, marks expired in dedupe
            ev3 = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "w3", "Time?")
            with patch.object(confirm_gate, "DRAFT_TIMEOUT_SECONDS", 0.06):
                res_to = ar.stage_draft_for_approval(ev3, "At 7", fake_sender, dedupe=dedupe, audit_path=audit_p)
                self.assertIn("confirmation_pending", res_to.lower())
                time.sleep(0.20)
            self.assertEqual(sent, [])
            self.assertTrue(dedupe.has_seen("whatsapp", "w3"))

            # 4. User edits draft & clicks CONFIRM SEND -> sends edited text
            ev4 = ar.InboundMessage("whatsapp", "Riya", "Riya", "Riya", "w4", "Call?")
            with patch.object(confirm_gate, "DRAFT_TIMEOUT_SECONDS", 2.0):
                res_ok = ar.stage_draft_for_approval(ev4, "Call me", fake_sender, dedupe=dedupe, audit_path=audit_p)
                self.assertIn("confirmation_pending", res_ok.lower())
                confirm_gate.resolve(True, edited_text="Let's talk at 8pm")
                time.sleep(0.05)
            self.assertEqual(sent, [("Riya", "Let's talk at 8pm")])
            self.assertTrue(dedupe.has_seen("whatsapp", "w4"))
            statuses = [r["status"] for r in ar.read_audit_log(20, audit_path=audit_p)]
            self.assertIn("edited", statuses)
            self.assertIn("sent", statuses)


class TestHudAndPlugins(unittest.TestCase):
    def test_draft_confirm_banner_edit_send_and_cancel(self):
        from PyQt6.QtWidgets import QApplication
        import ui

        app = QApplication.instance() or QApplication([])
        payload = {
            "channel": "whatsapp",
            "recipient": "Riya",
            "persona": "pai",
            "incoming_text": "Merry Christmas PAI!",
            "draft_text": ar.CHRISTMAS_PROTOCOL_LINES["reply"],
            "timeout_s": 180,
        }
        banner = ui.DraftConfirmBanner(payload)
        banner.show()
        app.processEvents()

        # Render visual verification screenshot if scratch folder exists
        scratch_dir = Path(
            r"C:\Users\prosu\.gemini\antigravity\brain\d6e4acac-b9e8-4939-a035-84909b672550\scratch"
        )
        if scratch_dir.parent.exists():
            scratch_dir.mkdir(parents=True, exist_ok=True)
            banner.grab().save(str(scratch_dir / "draft_confirm_banner.png"))

        results: list[tuple[bool, str]] = []
        banner.answered.connect(lambda ok, txt: results.append((ok, txt)))

        # Initially locked; EDIT unlocks, edits text, CONFIRM SEND emits edited text
        self.assertTrue(banner._draft_edit.isReadOnly())
        banner._edit_btn.click()
        self.assertFalse(banner._draft_edit.isReadOnly())
        banner._draft_edit.setPlainText("Custom Christmas wish from Prosun")
        banner._send_btn.click()
        self.assertEqual(results, [(True, "Custom Christmas wish from Prosun")])

        banner._cancel_btn.click()
        self.assertEqual(results[-1], (False, ""))
        banner.close()

    def test_plugin_discovery_loads_auto_reply_plugins(self):
        res = plugin_loader.discover_plugins(_PAI_DIR / "plugins", set())
        self.assertTrue(res.has("gmail_reply"))
        self.assertTrue(res.has("whatsapp_reply"))
        records = res.list_for_ui()
        self.assertTrue(records and all(rec["valid"] for rec in records))
        decls = {d["name"] for d in res.get_tool_declarations()}
        self.assertIn("gmail_reply", decls)
        self.assertIn("whatsapp_reply", decls)


class TestSoundEffects(unittest.TestCase):
    def test_wav_assets_and_scan_dev_mode_sfx(self):
        sound_dir = _PAI_DIR / "sound"
        for fname in (
            "face_scan_sfx.wav",
            "dev_mode_sfx.wav",
            "dev_mode_off_sfx.wav",
            "wake_sfx.wav",
            "open_app_sfx.wav",
            "task_sfx.wav",
        ):
            p = sound_dir / fname
            self.assertTrue(p.is_file(), f"Missing SFX WAV: {p}")
            with wave.open(str(p), "rb") as wf:
                self.assertGreater(wf.getnframes(), 0)
                self.assertEqual(wf.getsampwidth(), 2)

        written_chunks: list[int] = []

        class _FakeStream:
            def __init__(self, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, data):
                written_chunks.append(len(data))

        fake_sd = types.SimpleNamespace(OutputStream=_FakeStream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}):
            stop_fn = startup_sfx.start_face_scan_sfx(pause_s=0.01)
            time.sleep(0.08)
            stop_fn()
            startup_sfx.play_dev_mode_sfx()
            startup_sfx.play_dev_mode_off_sfx()
            time.sleep(0.08)

        self.assertGreater(len(written_chunks), 0)


if __name__ == "__main__":
    unittest.main()
