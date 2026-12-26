"""The 3D view's model: the tumor and the head as surfaces, made from the stored files (D217).

Built in the worker (never in the browser or the web process) from the mask and the T1C. The
surfaces are only for looking at: volumes are always the measured ones, never taken from here.

- Marching cubes (scikit-image) on a lightly smoothed mask. The surface is laid where it encloses
  the volume of the mask's voxels, because smoothing alone shrinks small tumors a lot.
- Coordinates: millimetres from the middle of the volume; x to the patient's right, y to the front,
  z to the head, along the voxel axes like the slice viewer.
- Edema: the surface of the whole tumor (core and edema), see-through on the page with the core
  in it. The bare edema would have a second, inner surface exactly on the core's.
- Head: no brain mask is stored, so this is the outer surface of what is bright in the T1C. For a
  scan on the brain atlas grid (BraTS preparation, skull removed) that is the brain; for any other
  it may be the scalp. `outline` says which, and the page names it so.

File (gzip): b"NSM1", the length of the JSON (uint32), the JSON padded with spaces to 4 bytes, then
for each part its points (int16 x, y, z, times `scale` = mm; padded to 4 bytes) and triangles
(uint32, seen from outside counter-clockwise). All little-endian. Read by
frontend/lib/viewer/mesh.ts.
"""

import gzip
import json
import logging
import struct
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
from scipy import ndimage
from skimage.filters import threshold_otsu
from skimage.measure import marching_cubes
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cgvm.orientation import has_orientation, is_axis_aligned, spacing_mm
from app.core.crypto import DecryptionError
from app.inference.real3d.postprocess import CORE
from app.models import FileKind, InputType, Scan, ScanStatus, StoredFile
from app.services.audit import AuditEvent, record_event
from app.services.scans import find_file
from app.services.storage import FileStore, FileTooLargeError
from app.services.uploads import MAX_3D_BYTES

logger = logging.getLogger(__name__)

MAGIC = b"NSM1"
MAX_MESH_BYTES = 2_000_000  # before gzip, so also what the browser holds
TUMOR_STEP_MM = 1.0
HEAD_STEP_MM = 2.0
SMOOTH_MM = 1.0
COARSER = 1.3  # each try after a mesh that is too big
MAX_TRIES = 12
ATLAS_SHAPE = (240, 240, 155)  # SRI24 at 1 mm (app/cgvm/atlas)
STRIPPED_SHARE = 0.2  # so much of the volume at exactly its lowest value: background was removed

Floats = npt.NDArray[np.float32]
Spacing = tuple[float, float, float]


class MeshError(ValueError):
    """No surface can be made from these files."""


@dataclass(frozen=True)
class Surface:
    points: Floats  # (n, 3), mm
    triangles: npt.NDArray[np.uint32]  # (m, 3)

    @property
    def volume_ml(self) -> float:
        """Enclosed volume; positive when the triangles face outwards."""
        a, b, c = (self.points[self.triangles[:, i]].astype(np.float64) for i in range(3))
        return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6000.0)


def _reduced(field: Floats, spacing: Spacing, step_mm: float) -> tuple[Floats, Spacing]:
    """Block means, so no voxel is finer than about `step_mm`; thick slices stay as they are."""
    factors = [max(1, round(step_mm / mm)) for mm in spacing]
    if factors == [1, 1, 1]:
        return field, spacing
    padded = np.pad(field, [(0, -n % f) for n, f in zip(field.shape, factors, strict=True)])
    x, y, z = (n // f for n, f in zip(padded.shape, factors, strict=True))
    fx, fy, fz = factors
    blocks = padded.reshape(x, fx, y, fy, z, fz).mean(axis=(1, 3, 5), dtype=np.float32)
    return blocks, (spacing[0] * fx, spacing[1] * fy, spacing[2] * fz)


def surface(mask: npt.NDArray[np.bool_], spacing: Spacing, step_mm: float) -> Surface:
    """The closed surface of a mask, enclosing about the volume of its voxels."""
    found = ndimage.find_objects(mask.astype(np.uint8))
    if not found or found[0] is None:
        raise MeshError("the mask is empty")
    box = found[0]
    field, step = _reduced(mask[box].astype(np.float32), spacing, step_mm)
    inside = float(field.sum())  # the mask's volume, in voxels of this grid
    # Room for the smoothing, so that the surface closes at the edge of the image too.
    sigma = [min(max(SMOOTH_MM / mm, 0.3), 2.0) for mm in step]
    room = 2 + int(np.ceil(4 * max(sigma)))
    smooth = ndimage.gaussian_filter(np.pad(field, room), sigma)
    # The value that as many voxels exceed as the mask has: the surface there keeps the volume.
    # At least one voxel, and never the background or the very peak.
    ranked = np.sort(smooth, axis=None)[::-1]
    count = max(1, round(inside))
    level = float(ranked[count - 1] + ranked[count]) / 2
    level = min(max(level, float(ranked[0]) * 0.05), float(ranked[0]) * 0.95)
    points, triangles, _, _ = marching_cubes(smooth, level, spacing=step)  # type: ignore[no-untyped-call]
    first = np.array([part.start for part in box], dtype=np.float64)
    middle = (np.array(mask.shape) - 1) / 2
    fine, coarse = np.array(spacing), np.array(step)
    # The middle of the first block lies half a block further than that of its first voxel.
    origin = (first - middle) * fine + (coarse - fine) / 2 - room * coarse
    made = Surface((points + origin).astype(np.float32), triangles.astype(np.uint32))
    if made.volume_ml < 0:
        made = Surface(made.points, made.triangles[:, ::-1])
    return made


def head_mask(image: Floats) -> npt.NDArray[np.bool_]:
    """Everything inside the outer surface of the head (or of the brain, without its skull)."""
    lowest = float(image.min())
    if float(image.max()) <= lowest:
        raise MeshError("the image is empty")
    if float((image == lowest).mean()) >= STRIPPED_SHARE:
        bright = image > lowest
    else:
        bright = image > threshold_otsu(image) * 0.5  # type: ignore[no-untyped-call]
    bright = ndimage.binary_opening(bright)
    pieces, count = ndimage.label(bright)
    if count == 0:
        raise MeshError("no head was found in the image")
    largest = 1 + int(np.argmax(np.bincount(pieces.ravel())[1:]))
    closed = ndimage.binary_closing(np.pad(pieces == largest, 3), iterations=2)[3:-3, 3:-3, 3:-3]
    return np.asarray(ndimage.binary_fill_holes(closed), dtype=np.bool_)


def _packed(parts: dict[str, Surface], outline: str | None) -> bytes:
    furthest = max(float(np.abs(part.points).max()) for part in parts.values())
    scale = max(furthest, 1.0) / 32767
    head = json.dumps(
        {
            "scale": scale,
            "outline": outline,
            "parts": [
                {"name": name, "points": len(part.points), "triangles": len(part.triangles)}
                for name, part in parts.items()
            ],
        }
    ).encode("ascii")
    head += b" " * (-len(head) % 4)
    out = [MAGIC, struct.pack("<I", len(head)), head]
    for part in parts.values():
        points = np.round(part.points / scale).astype("<i2").tobytes()
        out += [points, b"\0" * (-len(points) % 4), part.triangles.astype("<u4").tobytes()]
    return b"".join(out)


def _voxels(file: bytes) -> tuple[npt.NDArray[Any], npt.NDArray[np.float64], bool]:
    """One of our own stored files (RAS+ already): voxels, affine, orientation recorded."""
    image = nib.Nifti1Image.from_bytes(gzip.decompress(file))
    data = np.asarray(image.dataobj)
    if data.ndim != 3:
        raise MeshError("expected a 3D volume")
    return data, np.asarray(image.affine, dtype=np.float64), has_orientation(image.header)


def build_mesh(mask_file: bytes, image_file: bytes) -> bytes:
    """The model of one scan, from its stored mask and T1C. Raises MeshError without a tumor."""
    labels, affine, known = _voxels(mask_file)
    image, _, _ = _voxels(image_file)
    if image.shape != labels.shape:
        raise MeshError("the mask is not on the image's grid")
    spacing = spacing_mm(affine)
    on_atlas = (
        known
        and labels.shape == ATLAS_SHAPE
        and bool(np.allclose(spacing, 1.0, atol=0.01))
        and is_axis_aligned(affine)
    )
    whole = labels > 0
    core = labels == CORE
    if not whole.any():
        raise MeshError("the mask is empty")
    # Reduced once: finding the head at full size would take seconds and much memory.
    grey, grey_step = _reduced(image.astype(np.float32, copy=False), spacing, HEAD_STEP_MM)
    del image
    head: npt.NDArray[np.bool_] | None
    try:
        head = head_mask(grey)
    except MeshError:
        head = None  # the tumor is shown without it
    # The head's own grid can end later than the volume (padding), so its middle is moved back.
    shift = (np.array(grey.shape) * grey_step - np.array(labels.shape) * spacing) / 2
    del grey

    coarser = 1.0
    for _ in range(MAX_TRIES):
        parts: dict[str, Surface] = {}
        if core.any():
            parts["core"] = surface(core, spacing, TUMOR_STEP_MM * coarser)
        if (whole & ~core).any():
            parts["edema"] = surface(whole, spacing, TUMOR_STEP_MM * coarser)
        if head is not None:
            made = surface(head, grey_step, HEAD_STEP_MM * coarser)
            points = (made.points + shift).astype(np.float32)
            parts["outline"] = Surface(points, made.triangles)
        outline = ("brain" if on_atlas else "head") if head is not None else None
        packed = _packed(parts, outline)
        if len(packed) <= MAX_MESH_BYTES:
            return gzip.compress(packed, compresslevel=6, mtime=0)
        coarser *= COARSER
    raise MeshError("the surface is too complex")


def _record_failure(
    db: Session, scan_id: uuid.UUID, owner_id: uuid.UUID | None, reason: str
) -> None:
    """`owner_id` None: tried by the owner of the system, on the command line."""
    via = {} if owner_id else {"via": "command_line"}
    record_event(
        db,
        AuditEvent.SCAN_MODEL_FAILED,
        actor_user_id=owner_id,
        details={"scan_id": str(scan_id), "reason": reason, **via},
    )


def store_mesh(
    db: Session,
    store: FileStore,
    scan: Scan,
    mask_file: bytes,
    image_file: bytes,
    *,
    command_line: bool = False,
) -> StoredFile | None:
    """Build and store a scan's model, encrypted like its mask. None if it cannot be made: the
    result does not depend on it, so that never fails the scan. Both are audited. The caller
    commits."""
    actor = None if command_line else scan.owner_id
    try:
        mesh = build_mesh(mask_file, image_file)
    except Exception as exc:  # whatever goes wrong here must not cost the user the result
        logger.warning("scan %s: no 3D model (%s)", scan.id, type(exc).__name__)
        reason = "no_surface" if isinstance(exc, MeshError) else "unexpected_error"
        _record_failure(db, scan.id, actor, reason)
        return None
    with store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.MESH) as writer:
        writer.write(mesh)
    record_event(
        db,
        AuditEvent.SCAN_MODEL_BUILT,
        actor_user_id=actor,
        details={
            "scan_id": str(scan.id),
            "bytes": len(mesh),
            **({"via": "command_line"} if command_line else {}),
        },
    )
    return writer.stored


def build_missing(db: Session, store: FileStore, out: Callable[[str], None]) -> tuple[int, int]:
    """Models for finished 3D scans with a tumor that have none yet. (built, failed). Each scan is
    committed on its own, so the command can be stopped and run again."""
    has_mesh = select(StoredFile.scan_id).where(StoredFile.kind == FileKind.MESH)
    wanted: list[uuid.UUID] = list(
        db.scalars(
            select(Scan.id)
            .where(
                Scan.status == ScanStatus.DONE,
                Scan.input_type == InputType.VOLUME_3D,
                Scan.id.not_in(has_mesh),
            )
            .order_by(Scan.created_at)
        )
    )
    built = failed = 0
    for scan_id in wanted:
        # Locked, so the scan cannot be deleted while its model is written.
        scan = db.scalar(select(Scan).where(Scan.id == scan_id).with_for_update())
        mask = find_file(db, scan, FileKind.MASK) if scan else None
        image = find_file(db, scan, FileKind.IMAGE) if scan else None
        if scan is None or mask is None:  # deleted meanwhile, or no tumor
            db.rollback()
            continue
        started = time.monotonic()
        stored = None
        if image is None:
            _record_failure(db, scan_id, None, "file_missing")
        elif find_file(db, scan, FileKind.MESH) is None:
            try:
                files = [store.read_all(f, max_bytes=MAX_3D_BYTES) for f in (mask, image)]
                stored = store_mesh(db, store, scan, *files, command_line=True)
            except (DecryptionError, FileTooLargeError, OSError):
                logger.warning("scan %s: a stored file could not be read", scan_id)
                db.rollback()  # nothing half-written stays
                _record_failure(db, scan_id, None, "file_unreadable")
        if stored is None:
            db.commit()  # the audit entry; nothing else was changed
            failed += 1
            out(f"{scan_id}: not built, see the log above")
            continue
        size = stored.plaintext_bytes
        db.commit()
        built += 1
        out(f"{scan_id}: built, {size / 1000:.0f} kB, {time.monotonic() - started:.1f} s")
    return built, failed
