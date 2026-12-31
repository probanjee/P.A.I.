"""Provider abstractions enforcing ZERO_COST_MODE across all visual models."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from visual_engine.config import assert_zero_cost


class ProviderCapability(str, Enum):
    TEXT_TO_IMAGE = "text_to_image"
    IMAGE_TO_IMAGE = "image_to_image"
    INPAINT = "inpaint"
    OUTPAINT = "outpaint"
    BG_REMOVE = "bg_remove"
    UPSCALE = "upscale"
    UNDERSTAND = "understand"
    SEGMENT = "segment"
    RECONSTRUCT_3D = "reconstruct_3d"
    MESH_PROCESS = "mesh_process"
    RIG_INSPECT = "rig_inspect"


@dataclass(frozen=True)
class ProviderMetadata:
    provider_id: str
    display_name: str
    runtime: str  # comfyui | ollama | pytorch | blender
    node_role: str  # primary | secondary
    capabilities: tuple[ProviderCapability, ...]
    vram_req_mb: int
    endpoint_url: str | None = None
    is_paid: bool = False
    supports_component_decomposition: bool = False
    supports_auto_rigging: bool = False


@dataclass
class AssetArtifact:
    path: Path
    mime_type: str
    width: int | None = None
    height: int | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class ImageGenRequest:
    prompt: str
    mode: str = "text_to_image"  # text_to_image | image_to_image | inpaint | outpaint | bg_remove | upscale
    negative_prompt: str = ""
    source_image: Path | None = None
    mask_image: Path | None = None
    reference_image: Path | None = None
    width: int = 1024
    height: int = 1024
    steps: int = 24
    cfg_scale: float = 7.0
    denoise: float = 0.65
    seed: int | None = None
    style_intent: str = "natural"
    model_name: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class VisionUnderstandingRequest:
    image_path: Path
    question: str = "Describe this image in detail and identify main objects."
    enhance_prompt: str | None = None


@dataclass
class VisionUnderstandingResult:
    summary: str
    objects: list[str] = field(default_factory=list)
    suggested_prompt: str | None = None
    raw_response: dict = field(default_factory=dict)


@dataclass
class SegmentationRequest:
    image_path: Path
    points: list[tuple[float, float, int]] = field(default_factory=list)
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    auto_everything: bool = False
    label_filter: str | None = None


@dataclass
class SegmentationResult:
    masks: list[AssetArtifact] = field(default_factory=list)
    cutouts: list[AssetArtifact] = field(default_factory=list)
    overlay_image: AssetArtifact | None = None
    segments_meta: list[dict] = field(default_factory=list)


@dataclass
class Reconstruction3DRequest:
    image_path: Path
    foreground_ratio: float = 0.85
    texture_resolution: int = 1024
    remesh_option: str = "none"
    fallback_allowed: bool = True


@dataclass
class Reconstruction3DResult:
    mesh_path: Path
    model_used: str
    format: str = "glb"
    has_rigging: bool = False  # Honest reporting: SF3D/TripoSR do NOT auto-rig
    has_semantic_decomposition: bool = False  # Honest reporting: single reconstructed surface
    metadata: dict = field(default_factory=dict)


@dataclass
class MeshProcessRequest:
    mesh_path: Path
    operations: list[str] = field(default_factory=lambda: ["validate", "normalize", "export_glb"])
    target_faces: int | None = None
    export_formats: list[str] = field(default_factory=lambda: ["glb"])
    explode_factor: float = 0.0
    extra: dict = field(default_factory=dict)


@dataclass
class MeshProcessResult:
    output_paths: dict[str, Path]
    hierarchy: list[dict]
    validation: dict
    is_rigged: bool = False
    decomposition_method: str = "geometric_connected_islands_only"
    bones: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


@dataclass
class RigInspectRequest:
    mesh_path: Path
    mode: str = "inspect"  # inspect | validate_rig | anatomical_overlay | auto_rig_static
    anatomical_labels: list[str] = field(default_factory=list)


@dataclass
class RigInspectResult:
    ok: bool
    has_rigging: bool
    has_armature: bool
    rigify_available: bool
    armature_count: int = 0
    bone_count: int = 0
    bones: list[dict] = field(default_factory=list)
    vertex_group_count: int = 0
    anatomical_overlay: dict = field(default_factory=dict)
    error_code: str | None = None
    message: str = ""
    metadata: dict = field(default_factory=dict)


ProgressCallback = Callable[[float, str, str], None]


class BaseVisualProvider(ABC):
    """Base contract enforcing zero-cost validation before initialization or run."""

    metadata: ProviderMetadata

    def __init__(self) -> None:
        self.validate_zero_cost()

    def validate_zero_cost(self) -> None:
        meta = self.metadata
        assert_zero_cost(
            meta.provider_id,
            meta.endpoint_url,
            is_paid=meta.is_paid,
        )

    @abstractmethod
    def health(self) -> dict:
        raise NotImplementedError


class ImageGenProvider(BaseVisualProvider):
    @abstractmethod
    def run(
        self,
        req: ImageGenRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> list[AssetArtifact]:
        raise NotImplementedError


class VisionUnderstandingProvider(BaseVisualProvider):
    @abstractmethod
    def analyze(
        self,
        req: VisionUnderstandingRequest,
        on_progress: ProgressCallback | None = None,
    ) -> VisionUnderstandingResult:
        raise NotImplementedError


class SegmentationProvider(BaseVisualProvider):
    @abstractmethod
    def segment(
        self,
        req: SegmentationRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> SegmentationResult:
        raise NotImplementedError


class Reconstruction3DProvider(BaseVisualProvider):
    @abstractmethod
    def reconstruct(
        self,
        req: Reconstruction3DRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> Reconstruction3DResult:
        raise NotImplementedError


class MeshProcessorProvider(BaseVisualProvider):
    @abstractmethod
    def process(
        self,
        req: MeshProcessRequest,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
    ) -> MeshProcessResult:
        raise NotImplementedError
