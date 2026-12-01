"""Tests des fichiers de déploiement (bucket policy au format Scaleway)."""

import importlib.util
import json
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def _load_setup_bucket():
    spec = importlib.util.spec_from_file_location("setup_bucket", DEPLOY / "setup_bucket.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_policy_file_json_valide_format_scaleway():
    policy = json.loads((DEPLOY / "bucket-policy.json").read_text(encoding="utf-8"))
    statement = policy["Statement"][0]
    assert statement["Action"] == "s3:GetObject"
    assert statement["Principal"] == "*"
    # Format Scaleway : chemin relatif au bucket, PAS un ARN arn:aws:s3:::...
    assert statement["Resource"] == "__BUCKET__/*"
    assert "arn:" not in json.dumps(policy)


def test_render_policy_substitue_et_valide():
    module = _load_setup_bucket()
    rendu = module.render_policy("photos-site")
    doc = json.loads(rendu)
    assert doc["Statement"][0]["Resource"] == "photos-site/*"
