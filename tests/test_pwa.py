"""Tests des icônes et du thème PWA."""

import io
import json
from pathlib import Path

from PIL import Image

from photos_site.pwa import make_icon_png

SITE = Path(__file__).resolve().parents[1] / "site"


def test_make_icon_png():
    for taille in (192, 512):
        octets = make_icon_png(taille)
        assert octets[:8] == b"\x89PNG\r\n\x1a\n"
        im = Image.open(io.BytesIO(octets))
        assert im.size == (taille, taille)
        assert im.format == "PNG"


def test_theme_pwa_utilise_le_fond_creme():
    manifest = json.loads((SITE / "manifest.webmanifest").read_text(encoding="utf-8"))
    html = (SITE / "index.html").read_text(encoding="utf-8")

    assert manifest["theme_color"] == manifest["background_color"] == "#f6f1e7"
    assert '<meta name="theme-color" content="#f6f1e7">' in html
