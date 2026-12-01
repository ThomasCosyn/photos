"""Handler Scaleway Serverless Function : build quotidien déclenché par un cron.

Déploiement (voir README) : fonction Python avec les secrets en variables
d'environnement réglées dans la console Scaleway (SITE_PASSWORD, NC_TOKEN,
SCW_* ; Secret Manager optionnel) et un trigger cron, ex. `0 4 * * *` (UTC)
pour un build vers 5-6 h du matin heure de Paris.

Scaleway appelle `handler(event, context)` ; le résumé du build est renvoyé en
JSON (visible dans les logs de la fonction).
"""

from __future__ import annotations

import json
import logging

from .build import run_build
from .config import load_config

logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")


def handler(event, context):  # noqa: ANN001, ANN201 — signature imposée par Scaleway
    cfg = load_config()
    overrides = event.get("overrides") if isinstance(event, dict) else None
    dry_run = bool(overrides and overrides.get("dry_run"))
    resume = run_build(cfg, dry_run=dry_run)
    return {"statusCode": 200, "body": json.dumps(resume, ensure_ascii=False)}
