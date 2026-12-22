"""Tests de la génération des icônes PWA."""

import io

from PIL import Image

from photos_site.pwa import make_icon_png


def test_make_icon_png():
    for taille in (192, 512):
        octets = make_icon_png(taille)
        assert octets[:8] == b"\x89PNG\r\n\x1a\n"
        im = Image.open(io.BytesIO(octets))
        assert im.size == (taille, taille)
        assert im.format == "PNG"
