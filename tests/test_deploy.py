"""Tests des fichiers de déploiement (bucket policy au format Scaleway)."""

import importlib.util
import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def _load_setup_bucket():
    spec = importlib.util.spec_from_file_location("setup_bucket", DEPLOY / "setup_bucket.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_policy_file_json_valide_format_scaleway():
    policy = json.loads((DEPLOY / "bucket-policy.json").read_text(encoding="utf-8"))
    public, builder = policy["Statement"]
    assert public["Action"] == "s3:GetObject"
    assert public["Principal"] == "*"
    # Format Scaleway : chemin relatif au bucket, PAS un ARN arn:aws:s3:::...
    assert public["Resource"] == "__BUCKET__/*"
    assert "arn:" not in json.dumps(policy)
    # Le builder doit être explicitement autorisé (piège Scaleway : avec une bucket
    # policy, tout principal doit y figurer, sinon AccessDenied)
    assert builder["Principal"] == {"SCW": "__PRINCIPAL__"}
    # s3:* (les actions de config bucket type s3:PutBucketWebsite sont invalides
    # dans une bucket policy Scaleway → MalformedPolicy invalid action)
    assert builder["Action"] == "s3:*"
    assert builder["Resource"] == ["__BUCKET__", "__BUCKET__/*"]


def test_render_policy_substitue_et_valide():
    module = _load_setup_bucket()
    rendu = module.render_policy("photos-site", "user_id:abc-123")
    doc = json.loads(rendu)
    assert doc["Statement"][0]["Resource"] == "photos-site/*"
    assert doc["Statement"][1]["Principal"] == {"SCW": "user_id:abc-123"}
    assert "__" not in rendu


def test_principal_from_info():
    module = _load_setup_bucket()
    assert module.principal_from_info({"user_id": "u-1"}) == "user_id:u-1"
    assert module.principal_from_info({"application_id": "app-9"}) == "application_id:app-9"
    assert module.principal_from_info({}) is None


def test_update_env_file(tmp_path):
    module = _load_setup_bucket()
    f = tmp_path / "photos-site.env"
    f.write_text(
        "# config\nNC_URL=https://cloud.example.org/x\nS3_BUCKET=photos-site-610ad9ef\n"
        "SITE_PASSWORD=secret\n",
        encoding="utf-8",
    )
    assert module.update_env_file(f, "photos.goossaertcosyn.fr", "https://photos.goossaertcosyn.fr")
    contenu = f.read_text(encoding="utf-8")
    assert "S3_BUCKET=photos.goossaertcosyn.fr" in contenu
    assert "SITE_BASE_URL=https://photos.goossaertcosyn.fr" in contenu
    assert "NC_URL=https://cloud.example.org/x" in contenu  # le reste est préservé
    assert "# config" in contenu
    assert "SITE_PASSWORD=secret" in contenu
    assert oct(f.stat().st_mode)[-3:] == "600"
    # idempotent
    assert not module.update_env_file(f, "photos.goossaertcosyn.fr", "https://photos.goossaertcosyn.fr")
    # fichier absent : ne crée rien
    assert not module.update_env_file(tmp_path / "absent.env", "b", None)


def test_bucket_from_domain():
    module = _load_setup_bucket()
    assert module.bucket_from_domain("photos.goossaertcosyn.fr") == "photos.goossaertcosyn.fr"
    assert module.bucket_from_domain("Photos.Example.FR.") == "photos.example.fr"
    with pytest.raises(ValueError, match="--domain invalide"):
        module.bucket_from_domain("pas un domaine")
    with pytest.raises(ValueError, match="--domain invalide"):
        module.bucket_from_domain("sanspoint")


def test_normalize_principal(monkeypatch):
    module = _load_setup_bucket()
    # préfixe explicite : tel quel
    assert module.normalize_principal("user_id:u-1", "s") == "user_id:u-1"
    assert module.normalize_principal("application_id:app-9", "s") == "application_id:app-9"
    # UUID nu : résolu via l'API IAM (users 404, applications 200)
    reponses = {"users": 404, "applications": 200}

    def fake_get(url, headers=None, timeout=None):
        kind = url.rsplit("/", 2)[-2]

        class R:
            status_code = reponses[kind]

        return R()

    monkeypatch.setattr("requests.get", fake_get)
    assert module.normalize_principal("0daccfd8-1c4b", "s") == "application_id:0daccfd8-1c4b"


def test_api_key_info_envoie_le_token_auth(monkeypatch):
    module = _load_setup_bucket()
    captures = {}

    class R:
        status_code = 200

        def json(self):
            return {"project_id": "p-1", "user_id": "u-1"}

    def fake_get(url, headers=None, timeout=None):
        captures["headers"] = headers
        return R()

    monkeypatch.setattr("requests.get", fake_get)
    info = module.api_key_info("SCWxxx", "secret-abc")
    assert info["user_id"] == "u-1"
    assert captures["headers"]["X-Auth-Token"] == "secret-abc"  # obligatoire côté Scaleway


def test_hash8_deterministe_et_court():
    module = _load_setup_bucket()
    assert len(module.hash8("a", "b")) == 8
    assert module.hash8("a", "b") == module.hash8("a", "b")
    assert module.hash8("a") != module.hash8("b")


def test_derive_bucket_name():
    module = _load_setup_bucket()
    nom = module.derive_bucket_name("photos-site", "project-123")
    assert nom.startswith("photos-site-") and len(nom) == len("photos-site-") + 8
    assert nom == module.derive_bucket_name("photos-site", "project-123")  # idempotent
    assert nom != module.derive_bucket_name("photos-site", "project-456")  # unique par projet
    assert nom != module.derive_bucket_name("photos-site", "project-123", salt="1")  # sel


def _client_error(code: str, status: int, operation: str = "HeadBucket"):
    return ClientError(
        {"Error": {"Code": code, "Message": "m"}, "ResponseMetadata": {"HTTPStatusCode": status}},
        operation,
    )


class _FakeClient:
    """Client S3 factice : HeadBucket échoue toujours (403 Scaleway, même si le
    bucket n'existe pas), CreateBucket échoue selon `create_errors` puis réussit."""

    def __init__(self, create_errors=None):
        self.create_errors = list(create_errors or [])
        self.created: list[str] = []

    def head_bucket(self, Bucket):
        raise _client_error("AccessDenied", 403)

    def create_bucket(self, Bucket, CreateBucketConfiguration):
        self.created.append(Bucket)
        if self.create_errors:
            raise self.create_errors.pop(0)


class _OwnedClient(_FakeClient):
    def head_bucket(self, Bucket):
        return {}


def test_bucket_state():
    module = _load_setup_bucket()
    assert module.bucket_state(_OwnedClient(), "b") == "owned"
    # Scaleway renvoie 403 même pour un bucket inexistant : on tente CreateBucket
    assert module.bucket_state(_FakeClient(), "b") == "absent"


def test_ensure_bucket_cree_si_absent():
    module = _load_setup_bucket()
    client = _FakeClient()
    nom = module.ensure_bucket(
        client, region="fr-par", bucket_base="photos-site", project_id="p1", explicit=None
    )
    assert nom.startswith("photos-site-") and len(nom) == len("photos-site-") + 8
    assert client.created == [nom]


def test_ensure_bucket_reutilise_si_deja_la():
    module = _load_setup_bucket()
    client = _OwnedClient()
    nom = module.ensure_bucket(
        client, region="fr-par", bucket_base="photos-site", project_id="p1", explicit=None
    )
    assert nom.startswith("photos-site-") and client.created == []  # pas de création


def test_ensure_bucket_retry_avec_sel_si_pris():
    module = _load_setup_bucket()
    pris = _client_error("BucketNameAlreadyExists", 409, operation="CreateBucket")
    client = _FakeClient(create_errors=[pris])
    nom = module.ensure_bucket(
        client, region="fr-par", bucket_base="photos-site", project_id="p1", explicit=None
    )
    assert len(client.created) == 2 and client.created[0] != client.created[1]
    assert nom == client.created[-1]


def test_is_permission_error():
    module = _load_setup_bucket()
    assert module.is_permission_error(_client_error("Forbidden", 403))
    assert module.is_permission_error(_client_error("AccessDenied", 403, operation="CreateBucket"))
    assert not module.is_permission_error(
        _client_error("BucketNameAlreadyExists", 409, operation="CreateBucket")
    )


def test_ensure_bucket_nom_explicite_pris_leve():
    module = _load_setup_bucket()
    pris = _client_error("BucketNameAlreadyExists", 409, operation="CreateBucket")
    client = _FakeClient(create_errors=[pris])
    with pytest.raises(ClientError):
        module.ensure_bucket(
            client, region="fr-par", bucket_base="photos-site", project_id="p1",
            explicit="mon-bucket",
        )
