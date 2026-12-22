#!/usr/bin/env python3
"""Crée et configure le bucket Scaleway Object Storage pour le site statique.

Usage (nom de bucket dérivé automatiquement) :

    python deploy/setup_bucket.py --region fr-par \
        --access-key "$SCW_ACCESS_KEY" --secret-key "$SCW_SECRET_KEY"

Usage (nom explicite) :

    python deploy/setup_bucket.py --bucket mon-site-photos --region fr-par ...

Les noms de bucket S3 sont **globalement uniques** : créer « photos-site »
échoue avec `BucketNameAlreadyExists` si un autre compte l'a déjà pris. Par
défaut, le script dérive donc un nom déterministe `<base>-<hash8>`, où
hash8 = sha256("<project_id>:<base>")[:8] : le hash dépend du projet Scaleway,
donc relancer le script retrouve le même bucket (idempotent) sans collision
avec les autres comptes. Si le nom dérivé est malgré tout pris (CreateBucket
renvoie BucketNameAlreadyExists), un sel est ajouté et on réessaie.

⚠️ Piège Scaleway : `HeadBucket` renvoie **403 même pour un bucket inexistant**
(pas de 404, pour ne pas divulguer les buckets des autres comptes). Il ne faut
donc PAS interpréter ce 403 comme « nom pris » : on tente `CreateBucket`, qui
est le seul à distinguer proprement « créé » / « déjà à nous » /
« BucketNameAlreadyExists » (pris par un autre compte).

Le script : crée le bucket s'il n'existe pas, active l'hébergement de site
statique (index.html), et applique la bucket policy qui n'autorise que
`s3:GetObject` au public — le listing du bucket reste interdit aux anonymes,
ce qui rend les clés d'images (UUID aléatoires) introuvables sans le manifeste.

⚠️ Grammaire des policies **Scaleway** (et non AWS) : le champ `Resource` est
un chemin relatif au bucket (`"<BUCKET_NAME>/*"`), PAS un ARN
(`arn:aws:s3:::...` — rejeté par Scaleway avec « MalformedPolicy: Policy has
invalid resource »). Voir https://www.scaleway.com/en/docs/s3-json-policy-grammar

Visibilité des objets : chez Scaleway, les objets sont privés par défaut, même
dans un bucket public. Le builder les upload avec l'ACL `public-read`
(`ACL="public-read"` dans put_object), ce qui suffit avec la policy ci-dessus.

Nécessite : pip install boto3 requests
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

POLICY_FILE = Path(__file__).parent / "bucket-policy.json"
IAM_API = "https://api.scaleway.com/iam/v1alpha1"
IAM_API_KEYS = f"{IAM_API}/api-keys"
MAX_ATTEMPTS = 6


def render_policy(bucket: str, principal: str) -> str:
    """Substitue bucket + principal IAM dans bucket-policy.json et valide le JSON."""
    policy = (
        POLICY_FILE.read_text(encoding="utf-8")
        .replace("__BUCKET__", bucket)
        .replace("__PRINCIPAL__", principal)
    )
    json.loads(policy)  # lève ValueError si le JSON est invalide
    assert "__" not in policy, "placeholder non substitué dans la policy"
    return policy


def hash8(*parts: str) -> str:
    """8 premiers caractères hex de SHA-256 — suffixe court et déterministe."""
    return hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()[:8]


def api_key_info(access_key: str, secret_key: str) -> dict:
    """Infos IAM de la clé d'API (project_id, user_id, application_id).

    L'API Scaleway exige le header `X-Auth-Token` (secret key) sur **chaque**
    requête, y compris ce GET — et les clés d'API sont soumises aux permissions
    IAM : une clé purement ObjectStorage (sans IAMReadOnly) recevra un 403 ici.
    """
    try:
        from urllib.parse import quote

        import requests

        reponse = requests.get(
            f"{IAM_API_KEYS}/{quote(access_key, safe='@')}",
            headers={"X-Auth-Token": secret_key},
            timeout=10,
        )
        if reponse.status_code == 200:
            return reponse.json()
        print(f"[debug] GET api-keys → HTTP {reponse.status_code} "
              "(403 = la clé n'a pas de droit de lecture IAM, c'est normal en least-privilege)",
              file=sys.stderr)
    except Exception as exc:
        print(f"[debug] GET api-keys a échoué : {exc}", file=sys.stderr)
    return {}


def principal_from_info(info: dict) -> str | None:
    """Principal IAM de la clé : « user_id:<id> » ou « application_id:<id> ».

    Indispensable dans la bucket policy : chez Scaleway, **dès qu'une bucket
    policy existe, chaque principal doit y être explicitement autorisé**
    (sinon AccessDenied même pour le propriétaire).
    """
    if info.get("user_id"):
        return f"user_id:{info['user_id']}"
    if info.get("application_id"):
        return f"application_id:{info['application_id']}"
    return None


def project_id_from_info(info: dict, access_key: str) -> str:
    """Projet Scaleway de la clé (nom de bucket déterministe). Repli : la clé elle-même."""
    return info.get("project_id") or access_key


def normalize_principal(value: str, secret_key: str) -> str | None:
    """Normalise --principal : « user_id:<id> » / « application_id:<id> ».

    Un UUID nu est accepté et résolu via l'API IAM (users vs applications).
    """
    v = value.strip()
    if v.startswith(("user_id:", "application_id:")):
        return v
    try:
        import requests

        for kind, prefix in (("users", "user_id"), ("applications", "application_id")):
            reponse = requests.get(
                f"{IAM_API}/{kind}/{v}", headers={"X-Auth-Token": secret_key}, timeout=10
            )
            if reponse.status_code == 200:
                return f"{prefix}:{v}"
    except Exception:
        pass
    return None


def derive_bucket_name(base: str, project_id: str, salt: str = "") -> str:
    """« <base>-<hash8> » : déterministe par projet, collision quasi impossible."""
    return f"{base}-{hash8('bucket', project_id, base, salt)}"


DEFAULT_ENV_FILE = Path.home() / ".config" / "photos-site.env"


def update_env_file(chemin: Path, bucket: str, site_base_url: str | None) -> bool:
    """Met à jour S3_BUCKET (et SITE_BASE_URL si fourni) dans le fichier env existant.

    Retourne True si le fichier a été modifié. Ne crée jamais le fichier.
    """
    if not chemin.is_file():
        return False
    original = chemin.read_text(encoding="utf-8")
    modifie = {"S3_BUCKET": f"S3_BUCKET={bucket}"}
    if site_base_url:
        modifie["SITE_BASE_URL"] = f"SITE_BASE_URL={site_base_url}"
    nouvelles = []
    for ligne in original.splitlines():
        cle = ligne.split("=", 1)[0].strip()
        if cle in modifie:
            nouvelles.append(modifie.pop(cle))
        else:
            nouvelles.append(ligne)
    nouvelles.extend(modifie.values())  # clés absentes : ajoutées en fin
    contenu = "\n".join(nouvelles) + "\n"
    if contenu == original:
        return False
    chemin.write_text(contenu, encoding="utf-8")
    try:
        chemin.chmod(0o600)
    except OSError:
        pass
    return True


def bucket_from_domain(domain: str) -> str:
    """Nom de bucket pour un domaine perso : le domaine lui-même.

    Méthode CNAME documentée par Scaleway : l'endpoint website route selon le
    header Host, donc le bucket doit s'appeler comme le domaine
    (ex. « photos.goossaertcosyn.fr »). Un site = un bucket = un domaine.
    """
    b = domain.strip().lower().rstrip(".")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", b) or "." not in b:
        raise ValueError(f"--domain invalide : {domain!r} (attendu ex. photos.example.fr)")
    return b


def is_permission_error(exc: ClientError) -> bool:
    """Vrai si l'erreur vient d'un manque de droits IAM (403 Forbidden/AccessDenied)."""
    code = exc.response.get("Error", {}).get("Code", "")
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status == 403 or code in ("Forbidden", "AccessDenied", "403")


PERMISSION_HINT = (
    "Erreur 403 Forbidden : la clé d'API n'a pas le droit de créer/configurer des buckets.\n"
    "Chez Scaleway IAM, les droits ne se mettent PAS sur la clé elle-même mais sur son\n"
    "propriétaire (l'application IAM à laquelle la clé est rattachée), via une policy :\n"
    "→ Console : IAM → API keys → ta clé (note l'application liée) → IAM → Applications →\n"
    "  cette application → onglet Policies → attacher une policy « ObjectStorageFullAccess »\n"
    "  scopée sur le projet (ou IAM → Policies → Create policy → principal = l'application,\n"
    "  règle : permission set ObjectStorageFullAccess, scope = le projet).\n"
    "  La propagation peut prendre ~1 minute.\n"
    "→ CLI :  scw iam api-key get \"$SCW_ACCESS_KEY\"   # application_id + project par défaut\n"
    "          scw iam policy create name=os-full application-id=<APP_ID> \\\n"
    "              rules.0.permission-set-names.0=ObjectStorageFullAccess \\\n"
    "              rules.0.project-ids.0=<PROJECT_ID>\n"
    "→ Alternative sans changer les droits : crée le bucket à la main dans la console "
    "(Object Storage), puis relance avec --bucket <nom-du-bucket>."
)


def bucket_state(client, bucket: str) -> str:
    """'owned' si HeadBucket réussit, sinon 'absent'.

    Un 403 signifie « pas à nous » OU « inexistant » (Scaleway ne distingue
    pas) : dans les deux cas on essaie CreateBucket, qui tranchera.
    """
    try:
        client.head_bucket(Bucket=bucket)
        return "owned"
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = exc.response.get("Error", {}).get("Code", "")
        if status in (403, 404) or code in ("NoSuchBucket", "404", "AccessDenied", "403"):
            return "absent"
        raise


def ensure_bucket(client, *, region: str, bucket_base: str, project_id: str,
                  explicit: str | None) -> str:
    """Crée le bucket si besoin et retourne son nom (idempotent).

    Lève ClientError si un nom explicite (--bucket) est pris par un autre
    compte ; avec un nom dérivé, ajoute un sel et réessaie (MAX_ATTEMPTS).
    """
    salt = 0
    bucket = explicit or derive_bucket_name(bucket_base, project_id)
    while True:
        if bucket_state(client, bucket) == "owned":
            return bucket
        try:
            client.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": region}
            )
            return bucket
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "BucketAlreadyOwnedByYou":
                return bucket
            if code == "BucketNameAlreadyExists" and not explicit:
                salt += 1
                if salt >= MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"Aucun nom dérivé disponible après {MAX_ATTEMPTS} essais."
                    ) from exc
                print(f"« {bucket} » est déjà pris par un autre compte, nouvel essai…")
                bucket = derive_bucket_name(bucket_base, project_id, salt=str(salt))
                continue
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", help="nom explicite (défaut: <base>-<hash8> dérivé)")
    parser.add_argument("--domain", help="domaine perso (ex. photos.example.fr) : le bucket "
                        "s'appelle comme le domaine et SITE_BASE_URL devient https://<domaine>")
    parser.add_argument("--bucket-base", default="photos-site", help="base du nom dérivé")
    parser.add_argument("--region", default="fr-par")
    parser.add_argument("--endpoint", default=None, help="défaut: https://s3.<region>.scw.cloud")
    parser.add_argument("--access-key", required=True)
    parser.add_argument("--secret-key", required=True)
    parser.add_argument("--principal", help="principal IAM dans la bucket policy : user_id:<ID>, "
                        "application_id:<ID> ou UUID nu (résolu via l'API IAM) ; défaut: détecté "
                        "depuis la clé d'API")
    parser.add_argument("--env-file", type=Path, default=None,
                        help=f"fichier env à mettre à jour avec S3_BUCKET/SITE_BASE_URL "
                        f"(défaut: {DEFAULT_ENV_FILE} si présent)")
    args = parser.parse_args()

    endpoint = args.endpoint or f"https://s3.{args.region}.scw.cloud"
    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=args.region,
        aws_access_key_id=args.access_key,
        aws_secret_access_key=args.secret_key,
    )

    info = api_key_info(args.access_key, args.secret_key)
    if args.bucket:
        bucket_explicite = args.bucket
    elif args.domain:
        bucket_explicite = bucket_from_domain(args.domain)
    else:
        bucket_explicite = None
    pid = project_id_from_info(info, args.access_key)
    principal = args.principal or principal_from_info(info)
    if principal and ":" not in principal:
        principal = normalize_principal(principal, args.secret_key)
    if not principal:
        print(
            "Impossible de détecter automatiquement le principal IAM de la clé.\n"
            "(La détection auto exige un droit IAMReadOnly sur la clé ; avec une clé\n"
            " purement ObjectStorage, c'est normal que ça échoue — passe --principal.)\n"
            "Pour trouver l'ID : scw iam api-key get \"$SCW_ACCESS_KEY\"  (user_id / app_id)\n"
            "ou console : IAM → API keys → ta clé → clique sur l'application/utilisateur lié\n"
            "(l'UUID est dans l'URL de sa page).\n"
            "Puis passe : --principal user_id:<UUID>  (ou application_id:<UUID>).",
            file=sys.stderr,
        )
        return 1
    try:
        bucket = ensure_bucket(
            s3,
            region=args.region,
            bucket_base=args.bucket_base,
            project_id=pid,
            explicit=bucket_explicite,
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "BucketNameAlreadyExists":
            print(
                f"Erreur : le bucket {args.bucket!r} est déjà pris par un autre compte. "
                "Choisis un autre nom avec --bucket.",
                file=sys.stderr,
            )
            return 1
        if is_permission_error(exc):
            print(PERMISSION_HINT, file=sys.stderr)
            return 1
        raise
    except RuntimeError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    print(f"Bucket prêt : {bucket} ({args.region})")

    # 1) D'ABORD la bucket policy : chez Scaleway, tant qu'une policy existe, tout
    # principal non listé dedans est refusé (même PutBucketWebsite). L'Owner de
    # l'organisation peut toujours modifier la policy, donc on la corrige d'abord.
    policy = render_policy(bucket, principal)
    try:
        s3.put_bucket_policy(Bucket=bucket, Policy=policy)
    except ClientError as exc:
        print(
            f"Erreur PutBucketPolicy : {exc}\nPolicy envoyée :\n{policy}\n"
            "Si tu n'es pas Owner de l'organisation, corrige la policy du bucket dans la "
            "console (ajoute le statement avec Principal SCW pour ton user/application).",
            file=sys.stderr,
        )
        return 1
    print(f"Bucket policy appliquée : GetObject public + accès complet pour {principal}")
    print("(Rappel Scaleway : avec une bucket policy, tout principal doit y être autorisé)")

    # 2) Ensuite le website (maintenant autorisé par la policy pour le principal).
    try:
        s3.put_bucket_website(
            Bucket=bucket,
            WebsiteConfiguration={
                "IndexDocument": {"Suffix": "index.html"},
                "ErrorDocument": {"Key": "index.html"},
            },
        )
        print("Hébergement de site statique activé (index.html)")
    except ClientError as exc:
        print(f"AVERTISSEMENT PutBucketWebsite : {exc} (active-le dans la console si besoin)",
              file=sys.stderr)

    if args.domain:
        print(f"\nURL du site (domaine perso) : https://{bucket}")
        print(f"→ CNAME chez Cloudflare : <sous-domaine> → {bucket} (proxied, SSL Full)")
    else:
        print(f"\nURL du site : https://{bucket}.s3-website.{args.region}.scw.cloud")
    print(f"→ Renseigne S3_BUCKET={bucket} dans les variables d'environnement de la fonction.")
    env_file = args.env_file or DEFAULT_ENV_FILE
    site_base = f"https://{bucket}" if args.domain else None
    if update_env_file(env_file, bucket, site_base):
        extra = f" + SITE_BASE_URL={site_base}" if site_base else ""
        print(f"→ Fichier env mis à jour : {env_file} (S3_BUCKET={bucket}{extra})")
    elif env_file.is_file():
        print(f"→ {env_file} déjà à jour (S3_BUCKET={bucket})")
    else:
        print(f"→ Crée {env_file} avec S3_BUCKET={bucket}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
