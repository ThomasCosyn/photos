"""Test croisé : le JavaScript de la page (WebCrypto, via Node) doit déchiffrer
une enveloppe produite par le builder Python (cryptography) — et refuser un
mauvais mot de passe. Ignoré si Node n'est pas installé."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from photos_site.manifest import encrypt_manifest

NODE = shutil.which("node")
APP_JS = Path(__file__).resolve().parents[1] / "site" / "app.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js requis pour ce test")

ITER_TEST = 1000

SCRIPT = (
    "const {decryptEnvelope} = require(process.argv[1]);"
    "const env = require(process.argv[2]);"
    "const mdp = process.argv[3];"
    "decryptEnvelope(mdp, env)"
    "  .then(r => { console.log(JSON.stringify(r.manifest)); })"
    "  .catch(e => { console.error(String(e)); process.exit(1); });"
)


def _node_decrypt(tmp_path: Path, envelope: dict, mdp: str) -> subprocess.CompletedProcess:
    fichier_env = tmp_path / "enveloppe.json"
    fichier_env.write_text(json.dumps(envelope), encoding="utf-8")
    return subprocess.run(
        [NODE, "-e", SCRIPT, str(APP_JS), str(fichier_env), mdp],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_app_js_dechiffre_enveloppe_python(tmp_path):
    manifest = {
        "mode": "daily",
        "title": "Mémoire vive",
        "photos": [{"src": "https://x/p/1.webp", "label": "Juillet 2024", "lqip": "data:…"}],
    }
    enveloppe = json.loads(encrypt_manifest(manifest, "mot-de-passe-é", iterations=ITER_TEST))
    proc = _node_decrypt(tmp_path, enveloppe, "mot-de-passe-é")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == manifest


def test_app_js_mauvais_mot_de_passe(tmp_path):
    enveloppe = json.loads(encrypt_manifest({"secret": 42}, "bon", iterations=ITER_TEST))
    proc = _node_decrypt(tmp_path, enveloppe, "mauvais")
    assert proc.returncode != 0
