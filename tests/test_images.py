"""Tests de l'optimisation d'images (WebP + LQIP, repli sur l'original)."""

import io

from conftest import make_jpeg
from PIL import Image

from photos_site.images import optimize


def test_jpeg_paysage_redimensionne_en_webp():
    original = make_jpeg(3000, 2000, "paysage")
    opt = optimize(original, "IMG_0001.JPG", max_width=1600, quality=82)
    assert opt.ext == ".webp"
    assert opt.content_type == "image/webp"
    assert opt.width == 1600
    assert 1000 <= opt.height <= 1100
    assert opt.data[:4] == b"RIFF" and opt.data[8:12] == b"WEBP"
    assert len(opt.data) < len(original)
    assert opt.lqip.startswith("data:image/jpeg;base64,")


def test_portrait():
    opt = optimize(make_jpeg(2000, 3000, "portrait"), "p.jpg", max_width=1600)
    assert opt.height == 1600
    assert 1000 <= opt.width <= 1100


def test_orientation_exif_conservee_apres_redimensionnement():
    im = Image.new("RGB", (2400, 1800), (20, 40, 60))
    exif = Image.Exif()
    exif[274] = 6
    tampon = io.BytesIO()
    im.save(tampon, format="JPEG", exif=exif)

    opt = optimize(tampon.getvalue(), "orientation.jpg", max_width=1600)

    assert opt.ext == ".webp"
    assert (opt.width, opt.height) == (1200, 1600)


def test_jpeg_utilise_le_decodage_reduit(monkeypatch):
    from PIL import JpegImagePlugin

    draft_original = JpegImagePlugin.JpegImageFile.draft
    appels = []

    def draft_espion(self, mode, size):
        appels.append((mode, size))
        return draft_original(self, mode, size)

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "draft", draft_espion)
    opt = optimize(make_jpeg(3200, 3200, "draft"), "draft.jpg", max_width=1600)

    assert appels == [("RGB", (1600, 1600))]
    assert (opt.width, opt.height) == (1600, 1600)


def test_petite_image_non_upscalée():
    opt = optimize(make_jpeg(800, 600, "petite"), "p.jpg", max_width=1600)
    assert (opt.width, opt.height) == (800, 600)


def test_png_avec_alpha():
    im = Image.new("RGBA", (500, 400), (255, 0, 0, 128))
    tampon = io.BytesIO()
    im.save(tampon, format="PNG")
    opt = optimize(tampon.getvalue(), "a.png", max_width=1600)
    assert opt.ext == ".webp" and opt.width == 500


def test_fichier_indecodable_repli_original():
    brut = b"ceci n'est pas une image"
    opt = optimize(brut, "photo.HEIC", max_width=1600)
    assert opt.data == brut
    assert opt.ext == ".heic"
    assert opt.content_type == "image/heic"
    assert opt.width is None and opt.lqip is None


def test_pillow_absent_repli_original(monkeypatch):
    """Runtime Alpine/musl sans roue binaire : pas de 500, original copié tel quel."""
    import photos_site.images as images

    monkeypatch.setattr(images, "Image", None)
    monkeypatch.setattr(images, "ImageOps", None)
    brut = make_jpeg(3000, 2000, "sans-pillow")
    opt = images.optimize(brut, "IMG_0002.JPG", max_width=1600)
    assert opt.data == brut
    assert opt.ext == ".jpg"
    assert opt.content_type == "image/jpeg"
    assert opt.width is None and opt.lqip is None
