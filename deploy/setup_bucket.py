#!/usr/bin/env python3
"""Crée et configure le bucket Scaleway Object Storage pour le site statique.

Usage (avec des clés d'API IAM ayant les droits Object Storage en lecture/écriture) :

    python deploy/setup_bucket.py --bucket photos-site --region fr-par \
        --access-key "$SCW_ACCESS_KEY" --secret-key "$SCW_SECRET_KEY"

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

Nécessite : pip install boto3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

POLICY_FILE = Path(__file__).parent / "bucket-policy.json"


def render_policy(bucket: str) -> str:
    """Substitue le nom du bucket dans bucket-policy.json et valide le JSON."""
    policy = POLICY_FILE.read_text(encoding="utf-8").replace("__BUCKET__", bucket)
    json.loads(policy)  # lève ValueError si le JSON est invalide
    return policy


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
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

    try:
        s3.head_bucket(Bucket=args.bucket)
        print(f"Bucket existant : {args.bucket}")
    except ClientError:
        s3.create_bucket(
            Bucket=args.bucket,
            CreateBucketConfiguration={"LocationConstraint": args.region},
        )
        print(f"Bucket créé : {args.bucket} ({args.region})")

    s3.put_bucket_website(
        Bucket=args.bucket,
        WebsiteConfiguration={
            "IndexDocument": {"Suffix": "index.html"},
            "ErrorDocument": {"Key": "index.html"},
        },
    )
    print("Hébergement de site statique activé (index.html)")

    policy = render_policy(args.bucket)
    try:
        s3.put_bucket_policy(Bucket=args.bucket, Policy=policy)
    except ClientError as exc:
        print(f"Erreur PutBucketPolicy : {exc}\nPolicy envoyée :\n{policy}", file=sys.stderr)
        return 1
    print("Bucket policy appliquée : GetObject public, ListBucket non accordé au public")

    print(f"\nURL du site : https://{args.bucket}.s3-website.{args.region}.scw.cloud")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
