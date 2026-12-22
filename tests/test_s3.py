"""Tests du wrapper S3 (dont le message d'erreur AccessDenied)."""

import pytest
from botocore.exceptions import ClientError

from photos_site.s3 import S3Store


def _access_denied(operation: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "denied"},
         "ResponseMetadata": {"HTTPStatusCode": 403}},
        operation,
    )


def _store_avec_client(client) -> S3Store:
    store = S3Store.__new__(S3Store)  # sans passer par boto3
    store.bucket = "mon-bucket"
    store.client = client
    return store


def test_put_access_denied_hint_bucket_policy():
    class C:
        def put_object(self, **kwargs):
            raise _access_denied("PutObject")

    store = _store_avec_client(C())
    with pytest.raises(RuntimeError, match="bucket policy"):
        store.put("k", b"x", "application/json", "no-cache")


def test_get_access_denied_hint():
    class C:
        def get_object(self, **kwargs):
            raise _access_denied("GetObject")

    store = _store_avec_client(C())
    with pytest.raises(RuntimeError, match="explicitement autoris"):
        store.get("k")


def test_get_absent_renvoie_none():
    class C:
        def get_object(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": ""},
                 "ResponseMetadata": {"HTTPStatusCode": 404}},
                "GetObject",
            )

    assert _store_avec_client(C()).get("k") is None
