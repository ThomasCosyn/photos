"""Handler Scaleway Serverless Function : build quotidien déclenché par un cron.

Déploiement (voir README) : fonction Python avec les secrets en variables
d'environnement réglées dans la console Scaleway (SITE_PASSWORD, NC_TOKEN,
SCW_* ; Secret Manager optionnel) et un trigger cron, ex. `0 4 * * *` (UTC)
pour un build vers 5-6 h du matin heure de Paris.

ATTENTION : le runtime Scaleway charge ce fichier par son chemin, hors du
package — les imports relatifs y échouent ("attempted relative import with
no known parent package", HTTP 500). On remet donc la racine du zip sur
sys.path et on importe en absolu.

Scaleway appelle `handler(event, context)` ; le résumé du build est renvoyé en
JSON (visible dans les logs Cockpit/Grafana de la fonction).
"""

from __future__ import annotations

import json
import logging
import os
import sys

_RACINE_ZIP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _RACINE_ZIP not in sys.path:
    sys.path.insert(0, _RACINE_ZIP)

from photos_site.build import run_build  # noqa: E402
from photos_site.config import load_config  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")


def handler(event, context):  # noqa: ANN001, ANN201 — signature imposée par Scaleway
    cfg = load_config()
    overrides = event.get("overrides") if isinstance(event, dict) else None
    dry_run = bool(overrides and overrides.get("dry_run"))
    resume = run_build(cfg, dry_run=dry_run)
    return {"statusCode": 200, "body": json.dumps(resume, ensure_ascii=False)}
