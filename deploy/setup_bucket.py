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
avec les autres comptes. Si le nom dérivé est malgré tout pris, un sel est
ajouté et on réessaie (jusqu'à 6 essais).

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
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

POLICY_FILE = Path(__file__).parent / "bucket-policy.json"
IAM_API_KEYS = "https://api.scaleway.com/iam/v1alpha1/api-keys"
MAX_ATTEMPTS = 6


def render_policy(bucket: str) -> str:
    """Substitue le nom du bucket dans bucket-policy.json et valide le JSON."""
    policy = POLICY_FILE.read_text(encoding="utf-8").replace("__BUCKET__", bucket)
    json.loads(policy)  # lève ValueError si le JSON est invalide
    return policy


def hash8(*parts: str) -> str:
    """8 premiers caractères hex de SHA-256 — suffixe court et déterministe."""
    return hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()[:8]


def project_id_from_access_key(access_key: str) -> str:
    """Projet Scaleway propriétaire de la clé d'API (pour un nom déterministe).

    Repli : la clé elle-même (elle n'est hachée que localement, et n'est de
    toute façon envoyée qu'à l'API Scaleway).
    """
    try:
        import requests

        reponse = requests.get(f"{IAM_API_KEYS}/{access_key}", timeout=10)
        if reponse.status_code == 200:
            pid = reponse.json().get("project_id")
            if pid:
                return pid
    except Exception:
        pass
    return access_key


def derive_bucket_name(base: str, project_id: str, salt: str = "") -> str:
    """« <base>-<hash8> » : déterministe par projet, collision quasi impossible."""
    return f"{base}-{hash8('bucket', project_id, base, salt)}"


def bucket_state(client, bucket: str) -> str:
    """'owned' (existe et nous appartient) | 'foreign' (autre compte) | 'absent'."""
    try:
        client.head_bucket(Bucket=bucket)
        return "owned"
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = exc.response.get("Error", {}).get("Code", "")
        if status == 404 or code in ("NoSuchBucket", "404"):
            return "absent"
        if status == 403 or code in ("403", "AccessDenied"):
            return "foreign"
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", help="nom explicite (défaut: <base>-<hash8> dérivé du projet)")
    parser.add_argument("--bucket-base", default="photos-site", help="base du nom dérivé")
    parser.add_argument("--region", default="fr-par")
    parser.add_argument("--endpoint", default=None, help="défaut: https://s3.<region>.scw.cloud")
    parser.add_argument("--access-key", required=True)
    parser.add_argument("--secret-key", required=True)
    args = parser.parse_args()

    endpoint = args.endpoint or f"https://s3.{args.region}.scw.cloud"
    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=args.region,
        aws_access_key_id=args.access_key,
        aws_secret_access_key=args.secret_key,
    )

    explicit = bool(args.bucket)
    pid = project_id_from_access_key(args.access_key)
    bucket = args.bucket or derive_bucket_name(args.bucket_base, pid)
    salt = 0
    while True:
        state = bucket_state(s3, bucket)
        if state == "owned":
            print(f"Bucket existant (à ce projet) : {bucket}")
            break
        if state == "foreign":
            if explicit:
                print(
                    f"Erreur : le bucket {bucket!r} existe déjà et n'appartient pas à ce projet. "
                    "Choisis un autre nom avec --bucket.",
                    file=sys.stderr,
                )
                return 1
            salt += 1
            if salt >= MAX_ATTEMPTS:
                print("Aucun nom de bucket disponible après plusieurs essais.", file=sys.stderr)
                return 1
            bucket = derive_bucket_name(args.bucket_base, pid, salt=str(salt))
            print(f"Nom dérivé déjà pris par un autre compte, nouvel essai : {bucket}")
            continue
        try:
            s3.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": args.region}
            )
            print(f"Bucket créé : {bucket} ({args.region})")
            break
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "BucketAlreadyOwnedByYou":
                print(f"Bucket existant (à ce projet) : {bucket}")
                break
            if code == "BucketNameAlreadyExists":
                if explicit:
                    print(
                        f"Erreur : le bucket {bucket!r} est déjà pris par un autre compte. "
                        "Choisis un autre nom avec --bucket.",
                        file=sys.stderr,
                    )
                    return 1
                salt += 1
                if salt >= MAX_ATTEMPTS:
                    print("Aucun nom de bucket disponible après plusieurs essais.", file=sys.stderr)
                    return 1
                bucket = derive_bucket_name(args.bucket_base, pid, salt=str(salt))
                print(f"Nom dérivé déjà pris par un autre compte, nouvel essai : {bucket}")
                continue
            raise

    s3.put_bucket_website(
        Bucket=bucket,
        WebsiteConfiguration={
            "IndexDocument": {"Suffix": "index.html"},
            "ErrorDocument": {"Key": "index.html"},
        },
    )
    print("Hébergement de site statique activé (index.html)")

    policy = render_policy(bucket)
    try:
        s3.put_bucket_policy(Bucket=bucket, Policy=policy)
    except ClientError as exc:
        print(f"Erreur PutBucketPolicy : {exc}\nPolicy envoyée :\n{policy}", file=sys.stderr)
        return 1
    print("Bucket policy appliquée : GetObject public, ListBucket non accordé au public")

    print(f"\nURL du site : https://{bucket}.s3-website.{args.region}.scw.cloud")
    print(f"→ Renseigne S3_BUCKET={bucket} dans les variables d'environnement de la fonction.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
