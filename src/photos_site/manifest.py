"""Manifeste du site + chiffrement AES-256-GCM (compatible WebCrypto côté page).

Le builder chiffre le manifeste avec une clé dérivée du mot de passe du site
(PBKDF2-SHA256, 210 000 itérations, sel aléatoire). La page statique (app.js)
dérive la même clé avec WebCrypto et déchiffre le manifeste après saisie du mot
de passe : sans le mot de passe, `manifest.json` est illisible et les URLs des
images (clés aléatoires dans le bucket, listing interdit) restent introuvables.

Enveloppe JSON :
    {"v":1, "alg":"AES-256-GCM", "kdf":"PBKDF2-SHA256", "iter":N,
     "salt":b64, "iv":b64, "data":b64(chiffré+tag)}
"""

from __future__ import annotations

import base64
import json
import os
import random
from datetime import date

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .nextcloud import RemoteFile

PBKDF2_ITERATIONS = 210_000
ENVELOPE_VERSION = 1


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(data: str) -> bytes:
    return base64.b64decode(data.encode("ascii"))


def derive_key(password: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    """Clé AES-256 dérivée du mot de passe — identique au PBKDF2 du navigateur."""
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def encrypt_manifest(manifest: dict, password: str, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    """Chiffre le manifeste et retourne l'enveloppe JSON (bytes UTF-8)."""
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = derive_key(password, salt, iterations)
    clair = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    chiffre = AESGCM(key).encrypt(iv, clair, None)
    enveloppe = {
        "v": ENVELOPE_VERSION,
        "alg": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iter": iterations,
        "salt": _b64(salt),
        "iv": _b64(iv),
        "data": _b64(chiffre),
    }
    return json.dumps(enveloppe, separators=(",", ":")).encode("utf-8")


def decrypt_manifest(enveloppe: bytes | str | dict, password: str) -> dict:
    """Déchiffre une enveloppe (utile pour les tests et le debug local)."""
    if isinstance(enveloppe, (bytes, str)):
        enveloppe = json.loads(enveloppe)
    if enveloppe.get("v") != ENVELOPE_VERSION or enveloppe.get("alg") != "AES-256-GCM":
        raise ValueError("Enveloppe non supportée")
    key = derive_key(password, _unb64(enveloppe["salt"]), int(enveloppe["iter"]))
    clair = AESGCM(key).decrypt(_unb64(enveloppe["iv"]), _unb64(enveloppe["data"]), None)
    return json.loads(clair.decode("utf-8"))


def pick_daily(files: list[RemoteFile], count: int, day: date) -> list[RemoteFile]:
    """Tirage des photos du jour : seed = date (Europe/Paris), donc les mêmes
    `count` photos toute la journée, et un nouveau tirage le lendemain.

    `files` doit être triée par chemin (c'est le cas de Nextcloud.list_images)
    pour que le tirage soit reproductible d'un build à l'autre.
    """
    if not files:
        return []
    rng = random.Random(day.isoformat())
    return rng.sample(files, min(count, len(files)))


def build_manifest(
    *,
    mode: str,
    title: str,
    intro: str,
    generated_at: str,
    photos: list[dict],
    day: str | None = None,
) -> dict:
    """Manifeste en clair (sera chiffré avant upload)."""
    manifest = {
        "v": 1,
        "mode": mode,
        "title": title,
        "intro": intro,
        "generated_at": generated_at,
        "photos": photos,
    }
    if day is not None:
        manifest["day"] = day
    return manifest
