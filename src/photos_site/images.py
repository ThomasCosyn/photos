"""Optimisation des images copiées dans le bucket : WebP ≤ max_width + placeholder LQIP.

Une photo de 12 Mo devient ~150-300 ko : la page charge vite, même en mobile.
Repli sur l'original tel quel si Pillow est absent (ex. roue binaire manylinux
incompatible avec le runtime Alpine/musl des fonctions Scaleway) ou si Pillow
ne sait pas décoder le fichier (ex. HEIC sans pillow-heif).
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:  # runtime sans roue binaire compatible (musl vs glibc)
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


@dataclass
class Optimized:
    data: bytes
    ext: str
    width: int | None
    height: int | None
    lqip: str | None  # data URI (JPEG 24px) pour l'effet « blur-up »
    content_type: str


def _repli_original(data: bytes, name: str) -> Optimized:
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    ext = Path(name).suffix.lower() or ".jpg"
    return Optimized(
        data=data, ext=ext, width=None, height=None, lqip=None, content_type=content_type
    )


def optimize(data: bytes, name: str, max_width: int = 1600, quality: int = 82) -> Optimized:
    """Convertit en WebP redimensionné ; en repli, retourne les octets d'origine."""
    if Image is None or ImageOps is None:
        logger.warning("Pillow indisponible : original copié sans conversion (%s)", name)
        return _repli_original(data, name)
    try:
        with Image.open(BytesIO(data)) as im:
            im.draft("L" if im.mode == "L" else "RGB", (max_width, max_width))
            im.load()
            im.thumbnail((max_width, max_width), Image.Resampling.LANCZOS)
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            width, height = im.size
            tampon = BytesIO()
            im.save(tampon, format="WEBP", quality=quality, method=6)
            miniature = im.copy()
            miniature.thumbnail((24, 24), Image.Resampling.LANCZOS)
            tampon_lqip = BytesIO()
            miniature.save(tampon_lqip, format="JPEG", quality=40)
            lqip_b64 = base64.b64encode(tampon_lqip.getvalue()).decode("ascii")
            lqip = "data:image/jpeg;base64," + lqip_b64
            return Optimized(
                data=tampon.getvalue(),
                ext=".webp",
                width=width,
                height=height,
                lqip=lqip,
                content_type="image/webp",
            )
    except Exception:
        return _repli_original(data, name)
