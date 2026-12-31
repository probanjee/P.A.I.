"""Hardened zero-cost configuration, storage paths, and node auth secrets."""
from __future__ import annotations

import ipaddress
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

# Release designation for Visual Intelligence Engine (displayed cleanly alongside P.A.I. core build).
VISUAL_ENGINE_RELEASE: str = "Futuristic Update"

# Hard policy toggle: paid APIs, cloud GPUs, and external inference endpoints
# are prohibited by default. External endpoints fail closed unless explicitly
# unlocked and verified as local/LAN.
ZERO_COST_MODE: bool = True

PAID_PROVIDER_BLACKLIST: frozenset[str] = frozenset({
    "flux_pro",
    "flux.2_pro",
    "flux2_pro",
    "bfl_api",
    "openai_images",
    "dall_e",
    "midjourney",
    "replicate",
    "fal_ai",
    "runpod",
    "stability_api",
    "meshy",
    "tripo_cloud",
    "luma_api",
    "kling",
    "runway",
})


class ZeroCostViolationError(PermissionError):
    """Raised whenever an operation attempts paid or external cloud inference."""


def get_pai_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return out


def is_local_or_lan_host(host: str) -> bool:
    """True only for loopback, RFC1918 private LAN, link-local, or mDNS .local hosts."""
    h = (host or "").strip().lower().strip("[]")
    if not h:
        return False
    if h in ("localhost", "host.docker.internal") or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return bool(ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        return False


def assert_zero_cost(
    provider_id: str,
    endpoint_url: str | None = None,
    *,
    is_paid: bool = False,
    zero_cost_mode: bool | None = None,
) -> None:
    """Fail closed if ZERO_COST_MODE is active and a provider is paid or non-local."""
    active = ZERO_COST_MODE if zero_cost_mode is None else bool(zero_cost_mode)
    if not active:
        return

    pid = (provider_id or "").strip().lower()
    if is_paid:
        raise ZeroCostViolationError(
            f"ZERO_COST_MODE rejects paid inference provider '{provider_id}'."
        )
    if any(bad in pid for bad in PAID_PROVIDER_BLACKLIST):
        raise ZeroCostViolationError(
            f"ZERO_COST_MODE blocks external/paid provider '{provider_id}'."
        )
    if endpoint_url:
        parsed = urlparse(endpoint_url)
        host = parsed.hostname or ""
        if parsed.scheme in ("http", "https", "ws", "wss") and not is_local_or_lan_host(host):
            raise ZeroCostViolationError(
                f"ZERO_COST_MODE prohibits non-local endpoint '{endpoint_url}' "
                f"(host='{host}' is outside loopback/LAN)."
            )


def get_or_create_node_secret(config_dir: Path | None = None) -> bytes:
    """Return 32-byte HMAC secret for HP Omen <-> Lenovo worker authentication."""
    env_hex = os.environ.get("PAI_VISUAL_NODE_SECRET", "").strip()
    if env_hex:
        try:
            raw = bytes.fromhex(env_hex)
            if len(raw) >= 16:
                return raw
        except ValueError:
            return env_hex.encode("utf-8")

    cfg_dir = config_dir or (get_pai_root() / "config")
    cfg_dir.mkdir(parents=True, exist_ok=True)
    key_path = cfg_dir / "visual_node_secret.key"
    if key_path.is_file():
        raw = key_path.read_bytes().strip()
        if len(raw) >= 32:
            try:
                return bytes.fromhex(raw.decode("ascii"))
            except Exception:
                return raw

    secret = secrets.token_bytes(32)
    key_path.write_text(secret.hex(), encoding="ascii")
    try:
        os.chmod(key_path, 0o600)
    except Exception:
        pass
    return secret


@dataclass(frozen=True)
class VisualEngineConfig:
    pai_root: Path
    storage_root: Path
    postgres_url: str
    redis_url: str
    zero_cost_mode: bool
    node_id: str
    node_role: str
    heartbeat_timeout_s: float
    comfyui_url: str
    comfyui_dir: Path
    sam2_dir: Path
    worker_venv_dir: Path
    blender_exe: Path
    triposr_dir: Path
    sf3d_dir: Path
    ollama_url: str
    secondary_worker_url: str | None

    @property
    def images_dir(self) -> Path:
        return self.storage_root / "images"

    @property
    def masks_dir(self) -> Path:
        return self.storage_root / "masks"

    @property
    def meshes_dir(self) -> Path:
        return self.storage_root / "meshes"

    @property
    def exports_dir(self) -> Path:
        return self.storage_root / "exports"

    @property
    def temp_dir(self) -> Path:
        return self.storage_root / "temp"

    def ensure_storage_dirs(self) -> None:
        for d in (
            self.storage_root,
            self.images_dir,
            self.masks_dir,
            self.meshes_dir,
            self.exports_dir,
            self.temp_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


def _default_storage_root(pai_root: Path) -> Path:
    env_dir = os.environ.get("PAI_VISUAL_STORAGE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    try:
        from core import artifact_registry
        return artifact_registry.DEFAULT_PROJECTS_ROOT / "VisualAssets"
    except Exception:
        return pai_root / "data" / "VisualAssets"


def get_config() -> VisualEngineConfig:
    pai_root = get_pai_root()
    env_file = _parse_env_file(pai_root / "config" / "visual_db.env")

    def _env(key: str, default: str) -> str:
        return os.environ.get(key, env_file.get(key, default)).strip()

    pg_user = _env("PAI_PG_USER", "pai")
    pg_pass = _env("PAI_PG_PASSWORD", "pai_local_visual")
    pg_host = _env("PAI_PG_HOST", "127.0.0.1")
    pg_port = _env("PAI_PG_PORT", "5432")
    pg_db = _env("PAI_PG_DB", "pai_visual")
    pg_url = _env(
        "PAI_VISUAL_DATABASE_URL",
        f"postgresql+psycopg://{pg_user}:{pg_pass}@{pg_host}:{pg_port}/{pg_db}",
    )
    redis_url = _env("PAI_VISUAL_REDIS_URL", "redis://127.0.0.1:6379/0")

    # ZERO_COST_MODE is strictly True unless an explicit test/override overrides
    # the module constant; env cannot turn paid APIs on while ZERO_COST_MODE is True.
    zero_cost = bool(ZERO_COST_MODE)

    comfy_url = _env("PAI_COMFYUI_URL", "http://127.0.0.1:8188")
    comfy_dir = Path(_env("PAI_COMFYUI_DIR", r"D:\PAI_VisualModels\ComfyUI")).expanduser()
    sam2_dir = Path(_env("PAI_SAM2_DIR", r"D:\PAI_VisualModels\SAM2")).expanduser()
    worker_venv_dir = Path(_env("PAI_WORKER_VENV_DIR", r"D:\PAI_VisualModels\worker_venv")).expanduser()
    blender_exe = Path(_env("PAI_BLENDER_EXE", r"D:\PAI_VisualModels\Blender\blender.exe")).expanduser()
    triposr_dir = Path(_env("PAI_TRIPOSR_DIR", r"D:\PAI_VisualModels\TripoSR")).expanduser()
    sf3d_dir = Path(_env("PAI_SF3D_DIR", r"D:\PAI_VisualModels\SF3D")).expanduser()
    ollama_url = _env("PAI_OLLAMA_URL", "http://127.0.0.1:11434")
    sec_url = _env("PAI_SECONDARY_WORKER_URL", "") or None

    assert_zero_cost("local_comfyui", comfy_url, zero_cost_mode=zero_cost)
    assert_zero_cost("local_ollama", ollama_url, zero_cost_mode=zero_cost)
    if sec_url:
        assert_zero_cost("lenovo_worker", sec_url, zero_cost_mode=zero_cost)

    cfg = VisualEngineConfig(
        pai_root=pai_root,
        storage_root=_default_storage_root(pai_root),
        postgres_url=pg_url,
        redis_url=redis_url,
        zero_cost_mode=zero_cost,
        node_id=_env("PAI_VISUAL_NODE_ID", "hp-omen-primary"),
        node_role=_env("PAI_VISUAL_NODE_ROLE", "primary"),
        heartbeat_timeout_s=float(_env("PAI_VISUAL_HEARTBEAT_TIMEOUT_S", "20")),
        comfyui_url=comfy_url,
        comfyui_dir=comfy_dir,
        sam2_dir=sam2_dir,
        worker_venv_dir=worker_venv_dir,
        blender_exe=blender_exe,
        triposr_dir=triposr_dir,
        sf3d_dir=sf3d_dir,
        ollama_url=ollama_url,
        secondary_worker_url=sec_url,
    )
    cfg.ensure_storage_dirs()
    return cfg
