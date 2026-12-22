"""Orchestration du build quotidien (ou du feed complet).

Mode « daily » (défaut) :
    liste les images Nextcloud `Photos/YYYY/MM`, tire DAILY_COUNT photos seedées
    par la date du jour (Europe/Paris), les optimise (WebP + LQIP), les copie
    dans le bucket sous `p/<yyyymmdd>-<uuid>/<uuid>.webp` (clés aléatoires,
    listing du bucket interdit), puis publie `manifest.json` chiffré et les
    fichiers statiques. Les anciens préfixes `p/` sont supprimés.

Mode « feed » :
    aucune image n'est copiée ; le manifeste chiffré référence toutes les photos
    via un lien public Nextcloud en lecture seule (`/s/<token>/download?path=...`)
    et la page charge en scroll infini. Le token n'est lisible qu'avec le mot
    de passe (manifeste chiffré).

Dans les deux modes, `manifest.json` est écrit **en dernier** : si le build
échoue en cours de route, l'ancien manifeste reste en place.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import date, datetime, timezone
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

from .config import Config
from .images import optimize
from .manifest import build_manifest, encrypt_manifest, pick_daily
from .months import label_for
from .nextcloud import Nextcloud, RemoteFile
from .s3 import S3Store

log = logging.getLogger("photos_site.build")

SITE_FILES = [
    ("index.html", "text/html; charset=utf-8", "no-cache"),
    ("app.js", "text/javascript; charset=utf-8", "public, max-age=86400"),
    ("style.css", "text/css; charset=utf-8", "public, max-age=86400"),
    ("manifest.webmanifest", "application/manifest+json", "public, max-age=86400"),
    ("sw.js", "text/javascript; charset=utf-8", "no-cache"),  # le SW doit se mettre à jour
    ("icon.svg", "image/svg+xml", "public, max-age=86400"),
]

PWA_ICON_SIZES = (192, 512)  # icônes PNG générées à la volée (Pillow) pour le manifest

MANIFEST_CONTENT_TYPE = "application/json"
MANIFEST_CACHE_CONTROL = "no-cache"
IMAGE_CACHE_CONTROL = "public, max-age=86400"


class BuildError(RuntimeError):
    """Build impossible (ex. aucune image trouvée) — on ne touche à rien au bucket."""


def index_cache_key(site_password: str) -> str:
    """Clé du cache de l'index des photos dans le bucket.

    La bucket policy rend tout objet lisible en GetObject : la seule protection
    est l'imprédictibilité de la clé, dérivée du mot de passe du site (sha256).
    """
    digest = hashlib.sha256(f"index:{site_password}".encode()).hexdigest()[:16]
    return f"state/{digest}/photos-index.json"


def _load_index(cfg: Config, nc: Nextcloud, s3: S3Store, dry_run: bool) -> tuple[list, str]:
    """Index des images : cache bucket si frais (TTL), sinon listing WebDAV complet.

    Retourne (fichiers, source) avec source = "cache" | "webdav".
    """
    cle = index_cache_key(cfg.site_password)
    if cfg.index_ttl_hours > 0:
        brut = s3.get(cle)
        if brut is not None:
            try:
                data = json.loads(brut.decode("utf-8"))
                age_h = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(data["fetched_at"])
                ).total_seconds() / 3600
                if age_h < cfg.index_ttl_hours:
                    fichiers = [RemoteFile(f["path"], f["size"]) for f in data["files"]]
                    log.info("Index en cache (%s, %.1f h) : %d images", cle, age_h, len(fichiers))
                    return fichiers, "cache"
            except (ValueError, KeyError) as exc:
                log.warning("Cache d'index illisible (%s) — re-listing WebDAV", exc)
    log.info(
        "Listing WebDAV complet sous %s (parallèle ; peut prendre un moment "
        "avec beaucoup de photos)…",
        cfg.photos_dir,
    )
    fichiers = nc.list_images(cfg.photos_dir, workers=cfg.list_workers)
    if fichiers and not dry_run:
        payload = {
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "photos_dir": cfg.photos_dir,
            "files": [{"path": f.path, "size": f.size} for f in fichiers],
        }
        corps = json.dumps(payload).encode("utf-8")
        s3.put(cle, corps, "application/json", "no-cache", acl="private")
        log.info("Index mis en cache : %s (%d images)", cle, len(fichiers))
    return fichiers, "webdav"


def _today(cfg: Config, today: date | None) -> date:
    if today is not None:
        return today
    return datetime.now(ZoneInfo(cfg.tz)).date()


def _upload_site_files(cfg: Config, s3: S3Store) -> list[str]:
    uploades = []
    for nom, content_type, cache_control in SITE_FILES:
        source = cfg.site_dir / nom
        if not source.is_file():
            raise BuildError(f"Fichier du site introuvable : {source}")
        s3.put(nom, source.read_bytes(), content_type, cache_control)
        uploades.append(nom)
    for taille in PWA_ICON_SIZES:  # icônes PWA générées (PNG)
        from .pwa import make_icon_png

        cle = f"icon-{taille}.png"
        s3.put(cle, make_icon_png(taille), "image/png", "public, max-age=86400")
        uploades.append(cle)
    return uploades


def _cleanup_old_prefixes(cfg: Config, s3: S3Store, today: date, dry_run: bool) -> list[str]:
    """Supprime les préfixes `p/<date>-...` des jours précédents."""
    supprimes: list[str] = []
    tag_aujourdhui = f"{today:%Y%m%d}"
    for prefix in s3.list_prefixes(f"{cfg.image_prefix}/", "/"):
        tag = prefix.rstrip("/").split("/")[-1][:8]
        if tag == tag_aujourdhui:
            continue
        cles = s3.list_keys(prefix)
        if cles and not dry_run:
            s3.delete(cles)
        supprimes.append(prefix)
        log.info("Préfixe supprimé : %s (%d objets)", prefix, len(cles))
    return supprimes


def run_build(
    cfg: Config,
    nc: Nextcloud | None = None,
    s3: S3Store | None = None,
    today: date | None = None,
    dry_run: bool = False,
) -> dict:
    """Exécute un build complet et retourne un résumé (JSON-séralisable)."""
    nc = nc or Nextcloud(cfg.nc_url, cfg.nc_user, cfg.nc_token, cfg.nc_public_url)
    s3 = s3 or S3Store(
        cfg.s3_endpoint, cfg.s3_region, cfg.s3_bucket, cfg.s3_access_key, cfg.s3_secret_key
    )
    jour = _today(cfg, today)
    genere_le = datetime.now(timezone.utc).isoformat(timespec="seconds")
    log.info("Bucket cible : %s — site servi sur : %s", cfg.s3_bucket, cfg.site_base_url)

    debut_build = time.monotonic()
    log.info("Phase 1/3 : index des images sous %s…", cfg.photos_dir)
    fichiers, index_source = _load_index(cfg, nc, s3, dry_run)
    if not fichiers:
        raise BuildError(f"Aucune image trouvée sous {cfg.photos_dir} — manifeste non modifié.")
    log.info("%d images trouvées (source : %s)", len(fichiers), index_source)

    if cfg.mode == "daily":
        log.info("Phase 2/3 : tirage du jour + téléchargement/conversion WebP…")
        photos = _build_daily(cfg, nc, s3, fichiers, jour, dry_run)
    else:
        log.info("Phase 2/3 : préparation du feed (lien public Nextcloud)…")
        photos = _build_feed(cfg, nc, fichiers)
    log.info("Phase 3/3 : upload vers S3 + manifeste chiffré…")

    manifest = build_manifest(
        mode=cfg.mode,
        title=cfg.site_title,
        intro=cfg.site_intro,
        generated_at=genere_le,
        day=jour.isoformat(),
        photos=photos,
    )
    enveloppe = encrypt_manifest(manifest, cfg.site_password)

    if not dry_run:
        uploades = _upload_site_files(cfg, s3)
        cles_images = [
            p["src"].split("/", 3)[-1] for p in photos if p["src"].startswith(cfg.site_base_url)
        ]
        s3.put(cfg.manifest_key, enveloppe, MANIFEST_CONTENT_TYPE, MANIFEST_CACHE_CONTROL)
        supprimes = _cleanup_old_prefixes(cfg, s3, jour, dry_run)
    else:
        uploades = [nom for nom, _, _ in SITE_FILES] + [f"icon-{t}.png" for t in PWA_ICON_SIZES]
        cles_images = []
        supprimes = []

    resume = {
        "mode": cfg.mode,
        "day": jour.isoformat(),
        "generated_at": genere_le,
        "total_images": len(fichiers),
        "index_source": index_source,
        "photos": len(photos),
        "manifest_key": cfg.manifest_key,
        "site_files": uploades,
        "image_keys": cles_images if cfg.mode == "daily" else [],
        "deleted_prefixes": supprimes,
        "dry_run": dry_run,
        "duration_s": round(time.monotonic() - debut_build, 1),
    }
    log.info("Build terminé : %s", resume)
    return resume


def _build_daily(
    cfg: Config,
    nc: Nextcloud,
    s3: S3Store,
    fichiers,
    jour: date,
    dry_run: bool,
) -> list[dict]:
    """Tire les photos du jour, les copie dans le bucket, retourne les entrées du manifeste."""
    choisis = pick_daily(fichiers, cfg.daily_count, jour)
    prefix = f"{cfg.image_prefix}/{jour:%Y%m%d}-{uuid4().hex}"
    entrees: list[dict] = []
    for i, f in enumerate(choisis, 1):
        t0 = time.monotonic()
        data = nc.download(f.path)
        opt = optimize(data, f.name, cfg.max_width, cfg.webp_quality)
        cle = f"{prefix}/{uuid4().hex}{opt.ext}"
        if not dry_run:
            s3.put(cle, opt.data, opt.content_type, IMAGE_CACHE_CONTROL)
        log.info(
            "Photo %d/%d : %s (%.1f Mo -> %d ko WebP, %.1f s)",
            i, len(choisis), f.path, len(data) / 1e6, len(opt.data) // 1024, time.monotonic() - t0,
        )
        entrees.append(
            {
                "src": f"{cfg.site_base_url}/{cle}",
                "w": opt.width,
                "h": opt.height,
                "lqip": opt.lqip,
                "label": label_for(f.path, cfg.photos_dir),
                "name": f.name,
                "path": f.path,
            }
        )
    return entrees


def _build_feed(cfg: Config, nc: Nextcloud, fichiers) -> list[dict]:
    """Toutes les photos, triées du plus récent au plus ancien, via le lien public."""
    token = nc.ensure_public_share(cfg.photos_dir)
    base = nc.share_download_base(token)
    entrees: list[dict] = []
    for f in sorted(fichiers, key=lambda x: x.path, reverse=True):
        src = base + quote("/" + f.path, safe="/")
        entrees.append(
            {
                "src": src,
                "w": None,
                "h": None,
                "lqip": None,
                "label": label_for(f.path, cfg.photos_dir),
                "name": f.name,
                "path": f.path,
            }
        )
    log.info("Feed : %d photos via le lien public (token en …%s)", len(entrees), token[-4:])
    return entrees
