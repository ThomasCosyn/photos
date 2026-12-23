"""Tests de la configuration (variables d'environnement)."""

import pytest
from conftest import SITE_DIR, make_env

from photos_site.config import (
    ConfigError,
    choisir_fichier_env,
    load_config,
    normalize_bucket_name,
    parse_env_file,
)


def test_config_defauts():
    cfg = load_config(make_env())
    assert cfg.mode == "daily"
    assert cfg.daily_count == 12
    assert cfg.photos_dir == "Photos"
    assert cfg.tz == "Europe/Paris"
    assert cfg.s3_endpoint == "https://s3.fr-par.scw.cloud"
    assert cfg.site_base_url == "https://photos-site.s3-website.fr-par.scw.cloud"
    assert cfg.nc_public_url == "https://cloud.example.org"
    assert cfg.manifest_key == "manifest.json"
    assert cfg.site_title == "Photos"
    assert cfg.site_intro == ""


def test_config_manquante():
    env = make_env()
    del env["SITE_PASSWORD"]
    with pytest.raises(ConfigError, match="SITE_PASSWORD"):
        load_config(env)


def test_normalize_bucket_name():
    assert normalize_bucket_name("photos-site-abc123") == "photos-site-abc123"
    assert (
        normalize_bucket_name("https://photos-site-abc123.s3-website.fr-par.scw.cloud")
        == "photos-site-abc123"
    )
    assert (
        normalize_bucket_name("https://photos-site-abc123.s3-website.fr-par.scw.cloud/")
        == "photos-site-abc123"
    )
    assert (
        normalize_bucket_name("https://s3.fr-par.scw.cloud/photos-site-abc123")
        == "photos-site-abc123"
    )


def test_config_bucket_nomme_comme_le_domaine():
    # bucket = domaine perso → SITE_BASE_URL par défaut = https://<domaine>
    cfg = load_config(make_env(S3_BUCKET="photos.goossaertcosyn.fr"))
    assert cfg.s3_bucket == "photos.goossaertcosyn.fr"
    assert cfg.site_base_url == "https://photos.goossaertcosyn.fr"


def test_config_bucket_en_url():
    cfg = load_config(make_env(S3_BUCKET="https://photos-site-610ad9ef.s3-website.fr-par.scw.cloud"))
    assert cfg.s3_bucket == "photos-site-610ad9ef"
    assert cfg.site_base_url == "https://photos-site-610ad9ef.s3-website.fr-par.scw.cloud"


def test_config_index_ttl():
    assert load_config(make_env()).index_ttl_hours == 6.0
    assert load_config(make_env(INDEX_TTL_HOURS="0")).index_ttl_hours == 0.0
    assert load_config(make_env()).list_workers == 8
    assert load_config(make_env(LIST_WORKERS="16")).list_workers == 16


def test_config_placeholder_non_remplace():
    with pytest.raises(ConfigError, match="placeholder"):
        load_config(make_env(NC_URL="https://<ton-cloud>/remote.php/dav/files/<user>"))


def test_config_mode_invalide():
    with pytest.raises(ConfigError, match="MODE"):
        load_config(make_env(MODE="nimportequoi"))


def test_config_overrides():
    cfg = load_config(make_env(MODE="feed", DAILY_COUNT="30"), mode="daily", count=5)
    assert cfg.mode == "daily"
    assert cfg.daily_count == 5


def test_config_site_dir_invalide(tmp_path):
    with pytest.raises(ConfigError, match="SITE_DIR"):
        load_config(make_env(SITE_DIR=str(tmp_path / "inexistant")))


def test_config_site_dir_defaut_local():
    env = make_env()
    del env["SITE_DIR"]
    assert load_config(env).site_dir == SITE_DIR


@pytest.mark.parametrize("package_relative", ["photos_site", "src/photos_site"])
def test_default_site_dir_dans_le_zip_de_la_fonction(tmp_path, monkeypatch, package_relative):
    import photos_site.config as config

    package_dir = tmp_path / package_relative
    package_dir.mkdir(parents=True)
    site_dir = package_dir.parent / "site"
    site_dir.mkdir()
    monkeypatch.setattr(config, "__file__", str(package_dir / "config.py"))

    assert config._default_site_dir() == site_dir


def test_parse_env_file_commentaires(tmp_path):
    f = tmp_path / "photos-site.env"
    f.write_text(
        "# commentaire pleine ligne\n"
        "\n"
        "NC_TOKEN=abc123   # Nextcloud → Réglages → Sécurité\n"
        "SITE_PASSWORD=\"mot # avec hash\"\n"
        "NC_URL=https://cloud.example.org/remote.php/dav/files/alice\n",
        encoding="utf-8",
    )
    valeurs = parse_env_file(f)
    assert valeurs["NC_TOKEN"] == "abc123"  # commentaire inline retiré (même avec →)
    assert valeurs["SITE_PASSWORD"] == "mot # avec hash"  # protégé par les guillemets
    assert valeurs["NC_URL"] == "https://cloud.example.org/remote.php/dav/files/alice"
    assert parse_env_file(tmp_path / "absent.env") == {}


def test_parse_env_file_style_export(tmp_path):
    f = tmp_path / "env"
    f.write_text("export NC_TOKEN=abc123\nexport MODE=feed\n", encoding="utf-8")
    valeurs = parse_env_file(f)
    assert valeurs == {"NC_TOKEN": "abc123", "MODE": "feed"}


def test_choisir_fichier_env(tmp_path, monkeypatch):
    import photos_site.config as config

    monkeypatch.setattr(config, "DEFAULT_ENV_FILE", tmp_path / "absent.env")
    monkeypatch.setattr(config, "REPO_ENV_FILE", tmp_path / "aussi-absent.env")
    assert choisir_fichier_env() == tmp_path / "absent.env"
    monkeypatch.setattr(config, "REPO_ENV_FILE", tmp_path / ".env")
    (tmp_path / ".env").write_text("MODE=feed\n", encoding="utf-8")
    assert choisir_fichier_env() == tmp_path / ".env"  # repli .env du repo
    assert choisir_fichier_env(tmp_path / "explicite.env") == tmp_path / "explicite.env"
