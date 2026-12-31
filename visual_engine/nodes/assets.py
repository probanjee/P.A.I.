"""Local asset storage abstraction keeping binary files separate from PostgreSQL."""
from __future__ import annotations

import hashlib
import mimetypes
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from visual_engine.config import get_config
from visual_engine.db.models import VisualAsset, VisualAssetRelation, VisualAssetVersion
from visual_engine.db.session import session_scope

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _kind_subdir(kind: str) -> str:
    k = (kind or "image").strip().lower()
    if k in ("image", "images"):
        return "images"
    if k in ("mask", "masks"):
        return "masks"
    if k in ("mesh", "meshes"):
        return "meshes"
    if k in ("export", "exports"):
        return "exports"
    return "temp"


def _safe_filename(raw: str, default_ext: str = ".bin") -> str:
    name = Path(raw or "asset").name
    clean = _SAFE_NAME_RE.sub("_", name).strip("._")
    if not clean:
        clean = f"asset{default_ext}"
    return clean[:120]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class LocalAssetStore:
    """Stores binary visual files under PaiProjects/VisualAssets and metadata in PostgreSQL."""

    def __init__(self, *, storage_root: Path | None = None, database_url: str | None = None):
        cfg = get_config()
        self.storage_root = (storage_root or cfg.storage_root).resolve()
        self.database_url = database_url or cfg.postgres_url
        for sub in ("images", "masks", "meshes", "exports", "temp"):
            (self.storage_root / sub).mkdir(parents=True, exist_ok=True)

    def _safe_dest(self, kind: str, asset_id: str, filename: str) -> Path:
        sub_dir = (self.storage_root / _kind_subdir(kind)).resolve()
        safe = _safe_filename(filename)
        dest = (sub_dir / f"{asset_id}_{safe}").resolve()
        if not dest.is_relative_to(sub_dir):
            raise ValueError("Path traversal rejected by LocalAssetStore.")
        return dest

    def save_bytes(
        self,
        data: bytes,
        *,
        kind: str,
        filename: str,
        label: str = "",
        mime_type: str | None = None,
        width: int | None = None,
        height: int | None = None,
        origin_node_id: str = "hp-omen-primary",
        job_id: str | None = None,
        metadata: dict | None = None,
        parent_asset_id: str | None = None,
        relation_type: str | None = None,
        expected_sha256: str | None = None,
    ) -> dict:
        digest = sha256_bytes(data)
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise ValueError(
                f"SHA-256 mismatch during asset transfer (expected={expected_sha256}, actual={digest})."
            )

        asset_id = str(uuid.uuid4())
        dest = self._safe_dest(kind, asset_id, filename)
        dest.write_bytes(data)

        guessed_mime = mime_type or mimetypes.guess_type(dest.name)[0] or "application/octet-stream"
        now = _utcnow()

        with session_scope(self.database_url) as db:
            asset = VisualAsset(
                id=asset_id,
                kind=kind,
                label=label or dest.name,
                storage_uri=str(dest),
                sha256=digest,
                mime_type=guessed_mime,
                byte_size=len(data),
                width=width,
                height=height,
                metadata_json=dict(metadata or {}),
                origin_node_id=origin_node_id,
                created_by_job_id=job_id,
                is_deleted=False,
                created_at=now,
            )
            db.add(asset)
            db.flush()

            ver = VisualAssetVersion(
                asset_id=asset_id,
                parent_version_id=None,
                version_num=1,
                storage_uri=str(dest),
                sha256=digest,
                byte_size=len(data),
                params_json=dict(metadata or {}),
                created_by_job_id=job_id,
                created_at=now,
            )
            db.add(ver)

            if parent_asset_id and relation_type:
                if db.get(VisualAsset, parent_asset_id) is not None:
                    db.add(
                        VisualAssetRelation(
                            source_asset_id=parent_asset_id,
                            target_asset_id=asset_id,
                            relation_type=relation_type,
                            metadata_json={"job_id": job_id} if job_id else {},
                            created_at=now,
                        )
                    )

        return self.get_asset(asset_id)

    def get_asset(self, asset_id: str) -> dict:
        with session_scope(self.database_url) as db:
            asset = db.get(VisualAsset, asset_id)
            if asset is None or asset.is_deleted:
                raise KeyError(f"Asset '{asset_id}' not found.")
            return {
                "id": asset.id,
                "kind": asset.kind,
                "label": asset.label,
                "storage_uri": asset.storage_uri,
                "sha256": asset.sha256,
                "mime_type": asset.mime_type,
                "byte_size": asset.byte_size,
                "width": asset.width,
                "height": asset.height,
                "metadata": asset.metadata_json,
                "origin_node_id": asset.origin_node_id,
                "created_by_job_id": asset.created_by_job_id,
                "created_at": asset.created_at.isoformat() if asset.created_at else None,
                "versions": [
                    {
                        "id": v.id,
                        "version_num": v.version_num,
                        "sha256": v.sha256,
                        "byte_size": v.byte_size,
                        "storage_uri": v.storage_uri,
                        "created_at": v.created_at.isoformat() if v.created_at else None,
                    }
                    for v in asset.versions
                ],
            }

    def list_assets(self, *, kind: str | None = None, limit: int = 30) -> list[dict]:
        from sqlalchemy import select

        with session_scope(self.database_url) as db:
            stmt = select(VisualAsset).where(VisualAsset.is_deleted.is_(False))
            if kind:
                stmt = stmt.where(VisualAsset.kind == kind)
            stmt = stmt.order_by(VisualAsset.created_at.desc()).limit(max(1, min(100, limit)))
            rows = db.scalars(stmt).all()
            return [
                {
                    "id": a.id,
                    "kind": a.kind,
                    "label": a.label,
                    "storage_uri": a.storage_uri,
                    "sha256": a.sha256,
                    "mime_type": a.mime_type,
                    "byte_size": a.byte_size,
                    "width": a.width,
                    "height": a.height,
                    "metadata": a.metadata_json,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                    "version_count": len(a.versions),
                }
                for a in rows
            ]

    def get_asset_history(self, asset_id: str) -> dict:
        from sqlalchemy import select

        with session_scope(self.database_url) as db:
            asset = db.get(VisualAsset, asset_id)
            if asset is None or asset.is_deleted:
                raise KeyError(f"Asset '{asset_id}' not found.")
            rel_out = db.scalars(
                select(VisualAssetRelation).where(VisualAssetRelation.source_asset_id == asset_id)
            ).all()
            rel_in = db.scalars(
                select(VisualAssetRelation).where(VisualAssetRelation.target_asset_id == asset_id)
            ).all()
            return {
                "asset_id": asset.id,
                "label": asset.label,
                "kind": asset.kind,
                "versions": [
                    {
                        "id": v.id,
                        "version_num": v.version_num,
                        "parent_version_id": v.parent_version_id,
                        "storage_uri": v.storage_uri,
                        "sha256": v.sha256,
                        "byte_size": v.byte_size,
                        "params": v.params_json,
                        "created_by_job_id": v.created_by_job_id,
                        "created_at": v.created_at.isoformat() if v.created_at else None,
                    }
                    for v in sorted(asset.versions, key=lambda x: x.version_num)
                ],
                "parents": [
                    {"asset_id": r.source_asset_id, "relation_type": r.relation_type}
                    for r in rel_in
                ],
                "children": [
                    {"asset_id": r.target_asset_id, "relation_type": r.relation_type}
                    for r in rel_out
                ],
            }

    def promote_asset(self, asset_id: str) -> dict:
        with session_scope(self.database_url) as db:
            asset = db.get(VisualAsset, asset_id)
            if asset is None or asset.is_deleted:
                raise KeyError(f"Asset '{asset_id}' not found.")
            meta = dict(asset.metadata_json or {})
            meta["preview_status"] = "promoted"
            meta["promoted_at"] = _utcnow().isoformat()
            asset.metadata_json = meta
        return self.get_asset(asset_id)

    def delete_asset(self, asset_id: str, *, purge_files: bool = True) -> dict:
        """Mark asset deleted in PostgreSQL and safely remove binaries inside storage_root."""
        removed_files: list[str] = []
        with session_scope(self.database_url) as db:
            asset = db.get(VisualAsset, asset_id)
            if asset is None or asset.is_deleted:
                raise KeyError(f"Asset '{asset_id}' not found.")
            if purge_files:
                cand_paths = [Path(asset.storage_uri)] + [Path(v.storage_uri) for v in asset.versions]
                for cand in cand_paths:
                    try:
                        rp = cand.resolve()
                        if rp.is_relative_to(self.storage_root) and rp.is_file():
                            rp.unlink()
                            removed_files.append(str(rp))
                    except Exception:
                        pass
            meta = dict(asset.metadata_json or {})
            meta["deleted_at"] = _utcnow().isoformat()
            asset.metadata_json = meta
            asset.is_deleted = True
        return {"id": asset_id, "deleted": True, "removed_files": removed_files}

    def resolve_download_path(self, asset_id: str) -> tuple[Path, str, str]:
        info = self.get_asset(asset_id)
        p = Path(info["storage_uri"]).resolve()
        if not p.is_relative_to(self.storage_root):
            raise PermissionError("Asset path outside storage root.")
        if not p.is_file():
            raise FileNotFoundError(f"Asset file missing on disk: {p}")
        return p, info["mime_type"], info["sha256"]
