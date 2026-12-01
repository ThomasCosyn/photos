#!/usr/bin/env python3
"""Crée et configure le bucket Scaleway Object Storage pour le site statique.

Usage (avec des clés d'API IAM ayant les droits Object Storage en lecture/écriture) :

    python deploy/setup_bucket.py --bucket photos-site --region fr-par \
        --access-key "$SCW_ACCESS_KEY" --secret-key "$SCW_SECRET_KEY"

Le script : crée le bucket s'il n'existe pas, active l'hébergement de site
statique (index.html), et applique la bucket policy qui n'autorise que
`s3:GetObject` au public — le listing du bucket reste interdit aux anonymes,
ce qui rend les clés d'images (UUID aléatoires) introuvables sans le manifeste.

Côté console Scaleway : désactiver « Block Public Access » sur le bucket pour
que les objets puissent être `public-read` (les uploads du builder posent
déjà l'ACL public-read objet par objet).

Nécessite : pip install boto3
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

POLICY_FILE = Path(__file__).parent / "bucket-policy.json"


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

    policy = POLICY_FILE.read_text(encoding="utf-8").replace("__BUCKET__", args.bucket)
    s3.put_bucket_policy(Bucket=args.bucket, Policy=policy)
    print("Bucket policy appliquée : GetObject public, ListBucket non accordé au public")

    json.dumps(policy)  # sanity check
    print(f"\nURL du site : https://{args.bucket}.s3-website.{args.region}.scw.cloud")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
