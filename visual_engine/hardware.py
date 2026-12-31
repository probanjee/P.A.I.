"""Hardware-aware resource manager for independent dual-GPU 8 GB nodes.

Strictly enforces per-node GPU isolation: VRAM across HP Omen (RTX 5050 8 GB)
and Lenovo Legion 5i (RTX 3050 8 GB) is NEVER pooled or summed as 16 GB.
"""
from __future__ import annotations

import ctypes
import gc
import platform
import socket
import threading
import time
import warnings
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Iterable, TypeVar

import psutil

T = TypeVar("T")


class ResourceProfile(str, Enum):
    HIGH = "high"
    BALANCED = "balanced"
    LOW_VRAM = "low_vram"
    CPU_OFFLOAD = "cpu_offload"


DEFAULT_DOWNGRADE_ORDER: tuple[ResourceProfile, ...] = (
    ResourceProfile.HIGH,
    ResourceProfile.BALANCED,
    ResourceProfile.LOW_VRAM,
    ResourceProfile.CPU_OFFLOAD,
)

PROFILE_DEFAULTS: dict[ResourceProfile, dict] = {
    ResourceProfile.HIGH: {
        "max_dim": 1024,
        "cpu_offload": False,
        "precision": "fp16",
        "vram_budget_mb": 7200,
    },
    ResourceProfile.BALANCED: {
        "max_dim": 768,
        "cpu_offload": False,
        "precision": "fp16",
        "vram_budget_mb": 6000,
    },
    ResourceProfile.LOW_VRAM: {
        "max_dim": 512,
        "cpu_offload": True,
        "precision": "fp16",
        "vram_budget_mb": 4600,
    },
    ResourceProfile.CPU_OFFLOAD: {
        "max_dim": 512,
        "cpu_offload": True,
        "precision": "fp32_cpu_offload",
        "vram_budget_mb": 3200,
    },
}


@dataclass
class HardwareSnapshot:
    node_id: str
    hostname: str
    os_name: str
    gpu_available: bool
    gpu_name: str
    vram_total_mb: int
    vram_free_mb: int
    vram_used_mb: int
    gpu_util_pct: float
    ram_total_mb: int
    ram_free_mb: int
    ram_used_mb: int
    cuda_available: bool
    cuda_device_count: int
    driver_version: str | None
    captured_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict:
        return asdict(self)


def is_oom_error(exc: BaseException | str) -> bool:
    """Detect GPU/CUDA/system out-of-memory failures across PyTorch, ComfyUI, and ONNX."""
    msg = str(exc).lower()
    name = type(exc).__name__.lower() if isinstance(exc, BaseException) else ""
    if "outofmemory" in name or "memoryerror" in name:
        return True
    markers = (
        "out of memory",
        "cuda error: out of memory",
        "cublas_status_alloc_failed",
        "cudnn_status_alloc_failed",
        "insufficient memory",
        "not enough memory",
        "failed to allocate",
        "vram",
        "oom",
    )
    return any(m in msg for m in markers)


def _probe_nvml_ctypes() -> dict | None:
    """Direct NVML probe via system DLL/shared lib (zero deprecation warnings)."""
    sys_name = platform.system()
    candidates = (
        ("nvml", r"C:\Windows\System32\nvml.dll")
        if sys_name == "Windows"
        else ("libnvidia-ml.so.1", "libnvidia-ml.so", "libnvidia-ml.dylib")
    )
    loader = ctypes.WinDLL if sys_name == "Windows" else ctypes.CDLL
    lib = None
    for cand in candidates:
        try:
            lib = loader(cand)
            if lib.nvmlInit_v2() == 0:
                break
        except Exception:
            lib = None
    if lib is None:
        return None

    class _Mem(ctypes.Structure):
        _fields_ = [
            ("total", ctypes.c_ulonglong),
            ("free", ctypes.c_ulonglong),
            ("used", ctypes.c_ulonglong),
        ]

    class _Util(ctypes.Structure):
        _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

    try:
        count = ctypes.c_uint(0)
        if lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0 or count.value == 0:
            return None
        dev = ctypes.c_void_p()
        if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) != 0:
            return None

        name_buf = ctypes.create_string_buffer(128)
        lib.nvmlDeviceGetName(dev, name_buf, 128)
        mem = _Mem()
        lib.nvmlDeviceGetMemoryInfo(dev, ctypes.byref(mem))
        util = _Util()
        lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))

        drv_buf = ctypes.create_string_buffer(80)
        drv = None
        if lib.nvmlSystemGetDriverVersion(drv_buf, 80) == 0:
            drv = drv_buf.value.decode("utf-8", errors="replace")

        return {
            "count": int(count.value),
            "name": name_buf.value.decode("utf-8", errors="replace"),
            "total_mb": int(mem.total // (1024 * 1024)),
            "free_mb": int(mem.free // (1024 * 1024)),
            "used_mb": int(mem.used // (1024 * 1024)),
            "util_pct": float(util.gpu),
            "driver": drv,
        }
    except Exception:
        return None
    finally:
        try:
            lib.nvmlShutdown()
        except Exception:
            pass


def _probe_nvml_pynvml() -> dict | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import pynvml  # provided by nvidia-ml-py or pynvml

        pynvml.nvmlInit()
        try:
            count = int(pynvml.nvmlDeviceGetCount())
            if count <= 0:
                return None
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            raw_name = pynvml.nvmlDeviceGetName(h)
            name = raw_name.decode("utf-8", errors="replace") if isinstance(raw_name, bytes) else str(raw_name)
            mem = pynvml.nvmlDeviceGetMemoryInfo(h)
            util = pynvml.nvmlDeviceGetUtilizationRates(h)
            drv = pynvml.nvmlSystemGetDriverVersion()
            if isinstance(drv, bytes):
                drv = drv.decode("utf-8", errors="replace")
            return {
                "count": count,
                "name": name,
                "total_mb": int(mem.total // (1024 * 1024)),
                "free_mb": int(mem.free // (1024 * 1024)),
                "used_mb": int(mem.used // (1024 * 1024)),
                "util_pct": float(util.gpu),
                "driver": str(drv) if drv else None,
            }
        finally:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
    except Exception:
        return None


def _probe_torch_cuda() -> tuple[bool, int, str | None, int | None]:
    try:
        import torch  # type: ignore

        avail = bool(torch.cuda.is_available())
        if not avail:
            return False, 0, None, None
        cnt = int(torch.cuda.device_count())
        name = torch.cuda.get_device_name(0) if cnt > 0 else None
        props = torch.cuda.get_device_properties(0) if cnt > 0 else None
        total_mb = int(props.total_memory // (1024 * 1024)) if props else None
        return True, cnt, name, total_mb
    except Exception:
        return False, 0, None, None


class HardwareProbe:
    """Measures real local GPU VRAM, utilization, RAM, and CUDA availability."""

    def __init__(self, node_id: str = "hp-omen-primary"):
        self.node_id = node_id

    def snapshot(self) -> HardwareSnapshot:
        vm = psutil.virtual_memory()
        ram_total_mb = int(vm.total // (1024 * 1024))
        ram_free_mb = int(vm.available // (1024 * 1024))
        ram_used_mb = int(vm.used // (1024 * 1024))

        nvml = _probe_nvml_ctypes() or _probe_nvml_pynvml()
        torch_cuda, torch_cnt, torch_name, torch_vram_mb = _probe_torch_cuda()

        if nvml is not None:
            gpu_avail = True
            gpu_name = nvml["name"]
            vram_total_mb = nvml["total_mb"]
            vram_free_mb = nvml["free_mb"]
            vram_used_mb = nvml["used_mb"]
            gpu_util_pct = nvml["util_pct"]
            driver = nvml["driver"]
            cuda_count = nvml["count"]
            # If NVML sees a live NVIDIA GPU with driver, CUDA hardware exists
            # even before PyTorch is installed; torch_cuda tracks PyTorch CUDA.
            cuda_avail = torch_cuda or bool(driver)
        else:
            gpu_avail = torch_cuda
            gpu_name = torch_name or "CPU-only"
            vram_total_mb = torch_vram_mb or 0
            vram_free_mb = torch_vram_mb or 0
            vram_used_mb = 0
            gpu_util_pct = 0.0
            driver = None
            cuda_count = torch_cnt
            cuda_avail = torch_cuda

        return HardwareSnapshot(
            node_id=self.node_id,
            hostname=socket.gethostname(),
            os_name=platform.system(),
            gpu_available=gpu_avail,
            gpu_name=gpu_name,
            vram_total_mb=vram_total_mb,
            vram_free_mb=vram_free_mb,
            vram_used_mb=vram_used_mb,
            gpu_util_pct=gpu_util_pct,
            ram_total_mb=ram_total_mb,
            ram_free_mb=ram_free_mb,
            ram_used_mb=ram_used_mb,
            cuda_available=cuda_avail,
            cuda_device_count=cuda_count,
            driver_version=driver,
        )


def max_single_node_vram_mb(nodes: Iterable[HardwareSnapshot | dict]) -> int:
    """Return max independent GPU VRAM among nodes (NEVER pooled/summed)."""
    vals = []
    for n in nodes:
        v = n.vram_total_mb if isinstance(n, HardwareSnapshot) else int(n.get("vram_total_mb") or 0)
        vals.append(v)
    return max(vals) if vals else 0


def select_profile_for_vram(
    vram_free_mb: int,
    required_vram_mb: int,
    requested: ResourceProfile | None = None,
) -> ResourceProfile:
    """Choose the highest safe resource profile given current free VRAM on a single GPU."""
    order = list(DEFAULT_DOWNGRADE_ORDER)
    if requested is not None and requested in order:
        order = order[order.index(requested):]

    for prof in order:
        budget = PROFILE_DEFAULTS[prof]["vram_budget_mb"]
        if required_vram_mb <= vram_free_mb and vram_free_mb >= min(budget, required_vram_mb):
            return prof
        if prof in (ResourceProfile.LOW_VRAM, ResourceProfile.CPU_OFFLOAD) and vram_free_mb >= 2500:
            return prof
    return ResourceProfile.CPU_OFFLOAD


@dataclass
class ExecutionMetrics:
    profile: ResourceProfile
    attempts: int
    vram_before_mb: int
    vram_peak_used_mb: int
    vram_after_unload_mb: int
    ram_used_mb: int
    duration_ms: int
    cpu_offload_used: bool


class GpuExecutionManager:
    """Exclusive GPU-heavy job executor with model unloading and OOM profile retry."""

    def __init__(self, probe: HardwareProbe):
        self.probe = probe
        self._gpu_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active_job_id: str | None = None
        self._loaded_models: set[str] = set()
        self._unload_hooks: dict[str, Callable[[], None]] = {}

    def register_unload_hook(self, model_id: str, hook: Callable[[], None]) -> None:
        with self._state_lock:
            self._unload_hooks[model_id] = hook

    def mark_model_loaded(self, model_id: str) -> None:
        with self._state_lock:
            self._loaded_models.add(model_id)

    def active_job(self) -> str | None:
        with self._state_lock:
            return self._active_job_id

    def loaded_models(self) -> list[str]:
        with self._state_lock:
            return sorted(self._loaded_models)

    def unload_models(self, keep_model_id: str | None = None) -> list[str]:
        """Unload heavy models from VRAM and reclaim CUDA/Python caches."""
        with self._state_lock:
            targets = [m for m in list(self._loaded_models) if m != keep_model_id]
            hooks = [(m, self._unload_hooks.get(m)) for m in targets]

        unloaded: list[str] = []
        for m, fn in hooks:
            if fn is not None:
                try:
                    fn()
                except Exception:
                    pass
            with self._state_lock:
                self._loaded_models.discard(m)
            unloaded.append(m)

        gc.collect()
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
        except Exception:
            pass
        return unloaded

    def run_exclusive(
        self,
        job_id: str,
        model_id: str,
        fn: Callable[[ResourceProfile, dict], T],
        *,
        required_vram_mb: int = 4500,
        start_profile: ResourceProfile = ResourceProfile.HIGH,
        unload_after: bool = True,
        allow_cpu_offload: bool = True,
        on_retry: Callable[[int, ResourceProfile, str], None] | None = None,
    ) -> tuple[T, ExecutionMetrics]:
        """Execute a GPU-heavy task exclusively, downgrading profile safely on OOM."""
        if not self._gpu_lock.acquire(blocking=True):
            raise RuntimeError("Could not acquire exclusive GPU lock.")
        try:
            with self._state_lock:
                self._active_job_id = job_id

            # Ensure competing heavy models are unloaded before starting.
            self.unload_models(keep_model_id=model_id)

            snap_before = self.probe.snapshot()
            initial = select_profile_for_vram(
                snap_before.vram_free_mb, required_vram_mb, requested=start_profile
            )
            candidates = list(DEFAULT_DOWNGRADE_ORDER)
            candidates = candidates[candidates.index(initial):]
            if not allow_cpu_offload:
                candidates = [p for p in candidates if p != ResourceProfile.CPU_OFFLOAD]
                if not candidates:
                    candidates = [ResourceProfile.LOW_VRAM]

            t0 = time.monotonic()
            last_exc: BaseException | None = None
            peak_used = snap_before.vram_used_mb
            attempts = 0

            for idx, profile in enumerate(candidates):
                attempts = idx + 1
                opts = dict(PROFILE_DEFAULTS[profile])
                try:
                    self.mark_model_loaded(model_id)
                    result = fn(profile, opts)
                    snap_mid = self.probe.snapshot()
                    peak_used = max(peak_used, snap_mid.vram_used_mb)
                    if unload_after:
                        self.unload_models()
                    snap_after = self.probe.snapshot()
                    metrics = ExecutionMetrics(
                        profile=profile,
                        attempts=attempts,
                        vram_before_mb=snap_before.vram_used_mb,
                        vram_peak_used_mb=peak_used,
                        vram_after_unload_mb=snap_after.vram_used_mb,
                        ram_used_mb=snap_after.ram_used_mb,
                        duration_ms=int((time.monotonic() - t0) * 1000),
                        cpu_offload_used=bool(opts.get("cpu_offload")),
                    )
                    return result, metrics
                except BaseException as exc:
                    last_exc = exc
                    self.unload_models()
                    if is_oom_error(exc) and idx + 1 < len(candidates):
                        next_prof = candidates[idx + 1]
                        if on_retry:
                            on_retry(attempts, next_prof, str(exc))
                        continue
                    raise

            assert last_exc is not None
            raise last_exc
        finally:
            if unload_after:
                self.unload_models()
            with self._state_lock:
                self._active_job_id = None
            self._gpu_lock.release()
