"""Free forever RFC 3261 SIP + RFC 3550 RTP bidirectional voice transport (iPhone Linphone CallKit)."""
from __future__ import annotations

import hashlib
import os
import queue
import random
import re
import socket
import ssl
import struct
import threading
import time
import uuid
from typing import Any

import numpy as np

from core.telephony.android_hfp_bridge import CallTransport
from core.telephony.audio_utils import (
    collect_queue_utterance,
    load_telephony_config,
    pcm16_to_ulaw,
    resample_pcm16,
    tts_to_pcm16,
    ulaw_to_pcm16,
)

_STUN_MAGIC_COOKIE = 0x2112A442
_SIP_URI_BODY_RE = re.compile(
    r"^[A-Za-z0-9._+\-=]+@(?:localhost|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?::\d{1,5})?$"
)


def normalize_sip_uri(raw: str, default_domain: str = "sip.linphone.org") -> str:
    txt = (raw or "").strip()
    if not txt or any(ch.isspace() for ch in txt):
        return ""
    has_prefix = txt.lower().startswith("sip:")
    body = txt[4:] if has_prefix else txt
    if not body or "sip:" in body.lower():
        return ""
    if "@" not in body:
        if not has_prefix or not default_domain:
            return ""
        body = f"{body}@{default_domain}"
    if body.count("@") != 1 or not _SIP_URI_BODY_RE.fullmatch(body):
        return ""
    return f"sip:{body}"


def _local_route_ip(target_host: str = "8.8.8.8") -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.8)
        s.connect((target_host, 5060))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def discover_public_rtp_endpoint(
    sock: socket.socket,
    stun_host: str = "stun.l.google.com",
    stun_port: int = 19302,
    timeout_s: float = 1.2,
) -> tuple[str, int]:
    """Pure-stdlib STUN Binding Request returning ``(public_ip, mapped_port)`` on UDP socket."""
    tx_id = os.urandom(12)
    req = struct.pack("!HHI12s", 0x0001, 0, _STUN_MAGIC_COOKIE, tx_id)
    prev_to = sock.gettimeout()
    try:
        sock.settimeout(timeout_s)
        sock.sendto(req, (stun_host, stun_port))
        data, _ = sock.recvfrom(1024)
        if len(data) < 20:
            raise ValueError("short STUN reply")
        msg_type, msg_len, cookie, r_tx = struct.unpack("!HHI12s", data[:20])
        if msg_type != 0x0101 or cookie != _STUN_MAGIC_COOKIE or r_tx != tx_id:
            raise ValueError("invalid STUN header")
        pos = 20
        end = min(len(data), 20 + msg_len)
        while pos + 4 <= end:
            atype, alen = struct.unpack("!HH", data[pos:pos + 4])
            val = data[pos + 4:pos + 4 + alen]
            if atype == 0x0020 and alen >= 8 and val[1] == 0x01:
                xport = struct.unpack("!H", val[2:4])[0] ^ (_STUN_MAGIC_COOKIE >> 16)
                xip_raw = struct.unpack("!I", val[4:8])[0] ^ _STUN_MAGIC_COOKIE
                return socket.inet_ntoa(struct.pack("!I", xip_raw)), xport
            if atype == 0x0001 and alen >= 8 and val[1] == 0x01:
                port = struct.unpack("!H", val[2:4])[0]
                ip = socket.inet_ntoa(val[4:8])
                return ip, port
            pos += 4 + ((alen + 3) & ~3)
    except Exception:
        pass
    finally:
        try:
            sock.settimeout(prev_to)
        except Exception:
            pass
    _, local_port = sock.getsockname()[:2]
    return _local_route_ip(stun_host), int(local_port)


def _parse_digest_challenge(hdr_value: str) -> dict[str, str]:
    body = re.sub(r"^Digest\s+", "", (hdr_value or "").strip(), flags=re.I)
    out: dict[str, str] = {}
    for m in re.finditer(r'([A-Za-z0-9_\-]+)=("([^"]*)"|([^,\s]+))', body):
        out[m.group(1).lower()] = m.group(3) if m.group(3) is not None else (m.group(4) or "")
    return out


def _build_digest_auth(
    *,
    method: str,
    uri: str,
    username: str,
    password: str,
    challenge: dict[str, str],
) -> str:
    realm = challenge.get("realm", "")
    nonce = challenge.get("nonce", "")
    qop = challenge.get("qop", "")
    opaque = challenge.get("opaque", "")
    ha1 = hashlib.md5(f"{username}:{realm}:{password}".encode("utf-8")).hexdigest()
    ha2 = hashlib.md5(f"{method}:{uri}".encode("utf-8")).hexdigest()
    cnonce = uuid.uuid4().hex[:12]
    nc = "00000001"
    if "auth" in qop.split(","):
        resp = hashlib.md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}".encode("utf-8")).hexdigest()
        hdr = (
            f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
            f'uri="{uri}", response="{resp}", algorithm=MD5, qop=auth, nc={nc}, cnonce="{cnonce}"'
        )
    else:
        resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode("utf-8")).hexdigest()
        hdr = (
            f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
            f'uri="{uri}", response="{resp}", algorithm=MD5'
        )
    if opaque:
        hdr += f', opaque="{opaque}"'
    return hdr


def _parse_sip_message(raw_text: str) -> dict[str, Any]:
    head, _, body = raw_text.partition("\r\n\r\n")
    lines = head.split("\r\n")
    start_line = lines[0] if lines else ""
    headers: dict[str, list[str]] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers.setdefault(k.strip().lower(), []).append(v.strip())
    status_code = 0
    is_request = False
    method = ""
    if start_line.startswith("SIP/2.0"):
        parts = start_line.split(" ", 2)
        if len(parts) >= 2 and parts[1].isdigit():
            status_code = int(parts[1])
    elif "SIP/2.0" in start_line:
        is_request = True
        method = start_line.split(" ", 1)[0].strip().upper()
    return {
        "start_line": start_line,
        "status": status_code,
        "is_request": is_request,
        "method": method,
        "headers": headers,
        "body": body,
    }


def _parse_sdp_audio(sdp: str, fallback_ip: str = "") -> tuple[str, int]:
    ip = fallback_ip
    port = 0
    m_ip = re.search(r"^c=IN\s+IP4\s+([^\r\n\s]+)", sdp or "", re.M)
    if m_ip:
        ip = m_ip.group(1).strip()
    m_au = re.search(r"^m=audio\s+(\d+)\s+RTP/AVP", sdp or "", re.M)
    if m_au:
        port = int(m_au.group(1))
    return ip, port


def preflight_sip_check(config_path=None) -> dict[str, Any]:
    """Honest preflight check for free SIP VoIP (e.g. sip.linphone.org + iPhone CallKit)."""
    cfg = load_telephony_config(config_path)
    srv = str(cfg.get("sip_server") or "").strip()
    user = str(cfg.get("sip_username") or "").strip()
    pwd = str(cfg.get("sip_password") or "").strip()
    raw_tgt = str(cfg.get("sip_default_target") or "").strip()
    tgt = normalize_sip_uri(raw_tgt, str(cfg.get("sip_domain") or srv))
    port = int(cfg.get("sip_port") or 5060)
    proto = str(cfg.get("sip_transport") or "udp").lower()

    missing: list[str] = []
    setup_steps: list[str] = []
    if not srv:
        missing.append("sip_server missing")
    if not user or not pwd:
        missing.append("Free SIP credentials (sip_username / sip_password) not configured")
        setup_steps.append(
            "Install free Linphone on iPhone, create 2 free accounts on sip.linphone.org (1 for iPhone, 1 for PAI), "
            "and click [SETUP / SIP] in OPS.06 CALLS."
        )
    if raw_tgt and not tgt:
        missing.append(f"iPhone destination SIP URI invalid ({raw_tgt!r} — expected sip:username@sip.linphone.org)")
        setup_steps.append("Open [SETUP] in OPS.06 CALLS and replace iPhone Target SIP URI with a clean sip:username@sip.linphone.org address.")
    elif not tgt:
        missing.append("iPhone destination SIP URI (sip_default_target e.g. sip:boss@sip.linphone.org) not set")
        setup_steps.append("Save your iPhone Linphone SIP address as sip_default_target.")

    return {
        "ready": bool(srv and user and pwd and tgt),
        "sip_server": srv,
        "sip_port": port,
        "sip_transport": proto,
        "sip_username": user,
        "sip_default_target": tgt,
        "missing": missing,
        "setup_steps": setup_steps,
    }


class SipVoipTransport(CallTransport):
    """RFC 3261 SIP + RFC 3550 PCMU RTP transport ($0 forever with sip.linphone.org)."""

    name = "sip_voip"

    def __init__(self, cfg: dict[str, Any] | None = None):
        self._cfg = dict(cfg or load_telephony_config())
        self._sip_sock: socket.socket | None = None
        self._rtp_sock: socket.socket | None = None
        self._rx_thread: threading.Thread | None = None
        self._rtp_thread: threading.Thread | None = None
        self._rx_pcm_q: queue.Queue[bytes] = queue.Queue(maxsize=600)
        self._msg_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        self._tx_lock = threading.Lock()
        self._active = False
        self._answered = False
        self._call_id = ""
        self._local_tag = ""
        self._remote_tag = ""
        self._cseq = 1
        self._branch = ""
        self._target_uri = ""
        self._remote_rtp: tuple[str, int] | None = None
        self._local_ip = "127.0.0.1"
        self._sip_local_port = 0
        self._rtp_pub_ip = "127.0.0.1"
        self._rtp_pub_port = 0
        self._rtp_seq = random.randint(100, 30000)
        self._rtp_ts = random.randint(1000, 900000)
        self._rtp_ssrc = random.randint(1, 0x7FFFFFFE)
        self._routes: list[str] = []
        self._to_hdr = ""
        self._from_hdr = ""
        self._last_invite_auth = ""

    def _open_sockets(self) -> tuple[str, int]:
        srv = str(self._cfg.get("sip_server") or "sip.linphone.org").strip()
        port = int(self._cfg.get("sip_port") or 5060)
        proto = str(self._cfg.get("sip_transport") or "udp").lower()
        self._local_ip = _local_route_ip(srv)

        if proto in ("tcp", "tls"):
            raw = socket.create_connection((srv, port), timeout=6.0)
            if proto == "tls":
                ctx = ssl.create_default_context()
                self._sip_sock = ctx.wrap_socket(raw, server_hostname=srv)
            else:
                self._sip_sock = raw
            self._sip_sock.settimeout(0.5)
            self._sip_local_port = int(self._sip_sock.getsockname()[1])
        else:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind(("0.0.0.0", 0))
            s.settimeout(0.5)
            s.connect((srv, port))
            self._sip_sock = s
            self._sip_local_port = int(s.getsockname()[1])

        rtp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rtp.bind(("0.0.0.0", 0))
        rtp.settimeout(0.25)
        self._rtp_sock = rtp
        self._rtp_pub_ip, self._rtp_pub_port = discover_public_rtp_endpoint(rtp)
        return srv, port

    def _proto_label(self) -> str:
        proto = str(self._cfg.get("sip_transport") or "udp").upper()
        return proto if proto in ("UDP", "TCP", "TLS") else "UDP"

    def _send_sip(self, raw: str) -> None:
        if not self._sip_sock:
            return
        self._sip_sock.sendall(raw.encode("utf-8"))

    def _build_sdp(self) -> str:
        ip = self._rtp_pub_ip or self._local_ip
        p = int(self._rtp_pub_port or 0)
        return (
            "v=0\r\n"
            f"o=PAI {int(time.time())} {int(time.time())} IN IP4 {ip}\r\n"
            "s=PAI Live Call\r\n"
            f"c=IN IP4 {ip}\r\n"
            "t=0 0\r\n"
            f"m=audio {p} RTP/AVP 0 101\r\n"
            "a=rtpmap:0 PCMU/8000\r\n"
            "a=rtpmap:101 telephone-event/8000\r\n"
            "a=ptime:20\r\n"
            "a=sendrecv\r\n"
        )

    def _format_req(
        self,
        *,
        method: str,
        req_uri: str,
        cseq: int,
        to_hdr: str,
        body: str = "",
        auth_header: tuple[str, str] | None = None,
        extra_routes: list[str] | None = None,
        branch_override: str | None = None,
    ) -> str:
        branch = branch_override or f"z9hG4bK-{uuid.uuid4().hex[:14]}"
        self._branch = branch
        proto = self._proto_label()
        user = str(self._cfg.get("sip_username") or "pai").strip()
        dom = str(self._cfg.get("sip_domain") or self._cfg.get("sip_server") or "sip.linphone.org").strip()
        contact = f"<sip:{user}@{self._local_ip}:{self._sip_local_port};transport={proto.lower()}>"
        hdrs = [
            f"{method} {req_uri} SIP/2.0",
            f"Via: SIP/2.0/{proto} {self._local_ip}:{self._sip_local_port};rport;branch={branch}",
            "Max-Forwards: 70",
            f"From: {self._from_hdr}",
            f"To: {to_hdr}",
            f"Call-ID: {self._call_id}",
            f"CSeq: {cseq} {method}",
            f"Contact: {contact}",
            "User-Agent: PAI-PiDell-SIP/1.0",
        ]
        for rt in (extra_routes or []):
            hdrs.append(f"Route: {rt}")
        if auth_header:
            hdrs.append(f"{auth_header[0]}: {auth_header[1]}")
        if method == "REGISTER":
            hdrs.append("Expires: 120")
        if body:
            hdrs.append("Content-Type: application/sdp")
        hdrs.append(f"Content-Length: {len(body.encode('utf-8'))}")
        return "\r\n".join(hdrs) + "\r\n\r\n" + body

    def _sip_rx_loop(self) -> None:
        proto = self._proto_label()
        buf = bytearray()
        while self._active and self._sip_sock is not None:
            try:
                data = self._sip_sock.recv(8192)
                if not data:
                    break
            except socket.timeout:
                continue
            except Exception:
                break

            if proto == "UDP":
                msg = _parse_sip_message(data.decode("utf-8", errors="ignore"))
                self._handle_incoming_sip(msg)
            else:
                buf.extend(data)
                while True:
                    sep = buf.find(b"\r\n\r\n")
                    if sep == -1:
                        break
                    head = bytes(buf[:sep]).decode("utf-8", errors="ignore")
                    m_len = re.search(r"(?:^|\r\n)Content-Length:\s*(\d+)", head, re.I)
                    clen = int(m_len.group(1)) if m_len else 0
                    total = sep + 4 + clen
                    if len(buf) < total:
                        break
                    raw_msg = bytes(buf[:total]).decode("utf-8", errors="ignore")
                    del buf[:total]
                    self._handle_incoming_sip(_parse_sip_message(raw_msg))

    def _handle_incoming_sip(self, msg: dict[str, Any]) -> None:
        if msg.get("is_request") and msg.get("method") == "BYE":
            hdrs = msg["headers"]
            via = hdrs.get("via", [""])[0]
            from_h = hdrs.get("from", [self._to_hdr])[0]
            to_h = hdrs.get("to", [self._from_hdr])[0]
            cid = hdrs.get("call-id", [self._call_id])[0]
            cs = hdrs.get("cseq", [f"{self._cseq} BYE"])[0]
            ok = "\r\n".join([
                "SIP/2.0 200 OK",
                f"Via: {via}",
                f"From: {from_h}",
                f"To: {to_h}",
                f"Call-ID: {cid}",
                f"CSeq: {cs}",
                "Content-Length: 0",
            ]) + "\r\n\r\n"
            try:
                self._send_sip(ok)
            except Exception:
                pass
            self._active = False
            return
        try:
            self._msg_q.put_nowait(msg)
        except queue.Full:
            pass

    def _rtp_rx_loop(self) -> None:
        while self._active and self._rtp_sock is not None:
            try:
                pkt, addr = self._rtp_sock.recvfrom(4096)
            except socket.timeout:
                continue
            except Exception:
                break
            if len(pkt) < 12:
                continue
            if self._remote_rtp is None:
                self._remote_rtp = addr
            pt = pkt[1] & 0x7F
            cc = pkt[0] & 0x0F
            hdr_len = 12 + 4 * cc
            if len(pkt) <= hdr_len:
                continue
            payload = pkt[hdr_len:]
            if pt == 0:
                pcm8 = ulaw_to_pcm16(payload)
                pcm16 = resample_pcm16(pcm8, 8000, 16000)
                if pcm16.size:
                    try:
                        self._rx_pcm_q.put_nowait(pcm16.tobytes())
                    except queue.Full:
                        try:
                            self._rx_pcm_q.get_nowait()
                            self._rx_pcm_q.put_nowait(pcm16.tobytes())
                        except Exception:
                            pass

    def _maybe_register(self) -> tuple[bool, str]:
        if not self._cfg.get("sip_register", True):
            return True, "Skipped REGISTER"
        dom = str(self._cfg.get("sip_domain") or self._cfg.get("sip_server") or "sip.linphone.org").strip()
        user = str(self._cfg.get("sip_username") or "").strip()
        pwd = str(self._cfg.get("sip_password") or "").strip()
        req_uri = f"sip:{dom}"
        orig_to = self._to_hdr
        self._to_hdr = f"<sip:{user}@{dom}>"
        cseq = self._cseq
        self._cseq += 1
        self._send_sip(self._format_req(method="REGISTER", req_uri=req_uri, cseq=cseq, to_hdr=self._to_hdr))
        deadline = time.monotonic() + 5.0
        authed = False
        while time.monotonic() < deadline:
            try:
                msg = self._msg_q.get(timeout=0.5)
            except queue.Empty:
                continue
            st = int(msg.get("status") or 0)
            if st in (401, 407) and not authed:
                authed = True
                h_key = "www-authenticate" if st == 401 else "proxy-authenticate"
                o_key = "Authorization" if st == 401 else "Proxy-Authorization"
                chal = _parse_digest_challenge((msg["headers"].get(h_key) or [""])[0])
                auth_v = _build_digest_auth(method="REGISTER", uri=req_uri, username=user, password=pwd, challenge=chal)
                cseq2 = self._cseq
                self._cseq += 1
                self._send_sip(
                    self._format_req(
                        method="REGISTER", req_uri=req_uri, cseq=cseq2, to_hdr=self._to_hdr, auth_header=(o_key, auth_v)
                    )
                )
            elif 200 <= st < 300:
                self._to_hdr = orig_to
                return True, "SIP REGISTER OK"
            elif st >= 400:
                self._to_hdr = orig_to
                return False, f"SIP REGISTER rejected ({st} {msg.get('start_line', '')})"
        self._to_hdr = orig_to
        return True, "SIP REGISTER soft-timeout (proceeding)"

    def dial(self, phone_number: str) -> tuple[bool, str]:
        self._cfg = dict(load_telephony_config())
        chk = preflight_sip_check()
        dom = str(self._cfg.get("sip_domain") or self._cfg.get("sip_server") or "sip.linphone.org").strip()
        target = normalize_sip_uri(phone_number, dom) or chk.get("sip_default_target", "")
        if not self._cfg.get("sip_username") or not self._cfg.get("sip_password"):
            return False, "SIP not configured: " + "; ".join(chk["missing"])
        if not target:
            return False, f"No valid SIP target URI resolved from {phone_number!r}."

        user = str(self._cfg.get("sip_username") or "").strip()
        self._target_uri = target
        self._call_id = f"{uuid.uuid4().hex[:16]}@{self._cfg.get('sip_server') or 'pai'}"
        self._local_tag = uuid.uuid4().hex[:10]
        self._remote_tag = ""
        self._from_hdr = f"<sip:{user}@{dom}>;tag={self._local_tag}"
        self._to_hdr = f"<{target}>"
        self._answered = False
        self._routes = []
        self._remote_rtp = None

        try:
            self._open_sockets()
        except Exception as e:
            return False, f"SIP socket error: {e}"

        self._active = True
        self._rx_thread = threading.Thread(target=self._sip_rx_loop, daemon=True, name="PAI_SIP_RX")
        self._rx_thread.start()

        ok_reg, reg_msg = self._maybe_register()
        if not ok_reg:
            self.hangup()
            return False, reg_msg

        self._rtp_thread = threading.Thread(target=self._rtp_rx_loop, daemon=True, name="PAI_RTP_RX")
        self._rtp_thread.start()

        sdp = self._build_sdp()
        cseq = self._cseq
        self._cseq += 1
        self._send_sip(self._format_req(method="INVITE", req_uri=target, cseq=cseq, to_hdr=self._to_hdr, body=sdp))
        return True, f"Calling {target} via free SIP ({self._cfg.get('sip_server')})"

    def wait_for_answer(self, timeout_s: float = 25.0) -> tuple[bool, str]:
        deadline = time.monotonic() + max(3.0, float(timeout_s))
        user = str(self._cfg.get("sip_username") or "").strip()
        pwd = str(self._cfg.get("sip_password") or "").strip()
        authed = False
        inv_branch = self._branch
        while time.monotonic() < deadline and self._active:
            try:
                msg = self._msg_q.get(timeout=0.35)
            except queue.Empty:
                continue
            st = int(msg.get("status") or 0)
            hdrs = msg["headers"]
            if st in (100, 180, 183):
                continue
            if st in (401, 407) and not authed:
                authed = True
                # ACK challenge response per RFC 3261 section 17.1.1.3 (same branch + server To tag)
                cseq_ack = max(1, self._cseq - 1)
                ack_to = (hdrs.get("to") or [self._to_hdr])[0]
                self._send_sip(
                    self._format_req(
                        method="ACK",
                        req_uri=self._target_uri,
                        cseq=cseq_ack,
                        to_hdr=ack_to,
                        branch_override=inv_branch,
                    )
                )
                h_key = "www-authenticate" if st == 401 else "proxy-authenticate"
                o_key = "Authorization" if st == 401 else "Proxy-Authorization"
                chal = _parse_digest_challenge((hdrs.get(h_key) or [""])[0])
                auth_v = _build_digest_auth(method="INVITE", uri=self._target_uri, username=user, password=pwd, challenge=chal)
                cseq2 = self._cseq
                self._cseq += 1
                self._send_sip(
                    self._format_req(
                        method="INVITE",
                        req_uri=self._target_uri,
                        cseq=cseq2,
                        to_hdr=self._to_hdr,
                        body=self._build_sdp(),
                        auth_header=(o_key, auth_v),
                    )
                )
                inv_branch = self._branch
                continue
            if 200 <= st < 300:
                to_vals = hdrs.get("to") or []
                if to_vals:
                    self._to_hdr = to_vals[0]
                    m_tag = re.search(r"tag=([^;\s]+)", to_vals[0], re.I)
                    if m_tag:
                        self._remote_tag = m_tag.group(1)
                self._routes = list(reversed(hdrs.get("record-route") or []))
                r_ip, r_port = _parse_sdp_audio(msg.get("body", ""), str(self._cfg.get("sip_server") or ""))
                if r_ip and r_port:
                    self._remote_rtp = (r_ip, r_port)
                ack_cseq = self._cseq - 1
                m_c = re.search(r"(\d+)\s+INVITE", (hdrs.get("cseq") or [""])[0])
                if m_c:
                    ack_cseq = int(m_c.group(1))
                self._send_sip(
                    self._format_req(
                        method="ACK",
                        req_uri=self._target_uri,
                        cseq=ack_cseq,
                        to_hdr=self._to_hdr,
                        extra_routes=self._routes,
                    )
                )
                self._answered = True
                return True, f"Answered on {self._target_uri}"
            if st >= 400:
                cseq_ack = max(1, self._cseq - 1)
                ack_to = (hdrs.get("to") or [self._to_hdr])[0]
                try:
                    self._send_sip(
                        self._format_req(
                            method="ACK",
                            req_uri=self._target_uri,
                            cseq=cseq_ack,
                            to_hdr=ack_to,
                            branch_override=inv_branch,
                        )
                    )
                except Exception:
                    pass
                reason = str(msg.get("start_line") or st)
                if st in (404, 480, 503):
                    return False, (
                        f"SIP call rejected ({reason}) — verify Linphone app on iPhone is signed into {self._target_uri}."
                    )
                return False, f"SIP call rejected ({reason})"
        return False, "Timed out waiting for SIP/Linphone answer."

    def speak(self, text: str, language: str = "English") -> None:
        if not self._active or self._rtp_sock is None or not self._remote_rtp:
            return
        pcm8, _ = tts_to_pcm16(text, language=language, target_sr=8000)
        if pcm8.size == 0:
            return
        ulaw = pcm16_to_ulaw(pcm8)
        frame_bytes = 160  # 20 ms at 8000 Hz PCMU
        t0 = time.monotonic()
        with self._tx_lock:
            idx = 0
            pkt_i = 0
            while idx < len(ulaw) and self._active:
                chunk = ulaw[idx:idx + frame_bytes]
                if len(chunk) < frame_bytes:
                    chunk = chunk + (b"\xff" * (frame_bytes - len(chunk)))
                hdr = struct.pack(
                    "!BBHII",
                    0x80,
                    0,
                    self._rtp_seq & 0xFFFF,
                    self._rtp_ts & 0xFFFFFFFF,
                    self._rtp_ssrc & 0xFFFFFFFF,
                )
                try:
                    self._rtp_sock.sendto(hdr + chunk, self._remote_rtp)
                except Exception:
                    break
                self._rtp_seq = (self._rtp_seq + 1) & 0xFFFF
                self._rtp_ts = (self._rtp_ts + frame_bytes) & 0xFFFFFFFF
                idx += frame_bytes
                pkt_i += 1
                target_t = t0 + pkt_i * 0.02
                rem = target_t - time.monotonic()
                if rem > 0:
                    time.sleep(rem)

    def listen(self, timeout_s: float = 9.0) -> tuple[bytes, int]:
        return collect_queue_utterance(
            self._rx_pcm_q,
            is_active_fn=lambda: self._active,
            timeout_s=timeout_s,
            sr=16000,
        )

    def hangup(self) -> None:
        was_active = self._active
        self._active = False
        if was_active and self._sip_sock is not None and self._target_uri:
            try:
                method = "BYE" if self._answered else "CANCEL"
                cseq = self._cseq if method == "BYE" else max(1, self._cseq - 1)
                if method == "BYE":
                    self._cseq += 1
                self._send_sip(
                    self._format_req(
                        method=method,
                        req_uri=self._target_uri,
                        cseq=cseq,
                        to_hdr=self._to_hdr,
                        extra_routes=self._routes if method == "BYE" else None,
                    )
                )
            except Exception:
                pass
        for s in (self._sip_sock, self._rtp_sock):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self._sip_sock = None
        self._rtp_sock = None
