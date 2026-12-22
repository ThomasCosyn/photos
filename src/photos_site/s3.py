"""Client S3 (compatible Scaleway Object Storage) : put / list / delete.

Endpoint Scaleway : https://s3.<region>.scw.cloud (ex. https://s3.fr-par.scw.cloud),
identifiants = clés d'API IAM Scaleway (SCW_ACCESS_KEY / SCW_SECRET_KEY).
"""

from __future__ import annotations

from botocore.exceptions import ClientError


class S3Store:
    """Petit wrapper boto3 autour du bucket du site."""

    def __init__(
        self,
        endpoint_url: str,
        region: str,
        bucket: str,
        access_key: str,
        secret_key: str,
    ) -> None:
        import boto3

        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )

    def put(
        self,
        key: str,
        data: bytes,
        content_type: str,
        cache_control: str,
        acl: str = "public-read",
    ) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl=cache_control,
            ACL=acl,
        )

    def get(self, key: str) -> bytes | None:
        """Lit un objet (None s'il n'existe pas)."""
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise

    def list_prefixes(self, prefix: str, delimiter: str = "/") -> list[str]:
        """Préfixes « dossiers » sous `prefix` (ex. p/20250115-xxxx/)."""
        prefixes: list[str] = []
        token: str | None = None
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": prefix, "Delimiter": delimiter}
            if token:
                kwargs["ContinuationToken"] = token
            reponse = self.client.list_objects_v2(**kwargs)
            prefixes.extend(p["Prefix"] for p in reponse.get("CommonPrefixes", []))
            if not reponse.get("IsTruncated"):
                break
            token = reponse.get("NextContinuationToken")
        return prefixes

    def list_keys(self, prefix: str) -> list[str]:
        """Toutes les clés sous `prefix`."""
        cles: list[str] = []
        token: str | None = None
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            reponse = self.client.list_objects_v2(**kwargs)
            cles.extend(o["Key"] for o in reponse.get("Contents", []))
            if not reponse.get("IsTruncated"):
                break
            token = reponse.get("NextContinuationToken")
        return cles

    def delete(self, keys: list[str]) -> None:
        """Suppression par lots de 1000 (limite de l'API DeleteObjects)."""
        for i in range(0, len(keys), 1000):
            lot = keys[i : i + 1000]
            self.client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": k} for k in lot], "Quiet": True},
            )
