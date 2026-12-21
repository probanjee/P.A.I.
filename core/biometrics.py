"""
Biometric security engines for PAI:
  1. 3D Face Recognition + Depth/Liveness check using MediaPipe FaceLandmarker (478 3D landmarks).
  2. Passive (Text-Independent) Voice Biometrics using spectral/MFCC/prosodic speaker embeddings.
  3. Local profile persistence under config/biometrics/profiles.json (git-ignored).

Security tiers:
  - Normal User : verified via 3D Face Recognition only (lower-priority tasks).
  - Creator     : verified via 3D Face Recognition at startup + Passive Voice Biometrics
                  from natural conversation (full privileges).
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np

try:
    import cv2
    _CV2 = True
except ImportError:
    _CV2 = False

try:
    from scipy.fft import dct as _scipy_dct
    _SCIPY_DCT = True
except ImportError:
    _SCIPY_DCT = False


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR       = _base_dir()
BIOMETRICS_DIR = BASE_DIR / "config" / "biometrics"
PROFILES_PATH   = BIOMETRICS_DIR / "profiles.json"   # legacy plaintext (auto-migrated)
VAULT_PATH      = BIOMETRICS_DIR / "profiles.vault"  # DPAPI + Fernet encrypted store
PHOTOS_DIR      = BIOMETRICS_DIR / "photos"
MODEL_PATH      = BIOMETRICS_DIR / "face_landmarker.task"
_MODEL_URL     = (
    "https://storage.googleapis.com/mediapipe-models/"
    "face_landmarker/face_landmarker/float16/1/face_landmarker.task"
)

_STORE_LOCK = threading.RLock()

# ── Rigid 3D structural landmark indices (MediaPipe 468/478 topology) ─────────
# Chosen across rigid bone/cartilage structures (eye corners, nose bridge/tip/alar,
# forehead/glabella, cheekbones, temples, jawline/chin) while excluding eyelid
# margins and inner lip rings that deform heavily during speech/blinking.
_LEFT_EYE_CORNERS  = (33, 133)
_RIGHT_EYE_CORNERS = (362, 263)
_FOREHEAD_IDX      = 10
_CHIN_IDX          = 152
_NOSE_TIP_IDX      = 1

_STRUCTURAL_INDICES: tuple[int, ...] = (
    # Eyes (inner/outer corners + upper orbital ridge)
    33, 133, 159, 145, 362, 263, 386, 374,
    # Brows
    70, 63, 105, 66, 107, 300, 293, 334, 296, 336,
    # Nose bridge, tip, alar base
    168, 6, 197, 195, 5, 4, 1, 98, 327, 49, 279,
    # Forehead / glabella
    10, 151, 9,
    # Cheekbones / temples
    234, 454, 127, 356, 50, 280, 116, 345,
    # Jawline / chin / mouth corners
    152, 175, 199, 172, 397, 136, 365, 58, 288, 61, 291,
)

# Facial contours for live HUD scan overlay
_HUD_CONTOURS: tuple[tuple[int, ...], ...] = (
    (10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288,
     397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136,
     172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109, 10),   # face oval
    (168, 6, 197, 195, 5, 4, 1, 2),                                 # nose bridge
    (70, 63, 105, 66, 107),                                         # left brow
    (336, 296, 334, 293, 300),                                      # right brow
    (33, 160, 158, 133, 153, 144, 33),                              # left eye
    (362, 385, 387, 263, 373, 380, 362),                            # right eye
)

# Face matching thresholds (calibrated against 3D Procrustes RMSD in IOD units)
FACE_RMSD_THRESHOLD       = 0.088
FACE_SCORE_THRESHOLD      = 0.50
FACE_MIN_DEPTH_PROTRUSION = 0.12   # flat 2D printouts have collapsed Z depth


# ── Local profile store ──────────────────────────────────────────────────────

def _default_store() -> dict:
    return {
        "version": 1,
        "require_startup_auth": True,
        "allow_guest_as_normal": False,
        "creator": None,
        "normal_users": {},
    }


def _photo_vault_path(role: str, name: str = "creator") -> Path:
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in (name or "user").strip().lower())
    stem = "creator" if role == "creator" else f"normal_{safe or 'user'}"
    return PHOTOS_DIR / f"{stem}.photo.vault"


def load_profiles() -> dict:
    """Load encrypted biometric store, transparently migrating legacy profiles.json."""
    from core import security_vault
    with _STORE_LOCK:
        base = _default_store()
        if VAULT_PATH.exists():
            try:
                data = security_vault.load_encrypted_json(VAULT_PATH, default=base)
                if isinstance(data, dict):
                    base.update(data)
                    if not isinstance(base.get("normal_users"), dict):
                        base["normal_users"] = {}
                    return base
            except Exception as e:
                print(f"[Biometrics] Vault read error: {e}")
                return base
        if PROFILES_PATH.exists():
            try:
                data = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    base.update(data)
                    if not isinstance(base.get("normal_users"), dict):
                        base["normal_users"] = {}
                    save_profiles(base)
                    try:
                        PROFILES_PATH.unlink()
                    except Exception:
                        pass
                    return base
            except Exception:
                return base
        return base


def save_profiles(data: dict) -> None:
    from core import security_vault
    with _STORE_LOCK:
        BIOMETRICS_DIR.mkdir(parents=True, exist_ok=True)
        security_vault.save_encrypted_json(VAULT_PATH, data)


def is_first_time_setup() -> bool:
    """True only when PAI has never had any user biometric profile enrolled."""
    return not has_any_profile()


def save_user_profile_meta(
    role: str,
    name: str,
    sex: str = "",
    weight: str = "",
    height: str = "",
    photo_bytes: Optional[bytes] = None,
) -> dict:
    """Save encrypted user identity metadata + optional photo for holographic card."""
    from core import security_vault
    clean_name = (name or ("Creator" if role == "creator" else "User")).strip()
    meta = {
        "name": clean_name,
        "sex": (sex or "").strip(),
        "weight": (weight or "").strip(),
        "height": (height or "").strip(),
    }
    with _STORE_LOCK:
        p = load_profiles()
        if role == "creator":
            c = p.get("creator") if isinstance(p.get("creator"), dict) else {}
            c.update(meta)
            if photo_bytes:
                pp = _photo_vault_path("creator", "creator")
                security_vault.save_encrypted_bytes(pp, photo_bytes)
                c["photo_vault"] = pp.name
            c["updated_at"] = datetime.now().isoformat(timespec="seconds")
            p["creator"] = c
        else:
            nu = p.get("normal_users") if isinstance(p.get("normal_users"), dict) else {}
            u = nu.get(clean_name) if isinstance(nu.get(clean_name), dict) else {}
            u.update(meta)
            if photo_bytes:
                pp = _photo_vault_path("normal", clean_name)
                security_vault.save_encrypted_bytes(pp, photo_bytes)
                u["photo_vault"] = pp.name
            u["updated_at"] = datetime.now().isoformat(timespec="seconds")
            nu[clean_name] = u
            p["normal_users"] = nu
        save_profiles(p)
    return list_profiles()


def get_profile_card(
    role: str,
    name: str = "",
    face_score: float = 0.0,
    voice_score: float = 0.0,
) -> dict:
    """Return profile details + decrypted photo bytes for the holographic ID card."""
    from core import security_vault
    p = load_profiles()
    entry: dict = {}
    if role == "creator" and isinstance(p.get("creator"), dict):
        entry = p["creator"]
    elif role == "normal":
        nu = p.get("normal_users") or {}
        if name in nu and isinstance(nu[name], dict):
            entry = nu[name]
    photo_bytes = None
    pv_name = str(entry.get("photo_vault") or "").strip()
    if pv_name:
        try:
            photo_bytes = security_vault.load_encrypted_bytes(PHOTOS_DIR / pv_name)
        except Exception:
            photo_bytes = None
    return {
        "role": role,
        "name": entry.get("name") or name or ("Creator" if role == "creator" else "User"),
        "sex": entry.get("sex", ""),
        "weight": entry.get("weight", ""),
        "height": entry.get("height", ""),
        "face_score": float(face_score),
        "voice_score": float(voice_score),
        "photo_bytes": photo_bytes,
    }


def has_creator_face() -> bool:
    c = load_profiles().get("creator")
    return bool(isinstance(c, dict) and c.get("face_embeddings"))


def has_creator_voice() -> bool:
    c = load_profiles().get("creator")
    return bool(isinstance(c, dict) and c.get("voice_embeddings"))


def has_any_profile() -> bool:
    p = load_profiles()
    return has_creator_face() or bool(p.get("normal_users"))


def get_security_options() -> dict:
    p = load_profiles()
    return {
        "require_startup_auth":  bool(p.get("require_startup_auth", True)),
        "allow_guest_as_normal": bool(p.get("allow_guest_as_normal", False)),
    }


def set_security_options(
    require_startup_auth: Optional[bool] = None,
    allow_guest_as_normal: Optional[bool] = None,
) -> dict:
    with _STORE_LOCK:
        p = load_profiles()
        if require_startup_auth is not None:
            p["require_startup_auth"] = bool(require_startup_auth)
        if allow_guest_as_normal is not None:
            p["allow_guest_as_normal"] = bool(allow_guest_as_normal)
        save_profiles(p)
        return {
            "require_startup_auth":  p["require_startup_auth"],
            "allow_guest_as_normal": p["allow_guest_as_normal"],
        }


def list_profiles() -> dict:
    p = load_profiles()
    c = p.get("creator") or {}
    normals = []
    for name, u in sorted((p.get("normal_users") or {}).items()):
        if isinstance(u, dict):
            normals.append({
                "name": u.get("name", name),
                "sex": u.get("sex", ""),
                "weight": u.get("weight", ""),
                "height": u.get("height", ""),
                "has_photo": bool(u.get("photo_vault")),
                "face_samples": len(u.get("face_embeddings") or []),
                "updated_at": u.get("updated_at", ""),
            })
    return {
        "creator": {
            "enrolled": has_creator_face() or has_creator_voice(),
            "name": c.get("name", "Creator") if isinstance(c, dict) else "Creator",
            "sex": c.get("sex", "") if isinstance(c, dict) else "",
            "weight": c.get("weight", "") if isinstance(c, dict) else "",
            "height": c.get("height", "") if isinstance(c, dict) else "",
            "has_photo": bool(c.get("photo_vault")) if isinstance(c, dict) else False,
            "face_samples": len(c.get("face_embeddings") or []) if isinstance(c, dict) else 0,
            "voice_samples": len(c.get("voice_embeddings") or []) if isinstance(c, dict) else 0,
            "updated_at": c.get("updated_at", "") if isinstance(c, dict) else "",
        },
        "normal_users": normals,
        "require_startup_auth":  bool(p.get("require_startup_auth", True)),
        "allow_guest_as_normal": bool(p.get("allow_guest_as_normal", False)),
    }


def enroll_face_profile(role: str, embeddings: list[list[float]], name: str = "Creator") -> dict:
    """Save 3D face embeddings for 'creator' or a 'normal' user."""
    if not embeddings:
        raise ValueError("No 3D face samples captured.")
    arr = np.asarray(embeddings, dtype=np.float32)
    centroid = np.mean(arr, axis=0).tolist()
    now = datetime.now().isoformat(timespec="seconds")

    with _STORE_LOCK:
        p = load_profiles()
        if role == "creator":
            c = p.get("creator") if isinstance(p.get("creator"), dict) else {}
            c["name"] = (name or "Creator").strip() or "Creator"
            c["face_embeddings"] = [list(map(float, e)) for e in embeddings]
            c["face_centroid"] = [float(x) for x in centroid]
            c["updated_at"] = now
            p["creator"] = c
        else:
            clean = (name or "User").strip() or "User"
            nu = p.get("normal_users") if isinstance(p.get("normal_users"), dict) else {}
            nu[clean] = {
                "name": clean,
                "face_embeddings": [list(map(float, e)) for e in embeddings],
                "face_centroid": [float(x) for x in centroid],
                "updated_at": now,
            }
            p["normal_users"] = nu
        save_profiles(p)
    return list_profiles()


def enroll_creator_voice_profile(embeddings: list[list[float]]) -> dict:
    """Save passive text-independent voice embeddings for the Creator."""
    if not embeddings:
        raise ValueError("No voiced speech samples captured.")
    arr = np.asarray(embeddings, dtype=np.float32)
    centroid = np.mean(arr, axis=0)
    norm = float(np.linalg.norm(centroid))
    if norm > 1e-8:
        centroid = centroid / norm
    now = datetime.now().isoformat(timespec="seconds")

    with _STORE_LOCK:
        p = load_profiles()
        c = p.get("creator") if isinstance(p.get("creator"), dict) else {"name": "Creator"}
        c["voice_embeddings"] = [list(map(float, e)) for e in embeddings]
        c["voice_centroid"] = [float(x) for x in centroid.tolist()]
        c["updated_at"] = now
        p["creator"] = c
        save_profiles(p)
    return list_profiles()


def delete_normal_user(name: str) -> bool:
    with _STORE_LOCK:
        p = load_profiles()
        nu = p.get("normal_users") or {}
        if name in nu:
            del nu[name]
            p["normal_users"] = nu
            save_profiles(p)
            return True
    return False


def clear_creator_biometrics() -> None:
    with _STORE_LOCK:
        p = load_profiles()
        p["creator"] = None
        save_profiles(p)


# ── 3D Face Recognition Engine (MediaPipe FaceLandmarker) ───────────────────

def is_face_engine_available() -> bool:
    try:
        import mediapipe as mp
        return hasattr(mp, "tasks") and hasattr(mp.tasks.vision, "FaceLandmarker")
    except Exception:
        return False


def ensure_face_model(logger: Callable[[str], None] = print) -> Path:
    BIOMETRICS_DIR.mkdir(parents=True, exist_ok=True)
    if MODEL_PATH.exists() and MODEL_PATH.stat().st_size > 100_000:
        return MODEL_PATH
    logger("Biometrics: downloading 3D face landmarker model (one-time)...")
    urllib.request.urlretrieve(_MODEL_URL, str(MODEL_PATH))
    logger("Biometrics: 3D face model ready.")
    return MODEL_PATH


def _landmarks_to_3d_array(landmarks, width: int, height: int) -> np.ndarray:
    """Convert MediaPipe NormalizedLandmarks into aspect-correct 3D points."""
    aspect = float(width) / max(1.0, float(height))
    pts = np.empty((len(landmarks), 3), dtype=np.float32)
    for i, lm in enumerate(landmarks):
        pts[i, 0] = lm.x * aspect
        pts[i, 1] = lm.y
        pts[i, 2] = lm.z * aspect
    return pts


def align_3d_landmarks(pts_3d: np.ndarray) -> tuple[np.ndarray, float, dict]:
    """
    Rigidly align 3D facial landmarks into a canonical head-centric 3D frame:
      - Origin: midpoint between left & right eye centers
      - Scale: 3D inter-ocular distance (IOD = 1.0)
      - X: left eye -> right eye
      - Y: chin -> forehead (orthogonalized)
      - Z: outward face normal (nose tip strictly positive Z)

    Returns (aligned_structural_pts [N, 3], iod_3d, depth_metrics).
    """
    le = np.mean(pts_3d[list(_LEFT_EYE_CORNERS)], axis=0)
    re = np.mean(pts_3d[list(_RIGHT_EYE_CORNERS)], axis=0)
    origin = 0.5 * (le + re)

    x_vec = re - le
    iod = float(np.linalg.norm(x_vec))
    if iod < 1e-5:
        raise ValueError("Degenerate face landmarks (inter-ocular distance too small).")
    x_axis = x_vec / iod

    y_raw = pts_3d[_FOREHEAD_IDX] - pts_3d[_CHIN_IDX]
    y_ortho = y_raw - np.dot(y_raw, x_axis) * x_axis
    y_norm = float(np.linalg.norm(y_ortho))
    if y_norm < 1e-5:
        raise ValueError("Degenerate face landmarks (vertical axis too small).")
    y_axis = y_ortho / y_norm

    z_axis = np.cross(x_axis, y_axis)
    z_norm = float(np.linalg.norm(z_axis))
    if z_norm < 1e-5:
        raise ValueError("Degenerate face landmarks (depth axis too small).")
    z_axis = z_axis / z_norm

    # Guarantee +Z points outward from the face toward the nose tip
    nose_rel = pts_3d[_NOSE_TIP_IDX] - origin
    if float(np.dot(nose_rel, z_axis)) < 0.0:
        z_axis = -z_axis

    rot = np.stack([x_axis, y_axis, z_axis], axis=1)  # (3, 3)
    centered = (pts_3d[list(_STRUCTURAL_INDICES)] - origin) / iod
    aligned = centered @ rot

    # 3D depth relief metrics (detects genuine 3D face vs flat 2D surface)
    nose_z = float(((pts_3d[_NOSE_TIP_IDX] - origin) @ rot)[2] / iod)
    cheek_z = float(np.mean(aligned[[32, 33], 2]))  # temples 234, 454 in _STRUCTURAL_INDICES
    z_spread = float(np.std(aligned[:, 2]))
    metrics = {
        "nose_protrusion": nose_z,
        "temple_sweep": nose_z - cheek_z,
        "z_spread": z_spread,
        "is_3d_relief": bool(nose_z >= FACE_MIN_DEPTH_PROTRUSION and z_spread >= 0.09),
    }
    return aligned, iod, metrics


def extract_3d_face_embedding(pts_3d: np.ndarray) -> tuple[list[float], dict]:
    """Compute pose-normalized 3D face shape vector + 3D relief metrics."""
    aligned, _iod, metrics = align_3d_landmarks(pts_3d)
    # Subtract per-face mean across structural landmarks for additional translation stability
    aligned = aligned - np.mean(aligned, axis=0, keepdims=True)
    return [float(v) for v in aligned.reshape(-1)], metrics


def compare_3d_face(emb_a: list[float] | np.ndarray, emb_b: list[float] | np.ndarray) -> tuple[float, float]:
    """
    Compare two 3D face embeddings via 3D Procrustes RMSD.
    Returns (similarity_score in [0, 1], rmsd_in_iod_units).
    """
    a = np.asarray(emb_a, dtype=np.float32)
    b = np.asarray(emb_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0, 999.0
    n_pts = a.size // 3
    rmsd = float(np.linalg.norm(a - b) / math.sqrt(max(1, n_pts)))
    # Smooth mapping: RMSD=0 -> 1.0, RMSD=0.088 -> ~0.50, RMSD>=0.17 -> <0.15
    score = float(math.exp(-((rmsd / FACE_RMSD_THRESHOLD) ** 2) * math.log(2.0)))
    return score, rmsd


def match_3d_face(embedding: list[float]) -> dict:
    """
    Match a 3D face embedding against enrolled Creator and Normal User profiles.
    Returns dict: {matched, role, name, score, rmsd}.
    """
    profiles = load_profiles()
    best = {"matched": False, "role": "unknown", "name": "Unknown", "score": 0.0, "rmsd": 999.0}

    def _eval_templates(templates: list, centroid: list | None) -> tuple[float, float]:
        best_sc, best_rmsd = 0.0, 999.0
        for tpl in (templates or []):
            sc, rm = compare_3d_face(embedding, tpl)
            if sc > best_sc:
                best_sc, best_rmsd = sc, rm
        if centroid:
            sc_c, rm_c = compare_3d_face(embedding, centroid)
            # Blend best template and centroid so slight pose shift never fails
            best_sc = max(best_sc, 0.55 * sc_c + 0.45 * best_sc)
            best_rmsd = min(best_rmsd, rm_c)
        return best_sc, best_rmsd

    creator_best = None
    creator = profiles.get("creator")
    if isinstance(creator, dict) and creator.get("face_embeddings"):
        sc, rm = _eval_templates(creator["face_embeddings"], creator.get("face_centroid"))
        ok = bool(sc >= FACE_SCORE_THRESHOLD and rm <= FACE_RMSD_THRESHOLD * 1.15)
        creator_best = {
            "matched": ok,
            "role": "creator" if ok else "unknown",
            "name": creator.get("name", "Creator"),
            "score": sc,
            "rmsd": rm,
        }
        best = dict(creator_best)

    normal_best = None
    for uname, udata in (profiles.get("normal_users") or {}).items():
        if not isinstance(udata, dict) or not udata.get("face_embeddings"):
            continue
        sc, rm = _eval_templates(udata["face_embeddings"], udata.get("face_centroid"))
        ok = bool(sc >= FACE_SCORE_THRESHOLD and rm <= FACE_RMSD_THRESHOLD * 1.15)
        if normal_best is None or sc > normal_best["score"]:
            normal_best = {
                "matched": ok,
                "role": "normal" if ok else "unknown",
                "name": udata.get("name", uname),
                "score": sc,
                "rmsd": rm,
            }

    if normal_best is not None:
        if creator_best and creator_best["matched"]:
            # If Creator matches cleanly, only pick Normal User when it clearly outscores Creator.
            if normal_best["matched"] and normal_best["score"] > creator_best["score"] + 0.12:
                best = normal_best
        elif normal_best["score"] > best["score"]:
            best = normal_best

    return best


class Face3DSession:
    """Reusable MediaPipe FaceLandmarker wrapper for live camera frames."""

    def __init__(self):
        self._landmarker = None

    def __enter__(self) -> "Face3DSession":
        import mediapipe as mp
        model_path = ensure_face_model()
        opts = mp.tasks.vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
            running_mode=mp.tasks.vision.RunningMode.IMAGE,
            num_faces=1,
            min_face_detection_confidence=0.55,
            min_face_presence_confidence=0.55,
            min_tracking_confidence=0.55,
        )
        self._landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(opts)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._landmarker is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None

    def process_bgr(self, frame_bgr: np.ndarray) -> Optional[dict]:
        """Detect 3D face landmarks on a BGR frame and compute 3D embedding + relief metrics."""
        if self._landmarker is None or not _CV2 or frame_bgr is None:
            return None
        import mediapipe as mp
        h, w = frame_bgr.shape[:2]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        res = self._landmarker.detect(mp_img)
        if not res.face_landmarks:
            return None
        lms = res.face_landmarks[0]
        pts_3d = _landmarks_to_3d_array(lms, w, h)
        emb, metrics = extract_3d_face_embedding(pts_3d)
        return {
            "landmarks": lms,
            "pts_3d": pts_3d,
            "embedding": emb,
            "metrics": metrics,
            "width": w,
            "height": h,
        }


def draw_3d_scan_overlay(
    frame_bgr: np.ndarray,
    detection: Optional[dict],
    status_text: str,
    accent_bgr: tuple[int, int, int] = (230, 210, 0),
) -> bytes:
    """Draw 3D face mesh scan lines & HUD status onto frame and encode as JPEG bytes."""
    if not _CV2:
        return b""
    vis = frame_bgr.copy()
    h, w = vis.shape[:2]

    if detection is not None:
        lms = detection["landmarks"]
        for contour in _HUD_CONTOURS:
            pts = [(int(lms[i].x * w), int(lms[i].y * h)) for i in contour if i < len(lms)]
            for a, b in zip(pts, pts[1:]):
                cv2.line(vis, a, b, accent_bgr, 1, cv2.LINE_AA)
        for i in _STRUCTURAL_INDICES:
            if i < len(lms):
                cv2.circle(vis, (int(lms[i].x * w), int(lms[i].y * h)), 2, (0, 255, 180), -1)
        m = detection["metrics"]
        depth_lbl = f"3D DEPTH: {m['nose_protrusion']:.2f} ({'3D OK' if m['is_3d_relief'] else 'FLAT'})"
        cv2.putText(vis, depth_lbl, (14, h - 18), cv2.FONT_HERSHEY_SIMPLEX, 0.52, accent_bgr, 1, cv2.LINE_AA)

    # Top banner bar
    cv2.rectangle(vis, (0, 0), (w, 34), (10, 14, 22), -1)
    cv2.putText(vis, status_text[:68], (12, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.56, accent_bgr, 1, cv2.LINE_AA)
    _, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 72])
    return buf.tobytes()


# ── Passive (Text-Independent) Voice Biometrics Engine ────────────────────────

VOICE_SAMPLE_RATE       = 16000
VOICE_MIN_VOICED_SECS   = 1.25
VOICE_WINDOW_SECS       = 2.00
VOICE_VERIFY_THRESHOLD  = 0.78
VOICE_MISMATCH_FLOOR    = 0.60

_MEL_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _dct_type2(x: np.ndarray, n_coeffs: int) -> np.ndarray:
    if _SCIPY_DCT:
        return _scipy_dct(x, type=2, axis=-1, norm="ortho")[..., :n_coeffs]
    n = x.shape[-1]
    k = np.arange(n_coeffs, dtype=np.float32)[:, None]
    i = np.arange(n, dtype=np.float32)[None, :]
    basis = np.cos(math.pi * k * (2.0 * i + 1.0) / (2.0 * n))
    basis[0, :] *= math.sqrt(1.0 / n)
    basis[1:, :] *= math.sqrt(2.0 / n)
    return x @ basis.T


def _mel_filterbank(sr: int, n_fft: int, n_mels: int = 26) -> np.ndarray:
    key = (sr, n_fft, n_mels)
    if key in _MEL_CACHE:
        return _MEL_CACHE[key]

    def _hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def _mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    lo_mel = _hz_to_mel(80.0)
    hi_mel = _hz_to_mel(min(7600.0, sr / 2.0 - 50.0))
    mels = np.linspace(lo_mel, hi_mel, n_mels + 2)
    hz = np.array([_mel_to_hz(m) for m in mels])
    bins = np.floor((n_fft + 1) * hz / sr).astype(int)

    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        f_left, f_center, f_right = bins[m - 1], bins[m], bins[m + 1]
        if f_center <= f_left:
            f_center = f_left + 1
        if f_right <= f_center:
            f_right = f_center + 1
        for k in range(max(0, f_left), min(fb.shape[1], f_center)):
            fb[m - 1, k] = (k - f_left) / float(f_center - f_left)
        for k in range(max(0, f_center), min(fb.shape[1], f_right)):
            fb[m - 1, k] = (f_right - k) / float(f_right - f_center)

    _MEL_CACHE[key] = fb
    return fb


def is_voiced_chunk(pcm_int16: np.ndarray, sr: int = VOICE_SAMPLE_RATE) -> bool:
    """Cheap VAD filter for 16 kHz PCM16 mic frames: drops silence, clicks, and hum."""
    x = np.asarray(pcm_int16, dtype=np.float32).reshape(-1) / 32768.0
    if x.size < 160:
        return False
    rms = float(np.sqrt(np.mean(x * x)))
    if rms < 0.008:
        return False
    # Zero-crossing rate avoids pure 50/60 Hz hum (<0.01) and white static (>0.40)
    zcr = float(np.mean(np.abs(np.diff(np.signbit(x)))))
    if zcr < 0.012 or zcr > 0.42:
        return False
    return True


def extract_voice_embedding(pcm_int16: np.ndarray, sr: int = VOICE_SAMPLE_RATE) -> Optional[list[float]]:
    """
    Extract a text-independent passive speaker embedding from natural speech:
      - 20 MFCC means & stds (C1..C20 — vocal tract timbre, volume-invariant)
      - 20 ΔMFCC means-of-abs & stds (articulation transitions)
      - Fundamental pitch F0 stats (median, IQR, relative std in 65–340 Hz)
      - Spectral centroid & flatness stats
    Returns an L2-normalized ~67-dim vector, or None if voiced speech is too short.
    """
    x = np.asarray(pcm_int16, dtype=np.float32).reshape(-1) / 32768.0
    if x.size < int(VOICE_MIN_VOICED_SECS * sr):
        return None

    frame_len = int(0.025 * sr)  # 25 ms (400 samples)
    hop_len   = int(0.010 * sr)  # 10 ms (160 samples)
    n_fft     = 512

    # Frame signal and keep only voiced speech frames
    n_frames = 1 + (x.size - frame_len) // hop_len
    if n_frames < 40:
        return None

    idx = np.arange(frame_len)[None, :] + (np.arange(n_frames) * hop_len)[:, None]
    frames = x[idx]
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    thresh = max(0.008, float(np.percentile(rms, 30)) * 0.6)
    voiced = frames[rms >= thresh]
    if voiced.shape[0] < 45:
        return None

    # Pre-emphasis + Hamming window
    pre = np.concatenate([voiced[:, :1], voiced[:, 1:] - 0.97 * voiced[:, :-1]], axis=1)
    win = np.hamming(frame_len).astype(np.float32)
    spec = np.abs(np.fft.rfft(pre * win, n=n_fft, axis=1))
    power = (spec * spec) / n_fft

    fb = _mel_filterbank(sr, n_fft, n_mels=26)
    mel_e = np.log(np.maximum(power @ fb.T, 1e-10))
    mfcc = _dct_type2(mel_e, n_coeffs=21)[:, 1:]  # C1..C20 (drop C0 loudness)

    # First-order temporal delta
    delta = np.diff(mfcc, axis=0, prepend=mfcc[:1])

    # Pitch (F0) on voiced frames via normalized autocorrelation in [65 Hz .. 340 Hz]
    min_lag = max(20, int(sr / 340.0))
    max_lag = min(frame_len - 20, int(sr / 65.0))
    f0_vals = []
    for fr in voiced[::2]:  # every 2nd frame for speed
        fr0 = fr - np.mean(fr)
        denom = float(np.dot(fr0, fr0))
        if denom < 1e-6:
            continue
        ac = np.correlate(fr0, fr0, mode="full")[frame_len - 1:]
        seg = ac[min_lag:max_lag + 1] / denom
        if seg.size == 0:
            continue
        best_i = int(np.argmax(seg))
        if seg[best_i] >= 0.35:
            f0_vals.append(float(sr) / float(min_lag + best_i))

    if f0_vals:
        f0_arr = np.asarray(f0_vals, dtype=np.float32)
        f0_med = float(np.median(f0_arr))
        f0_iqr = float(np.percentile(f0_arr, 75) - np.percentile(f0_arr, 25))
        f0_std = float(np.std(f0_arr))
        pitch_feats = np.array([
            (math.log2(max(50.0, f0_med) / 140.0)) * 6.0,
            (f0_iqr / max(50.0, f0_med)) * 10.0,
            (f0_std / max(50.0, f0_med)) * 10.0,
        ], dtype=np.float32)
    else:
        pitch_feats = np.zeros(3, dtype=np.float32)

    # Spectral centroid & flatness
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr).astype(np.float32)
    spec_sum = np.sum(spec, axis=1) + 1e-8
    centroid = np.sum(spec * freqs[None, :], axis=1) / spec_sum
    geo_mean = np.exp(np.mean(np.log(np.maximum(power, 1e-10)), axis=1))
    arith_mean = np.mean(power, axis=1) + 1e-10
    flatness = geo_mean / arith_mean
    spec_feats = np.array([
        float(np.mean(centroid) / 2500.0) * 4.0,
        float(np.std(centroid) / 1500.0) * 4.0,
        float(np.mean(flatness)) * 6.0,
        float(np.std(flatness)) * 6.0,
    ], dtype=np.float32)

    # Combine features; emphasize MFCC means (vocal tract identity) and prosody
    mfcc_mean  = np.mean(mfcc, axis=0) * 1.35
    mfcc_std   = np.std(mfcc, axis=0) * 0.75
    delta_std  = np.std(delta, axis=0) * 0.90

    vec = np.concatenate([mfcc_mean, mfcc_std, delta_std, pitch_feats, spec_feats]).astype(np.float32)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-8:
        return None
    vec /= norm
    return [float(v) for v in vec]


def compare_voice(emb_a: list[float] | np.ndarray, emb_b: list[float] | np.ndarray) -> float:
    """Cosine similarity in [-1, 1] between two normalized speaker embeddings."""
    a = np.asarray(emb_a, dtype=np.float32)
    b = np.asarray(emb_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def match_creator_voice(embedding: list[float]) -> tuple[bool, float]:
    """Compare speaker embedding against stored Creator voiceprint templates."""
    creator = load_profiles().get("creator")
    if not isinstance(creator, dict):
        return False, 0.0
    templates = creator.get("voice_embeddings") or []
    centroid = creator.get("voice_centroid")
    if not templates and not centroid:
        return False, 0.0

    best = 0.0
    for tpl in templates:
        best = max(best, compare_voice(embedding, tpl))
    if centroid:
        c_sim = compare_voice(embedding, centroid)
        best = max(best, 0.6 * c_sim + 0.4 * best)
    return bool(best >= VOICE_VERIFY_THRESHOLD), best


class PassiveVoiceMonitor:
    """
    Thread-safe streaming buffer fed by _listen_audio() / phone audio.
    Accumulates natural speech chunks without blocking the real-time audio callback
    and triggers verification windows once enough voiced speech is captured.
    """

    def __init__(self, sr: int = VOICE_SAMPLE_RATE):
        self._sr = sr
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._samples = 0
        self._target_samples = int(VOICE_WINDOW_SECS * sr)
        self._last_score = 0.0
        self._mismatch_streak = 0

    def reset(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._samples = 0
            self._mismatch_streak = 0

    def feed(self, pcm_int16: np.ndarray) -> Optional[dict]:
        """
        Ingest an int16 microphone block. If a full voiced speech window is ready,
        compute its speaker embedding and return {"matched": bool, "score": float,
        "mismatch_streak": int}; otherwise return None.
        """
        arr = np.asarray(pcm_int16, dtype=np.int16).reshape(-1)
        if not is_voiced_chunk(arr, self._sr):
            return None

        window: Optional[np.ndarray] = None
        with self._lock:
            self._chunks.append(arr.copy())
            self._samples += arr.size
            if self._samples >= self._target_samples:
                window = np.concatenate(self._chunks)
                # Keep trailing 0.5s overlap for faster follow-up windows
                keep = int(0.5 * self._sr)
                if window.size > keep:
                    self._chunks = [window[-keep:]]
                    self._samples = keep
                else:
                    self._chunks.clear()
                    self._samples = 0

        if window is None:
            return None

        emb = extract_voice_embedding(window, self._sr)
        if emb is None:
            return None

        matched, score = match_creator_voice(emb)
        with self._lock:
            self._last_score = score
            if matched:
                self._mismatch_streak = 0
            elif score < VOICE_MISMATCH_FLOOR:
                self._mismatch_streak += 1
            return {
                "matched": matched,
                "score": score,
                "mismatch_streak": self._mismatch_streak,
            }
