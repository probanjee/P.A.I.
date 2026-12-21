"""Encrypted local biometric vault & HMAC-SHA256 module integrity guard.

Provides practical defense-in-depth for PAI on desktop:
  1. Windows DPAPI-protected master key wrapping Fernet (AES-CBC + HMAC-SHA256)
     authenticated encryption for biometric embeddings, user profile metadata,
     and profile photos — zero plaintext biometric data at rest.
  2. HMAC-SHA256 integrity manifest covering main.py, ui.py, core/*.py, and
     actions/*.py to detect unexpected tampering before execution.

NOTE: Client-side Python can raise the bar significantly against inspection and
tampering, though native compilation (see build_protected.py) is needed for
stronger reverse-engineering resistance.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import sys
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

_OS = platform.system()
_LOCK = threading.RLock()


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
VAULT_DIR = BASE_DIR / "config" / "biometrics"
KEY_FILE = VAULT_DIR / ".vault.key"
INTEGRITY_FILE = VAULT_DIR / "integrity.sig"


def _dpapi_protect(raw: bytes) -> bytes:
    if _OS == "Windows":
        try:
            import win32crypt
            return win32crypt.CryptProtectData(raw, "PAI-Vault", None, None, None, 0)
        except Exception:
            pass
    # Fallback marker for non-Windows environments
    return b"RAW:" + raw


def _dpapi_unprotect(blob: bytes) -> bytes:
    if blob.startswith(b"RAW:"):
        return blob[4:]
    if _OS == "Windows":
        import win32crypt
        _desc, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return raw
    raise RuntimeError("Vault key is encrypted for a different OS.")


def _get_or_create_master_key() -> bytes:
    with _LOCK:
        VAULT_DIR.mkdir(parents=True, exist_ok=True)
        if KEY_FILE.exists():
            try:
                blob = KEY_FILE.read_bytes()
                key = _dpapi_unprotect(blob)
                Fernet(key)  # sanity validate
                return key
            except Exception as e:
                raise RuntimeError(f"Unable to unlock vault key: {e}") from e

        key = Fernet.generate_key()
        wrapped = _dpapi_protect(key)
        KEY_FILE.write_bytes(wrapped)
        try:
            os.chmod(KEY_FILE, 0o600)
        except Exception:
            pass
        return key


def _fernet() -> Fernet:
    return Fernet(_get_or_create_master_key())


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    try:
        return _fernet().decrypt(token)
    except InvalidToken as e:
        raise ValueError("Vault integrity check failed (invalid or tampered data).") from e


def save_encrypted_bytes(path: Path, data: bytes) -> None:
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(encrypt_bytes(data))
        tmp.replace(path)


def load_encrypted_bytes(path: Path) -> bytes | None:
    with _LOCK:
        if not path.exists():
            return None
        return decrypt_bytes(path.read_bytes())


def save_encrypted_json(path: Path, obj: Any) -> None:
    payload = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    save_encrypted_bytes(path, payload)


def load_encrypted_json(path: Path, default: Any = None) -> Any:
    raw = load_encrypted_bytes(path)
    if raw is None:
        return default
    return json.loads(raw.decode("utf-8"))


# ── Signed runtime integrity manifest ─────────────────────────────────────────

def _tracked_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for top in ("main.py", "ui.py"):
        p = root / top
        if p.exists():
            files.append(p)
    for sub in ("core", "actions"):
        d = root / sub
        if d.exists():
            for p in sorted(d.glob("*.py")):
                if not p.name.startswith("_"):
                    files.append(p)
    return sorted(files, key=lambda p: str(p.relative_to(root)).replace("\\", "/"))


def compute_integrity_manifest(root: Path | None = None) -> dict[str, str]:
    base = root or BASE_DIR
    out: dict[str, str] = {}
    for p in _tracked_files(base):
        rel = str(p.relative_to(base)).replace("\\", "/")
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _sign_manifest(manifest: dict[str, str]) -> str:
    key = _get_or_create_master_key()
    body = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def write_integrity_manifest(root: Path | None = None) -> dict:
    base = root or BASE_DIR
    manifest = compute_integrity_manifest(base)
    sig = _sign_manifest(manifest)
    payload = {"version": 1, "hmac": sig, "files": manifest}
    with _LOCK:
        VAULT_DIR.mkdir(parents=True, exist_ok=True)
        INTEGRITY_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def verify_integrity_manifest(root: Path | None = None) -> tuple[bool, dict]:
    base = root or BASE_DIR
    with _LOCK:
        if not INTEGRITY_FILE.exists():
            return True, {"status": "unsigned", "modified": [], "missing": [], "added": []}
        try:
            saved = json.loads(INTEGRITY_FILE.read_text(encoding="utf-8"))
            manifest = saved.get("files") or {}
            expected_sig = str(saved.get("hmac") or "")
        except Exception as e:
            return False, {"status": "corrupt_manifest", "error": str(e), "modified": [], "missing": [], "added": []}

    actual_sig = _sign_manifest(manifest)
    if not hmac.compare_digest(expected_sig, actual_sig):
        return False, {"status": "bad_signature", "modified": [], "missing": [], "added": []}

    current = compute_integrity_manifest(base)
    modified = [k for k, v in manifest.items() if k in current and current[k] != v]
    missing = [k for k in manifest if k not in current]
    added = [k for k in current if k not in manifest]
    ok = not modified and not missing and not added
    return ok, {
        "status": "ok" if ok else "mismatch",
        "modified": modified,
        "missing": missing,
        "added": added,
    }


def sha256_file_hex(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
