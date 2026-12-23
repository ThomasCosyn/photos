"""Configuration du builder : variables d'environnement (et fichier env optionnel).

Les secrets (mot de passe du site, token Nextcloud, clés S3) ne vivent que dans
les variables d'environnement de la fonction cron (définies dans la console
Scaleway ; Secret Manager optionnel). Ils ne sont jamais écrits dans le bucket.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)


def _default_site_dir() -> Path:
    module_path = Path(__file__).resolve()
    candidates = [parent / "site" for parent in module_path.parents[1:3]]
    return next((candidate for candidate in candidates if candidate.is_dir()), candidates[0])


DEFAULT_ENV_FILE = Path.home() / ".config" / "photos-site.env"
REPO_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
DEFAULT_SITE_DIR = _default_site_dir()


def choisir_fichier_env(explicite: Path | None = None) -> Path:
    """Ordre de priorité : --env-file > ~/.config/photos-site.env > .env (racine du repo)."""
    if explicite is not None:
        return explicite
    for candidat in (DEFAULT_ENV_FILE, REPO_ENV_FILE):
        if candidat.is_file():
            return candidat
    return DEFAULT_ENV_FILE


class ConfigError(RuntimeError):
    """Configuration invalide (variable manquante ou incohérente)."""


@dataclass
class Config:
    """Toute la configuration d'un build."""

    nc_url: str
    nc_user: str
    nc_token: str
    nc_public_url: str
    photos_dir: str = "Photos"
    mode: str = "daily"  # "daily" | "feed"
    daily_count: int = 12
    site_password: str = ""
    site_title: str = "Photos"
    site_intro: str = ""
    site_base_url: str = ""  # endpoint website du bucket, ex. https://<bucket>.s3-website.fr-par.scw.cloud
    site_dir: Path = field(default=DEFAULT_SITE_DIR)
    tz: str = "Europe/Paris"
    s3_endpoint: str = ""
    s3_region: str = "fr-par"
    s3_bucket: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    image_prefix: str = "p"  # les images copiées dans le bucket vivent sous "p/<date>-<uuid>/"
    max_width: int = 1600
    webp_quality: int = 82
    index_ttl_hours: float = 6.0  # durée de validité du cache de l'index des photos (0 = jamais)
    list_workers: int = 8  # dossiers listés en parallèle pendant le PROPFIND

    @property
    def manifest_key(self) -> str:
        return "manifest.json"


def parse_env_file(chemin: Path) -> dict[str, str]:
    """Lit un fichier « KEY=VALUE ».

    Sont ignorés : lignes vides, commentaires pleine ligne (« # … ») et
    commentaires inline (« VALUE  # … », sauf si VALUE est entre guillemets).
    """
    valeurs: dict[str, str] = {}
    if not chemin.is_file():
        return valeurs
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, _, valeur = ligne.partition("=")
        cle = cle.strip()
        if cle.startswith("export "):  # style « export KEY=VALUE » accepté
            cle = cle[len("export "):].strip()
        valeur = valeur.strip()
        if valeur[:1] in ("\"", "'"):  # valeur quotée : on prend entre les guillemets
            fin = valeur.find(valeur[0], 1)
            valeur = valeur[1:fin] if fin != -1 else valeur[1:]
        else:
            valeur = re.sub(r"\s+#.*$", "", valeur)  # commentaire inline
        valeurs[cle.strip()] = valeur
    return valeurs


def normalize_bucket_name(valeur: str) -> str:
    """Extrait le nom de bucket d'une valeur qui peut être un nom simple ou une URL.

    Accepte : « photos-site-abc123 »,
    « https://photos-site-abc123.s3-website.fr-par.scw.cloud » (endpoint website),
    « https://s3.fr-par.scw.cloud/photos-site-abc123 » (style path).
    """
    v = valeur.strip()
    if "://" in v:
        s = urlsplit(v)
        host, path = s.netloc, s.path.strip("/")
        if ".s3-website." in host:
            return host.split(".s3-website.", 1)[0]
        if host.startswith("s3.") and path:
            return path.split("/")[-1]
        return host.split(".", 1)[0]
    return v.split("/")[0].strip()


def _derive_public_url(nc_url: str) -> str:
    s = urlsplit(nc_url)
    if not s.scheme or not s.netloc:
        raise ConfigError(f"NC_URL invalide : {nc_url!r}")
    return f"{s.scheme}://{s.netloc}"


def load_config(
    env: dict[str, str] | None = None,
    *,
    mode: str | None = None,
    count: int | None = None,
    site_dir: Path | str | None = None,
) -> Config:
    """Construit la Config depuis un mapping (os.environ par défaut).

    Lève ConfigError si une variable requise manque.
    """
    env = dict(os.environ if env is None else env)
    requis = [
        "NC_URL", "NC_USER", "NC_TOKEN", "SITE_PASSWORD",
        "S3_BUCKET", "SCW_ACCESS_KEY", "SCW_SECRET_KEY",
    ]
    manquants = [c for c in requis if not env.get(c)]
    if manquants:
        raise ConfigError(f"Variable(s) d'environnement manquante(s) : {', '.join(manquants)}")
    for cle in requis:
        valeur = env[cle]
        if "<" in valeur and ">" in valeur:
            raise ConfigError(
                f"{cle} contient encore un placeholder du README ({valeur!r}) — "
                "remplace les exemples <...> par tes vraies valeurs."
            )

    region = env.get("S3_REGION", "fr-par")
    bucket = normalize_bucket_name(env["S3_BUCKET"])
    if bucket != env["S3_BUCKET"].strip():
        log.warning(
            "S3_BUCKET était une URL (%s) — nom de bucket retenu : %s",
            env["S3_BUCKET"], bucket,
        )
    cfg = Config(
        nc_url=env["NC_URL"].rstrip("/"),
        nc_user=env["NC_USER"],
        nc_token=env["NC_TOKEN"],
        nc_public_url=env.get("NC_PUBLIC_URL") or _derive_public_url(env["NC_URL"]),
        photos_dir=env.get("NC_PHOTOS_DIR", "Photos").strip("/"),
        mode=(mode or env.get("MODE", "daily")).strip().lower(),
        daily_count=count if count is not None else int(env.get("DAILY_COUNT", "12")),
        site_password=env["SITE_PASSWORD"],
        site_title=env.get("SITE_TITLE", "Photos"),
        site_intro=env.get("SITE_INTRO", ""),
        site_base_url=(
            env.get("SITE_BASE_URL")
            or (f"https://{bucket}" if "." in bucket else f"https://{bucket}.s3-website.{region}.scw.cloud")
        ).rstrip("/"),
        site_dir=Path(site_dir or env.get("SITE_DIR") or DEFAULT_SITE_DIR),
        tz=env.get("TZ", "Europe/Paris"),
        s3_endpoint=env.get("S3_ENDPOINT") or f"https://s3.{region}.scw.cloud",
        s3_region=region,
        s3_bucket=bucket,
        s3_access_key=env["SCW_ACCESS_KEY"],
        s3_secret_key=env["SCW_SECRET_KEY"],
        image_prefix=env.get("IMAGE_PREFIX", "p"),
        max_width=int(env.get("MAX_WIDTH", "1600")),
        webp_quality=int(env.get("WEBP_QUALITY", "82")),
        index_ttl_hours=float(env.get("INDEX_TTL_HOURS", "6")),
        list_workers=int(env.get("LIST_WORKERS", "8")),
    )
    if cfg.mode not in ("daily", "feed"):
        raise ConfigError(f"MODE invalide : {cfg.mode!r} (attendu : daily ou feed)")
    if cfg.daily_count < 1:
        raise ConfigError("DAILY_COUNT doit être >= 1")
    if not cfg.site_dir.is_dir():
        raise ConfigError(f"SITE_DIR introuvable : {cfg.site_dir}")
    return cfg
