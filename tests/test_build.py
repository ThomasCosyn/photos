"""Tests du build complet (modes daily / feed) avec Nextcloud et S3 factices."""

import re
from datetime import date

import pytest
from conftest import FakeNC, FakeS3, make_env

from photos_site.build import BuildError, run_build
from photos_site.config import load_config
from photos_site.manifest import decrypt_manifest

JOUR = date(2025, 1, 15)
BASE_SITE = "https://photos-site.s3-website.fr-par.scw.cloud"


def _chemins(s3: FakeS3) -> set:
    """Chemins Nextcloud des photos du manifeste publié dans le faux bucket."""
    brut = s3.objets["manifest.json"]["data"]
    return {p["path"] for p in decrypt_manifest(brut, "test-pw")["photos"]}


def _run(fichiers, mode="daily", count=12, s3=None, today=JOUR, dry_run=False, env_over=None):
    cfg = load_config(make_env(**(env_over or {})), mode=mode, count=count)
    s3 = s3 or FakeS3()
    resume = run_build(cfg, nc=FakeNC(fichiers), s3=s3, today=today, dry_run=dry_run)
    return cfg, s3, resume


def test_daily_build_complet(fichiers):
    s3 = FakeS3()
    s3.put("p/20200101-abc/old.webp", b"vieux", "image/webp", "public, max-age=86400")
    cfg, s3, resume = _run(fichiers, s3=s3)

    assert resume["mode"] == "daily"
    assert resume["photos"] == 12
    assert resume["day"] == "2025-01-15"
    assert resume["total_images"] == 60

    # fichiers du site + manifeste publiés
    for nom in ("index.html", "app.js", "style.css", "manifest.json"):
        assert nom in s3.objets
    assert s3.objets["manifest.json"]["cache_control"] == "no-cache"
    assert s3.objets["manifest.json"]["content_type"] == "application/json"

    # manifeste déchiffrable avec le mot de passe, 12 entrées cohérentes
    manifest = decrypt_manifest(s3.objets["manifest.json"]["data"], "test-pw")
    assert manifest["mode"] == "daily"
    assert manifest["day"] == "2025-01-15"
    assert len(manifest["photos"]) == 12
    for p in manifest["photos"]:
        assert p["src"].startswith(f"{BASE_SITE}/p/20250115-")
        assert p["src"].endswith(".webp")
        assert p["lqip"].startswith("data:image/jpeg;base64,")
        assert re.fullmatch(r"\w+ 2024", p["label"])
        assert p["w"] and p["h"]

    # 12 objets image uploadés sous le préfixe du jour, en WebP public
    cles_images = [k for k in s3.objets if k.startswith("p/20250115-")]
    assert len(cles_images) == 12
    for k in cles_images:
        assert s3.objets[k]["content_type"] == "image/webp"
        assert s3.objets[k]["acl"] == "public-read"
        assert s3.objets[k]["data"][:4] == b"RIFF"

    # les src du manifeste pointent bien vers les objets uploadés
    srcs = {p["src"] for p in manifest["photos"]}
    for src in srcs:
        assert src[len(BASE_SITE) + 1:] in s3.objets

    # l'ancien préfixe a été nettoyé
    assert s3.list_keys("p/20200101-abc/") == []
    assert "p/20200101-abc/" in resume["deleted_prefixes"]


def test_daily_tirage_identique_toute_la_journee(fichiers):
    _, s3a, _ = _run(fichiers, s3=FakeS3(), today=date(2025, 1, 15))
    _, s3b, _ = _run(fichiers, s3=FakeS3(), today=date(2025, 1, 15))
    assert _chemins(s3a) == _chemins(s3b)


def test_daily_tirage_change_le_lendemain(fichiers):
    _, s3a, _ = _run(fichiers, s3=FakeS3(), today=date(2025, 1, 15))
    _, s3b, _ = _run(fichiers, s3=FakeS3(), today=date(2025, 1, 16))
    assert _chemins(s3a) != _chemins(s3b)
    assert s3b.list_keys("p/")[0].startswith("p/20250116-")


def test_daily_count_plafond(fichiers):
    _, s3, resume = _run(fichiers, count=100)
    assert resume["photos"] == 60  # plafonné au nombre d'images disponibles


def test_feed_toutes_les_photos_via_lien_public(fichiers):
    cfg, s3, resume = _run(fichiers, mode="feed")
    assert resume["mode"] == "feed"
    assert resume["photos"] == 60
    manifest = decrypt_manifest(s3.objets["manifest.json"]["data"], "test-pw")
    assert manifest["mode"] == "feed"
    assert len(manifest["photos"]) == 60
    # triés du plus récent au plus ancien, src = lien public Nextcloud
    assert manifest["photos"][0]["src"].startswith(
        "https://cloud.example.org/s/tok123/download?path=/Photos/2024/12/"
    )
    assert all("/s/tok123/download?path=/Photos/" in p["src"] for p in manifest["photos"])
    # aucune image copiée dans le bucket en mode feed
    assert not [k for k in s3.objets if k.startswith("p/")]
    # le partage a bien été demandé sur le dossier Photos
    assert "manifest.json" in s3.objets


def test_feed_encode_les_espaces(fichiers):
    from photos_site.nextcloud import RemoteFile

    fichiers = [RemoteFile("Photos/2024/07/IMG 1.JPG", 10), RemoteFile("Photos/2024/07/b.jpg", 10)]
    _, s3, _ = _run(fichiers, mode="feed")
    manifest = decrypt_manifest(s3.objets["manifest.json"]["data"], "test-pw")
    srcs = " ".join(p["src"] for p in manifest["photos"])
    assert "IMG%201.JPG" in srcs


def test_bibliotheque_vide_ne_touche_pas_au_manifeste():
    s3 = FakeS3()
    s3.put("manifest.json", b"ancien", "application/json", "no-cache")
    cfg = load_config(make_env())
    with pytest.raises(BuildError, match="Aucune image"):
        run_build(cfg, nc=FakeNC([]), s3=s3, today=JOUR)
    assert s3.objets["manifest.json"]["data"] == b"ancien"  # inchangé


def test_dry_run_ne_upload_rien(fichiers):
    s3 = FakeS3()
    cfg, s3, resume = _run(fichiers, s3=s3, dry_run=True)
    assert resume["dry_run"] is True
    assert resume["photos"] == 12
    assert s3.objets == {}
