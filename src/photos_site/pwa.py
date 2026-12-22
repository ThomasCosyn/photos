"""Génération des icônes PWA (PNG 192/512) avec Pillow : appareil photo sur fond pastel."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

FOND = (196, 181, 253)  # lavande pastel #c4b5fd
BLANC = (255, 255, 255)


def make_icon_png(size: int) -> bytes:
    """Dessine une icône « appareil photo » et retourne les octets PNG."""
    im = Image.new("RGB", (size, size), FOND)
    d = ImageDraw.Draw(im)
    m = size // 8
    corps = [m, int(size * 0.30), size - m, int(size * 0.78)]
    d.rounded_rectangle(corps, radius=size // 8, fill=BLANC)
    d.rounded_rectangle(
        [int(size * 0.36), int(size * 0.18), int(size * 0.64), int(size * 0.34)],
        radius=size // 16, fill=BLANC,
    )
    d.ellipse([int(size * 0.30), int(size * 0.38), int(size * 0.70), int(size * 0.78)], fill=FOND)
    d.ellipse([int(size * 0.38), int(size * 0.46), int(size * 0.62), int(size * 0.70)], fill=BLANC)
    d.ellipse([int(size * 0.78), int(size * 0.34), int(size * 0.86), int(size * 0.42)], fill=FOND)
    tampon = io.BytesIO()
    im.save(tampon, format="PNG")
    return tampon.getvalue()
