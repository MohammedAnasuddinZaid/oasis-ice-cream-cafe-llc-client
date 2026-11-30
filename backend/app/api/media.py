"""Serve locally uploaded product images with strict path validation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from backend.app.admin.media import resolve_image
from backend.app.config import Settings, get_settings

router = APIRouter(tags=["media"])


@router.get("/media/{business_id}/{filename}")
def product_image(
    business_id: str,
    filename: str,
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    resolved = resolve_image(settings.media_root, business_id, filename)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Image not found")
    path, mime = resolved
    return FileResponse(
        path,
        media_type=mime,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )
