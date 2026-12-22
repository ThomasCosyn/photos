"""Ligne de commande : `photos-site-build`.

Usage typique (cron Scaleway Serverless Function, ou n'importe quel cron) :

    photos-site-build                 # build du jour, MODE/DAILY_COUNT via l'env
    photos-site-build --dry-run       # affiche le plan sans rien uploader
    photos-site-build --mode feed     # feed infini (toutes les photos)
    photos-site-build --date 2025-01-15 --dry-run   # rejouer un jour précis

Variables d'environnement requises : NC_URL, NC_USER, NC_TOKEN, SITE_PASSWORD,
S3_BUCKET, SCW_ACCESS_KEY, SCW_SECRET_KEY (voir README). Un fichier env
(~/.config/photos-site.env ou --env-file) fournit les valeurs par défaut.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date
from pathlib import Path

from .build import run_build
from .config import ConfigError, choisir_fichier_env, load_config, parse_env_file

log = logging.getLogger("photos_site.cli")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="photos-site-build",
        description="Construit le site statique (manifeste chiffré + images) dans le bucket S3.",
    )
    parser.add_argument("--mode", choices=["daily", "feed"], help="mode (défaut: MODE ou daily)")
    parser.add_argument("--count", type=int, help="nb photos daily (défaut: DAILY_COUNT ou 12)")
    parser.add_argument("--date", help="jour YYYY-MM-DD du tirage (défaut: aujourd'hui, TZ)")
    parser.add_argument("--site-dir", type=Path, help="dossier statique (défaut: site/ du repo)")
    parser.add_argument("--env-file", type=Path, help="fichier KEY=VALUE optionnel")
    parser.add_argument("--dry-run", action="store_true", help="ne rien uploader, afficher le plan")
    parser.add_argument("--refresh-index", action="store_true",
                        help="ignore le cache de l'index des photos et re-liste tout le WebDAV")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s - %(message)s",
    )
    for nom in ("botocore", "urllib3", "boto3"):  # -v lisible sans le bruit des SDK
        logging.getLogger(nom).setLevel(logging.WARNING)

    env_file = choisir_fichier_env(args.env_file)
    valeurs_fichier = parse_env_file(env_file)
    if valeurs_fichier:
        log.info("Fichier env chargé : %s (%d variables)", env_file, len(valeurs_fichier))
    else:
        log.warning(
            "Aucun fichier env trouvé (%s) : seules les variables du shell sont utilisées. "
            "Crée ~/.config/photos-site.env, ou .env à la racine du repo, ou passe --env-file.",
            env_file,
        )
    env = dict(valeurs_fichier)
    env.update(os.environ)  # le shell gagne sur le fichier

    try:
        cfg = load_config(env, mode=args.mode, count=args.count, site_dir=args.site_dir)
        if args.refresh_index:
            cfg.index_ttl_hours = 0.0
        today = date.fromisoformat(args.date) if args.date else None
        resume = run_build(cfg, today=today, dry_run=args.dry_run)
    except (ConfigError, ValueError) as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    print(json.dumps(resume, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
