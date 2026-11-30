"""Safe local product-image storage without adding an upload dependency.

The dashboard reads the selected file in the browser and submits a base64 payload.
This keeps the backend dependency-free (no python-multipart/Pillow required) while
still validating file size, magic bytes and the stored path.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from pathlib import Path
from typing import Any

from backend.app.errors import InvalidInput

_MAX_DIMENSION_NOTE = "Images are stored as-is; resize before upload if needed."
_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(?:png|jpg|webp|gif)$")
_BUSINESS_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"GIF87a", "image/gif", "gif"),
    (b"GIF89a", "image/gif", "gif"),
)


def _detect(data: bytes) -> tuple[str, str] | None:
    for signature, mime, ext in _SIGNATURES:
        if data.startswith(signature):
            return mime, ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def save_image(
    *,
    media_root: str,
    business_id: str,
    filename: str,
    content_type: str,
    data_base64: str,
    max_bytes: int,
) -> dict[str, Any]:
    if not _BUSINESS_RE.fullmatch(business_id):
        raise InvalidInput("Invalid business identifier")
    raw = (data_base64 or "").strip()
    if "," in raw and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidInput("The image payload is not valid base64") from exc
    if not data:
        raise InvalidInput("The uploaded image is empty")
    if len(data) > max_bytes:
        raise InvalidInput(f"Image is too large (maximum {max_bytes // 1024} KB)")
    detected = _detect(data)
    if detected is None:
        raise InvalidInput("Only PNG, JPEG, WebP or GIF images are supported")
    mime, ext = detected
    # Trust the bytes, not the browser-provided content type.
    content_type = mime

    directory = Path(media_root).expanduser().resolve() / business_id
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{ext}"
    destination = (directory / stored_name).resolve()
    if directory not in destination.parents:
        raise InvalidInput("Invalid upload destination")
    destination.write_bytes(data)
    return {
        "url": f"/media/{business_id}/{stored_name}",
        "filename": stored_name,
        "original_filename": Path(filename or "image").name[:120],
        "content_type": content_type,
        "size_bytes": len(data),
        "note": _MAX_DIMENSION_NOTE,
    }


def resolve_image(media_root: str, business_id: str, filename: str) -> tuple[Path, str] | None:
    if not _BUSINESS_RE.fullmatch(business_id) or not _FILENAME_RE.fullmatch(filename):
        return None
    root = Path(media_root).expanduser().resolve()
    path = (root / business_id / filename).resolve()
    if (root / business_id) not in path.parents or not path.is_file():
        return None
    mime = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
    }[filename.rsplit(".", 1)[1]]
    return path, mime
