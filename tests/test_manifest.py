"""Tests du manifeste : chiffrement AES-GCM (compatible WebCrypto) et tirage du jour."""

import json
from datetime import date

import pytest
from cryptography.exceptions import InvalidTag

from photos_site.manifest import build_manifest, decrypt_manifest, encrypt_manifest, pick_daily
from photos_site.nextcloud import RemoteFile

ITER_TEST = 1000  # itérations réduites pour la vitesse des tests


def test_chiffrement_aller_retour():
    manifest = {
        "mode": "daily",
        "title": "Mémoire vive",
        "photos": [{"src": "x", "label": "Juillet 2024"}],
    }
    enveloppe = encrypt_manifest(manifest, "mot-de-passe-é", iterations=ITER_TEST)
    assert decrypt_manifest(enveloppe, "mot-de-passe-é") == manifest


def test_enveloppe_complete():
    enveloppe = json.loads(encrypt_manifest({"a": 1}, "pw", iterations=ITER_TEST))
    assert enveloppe["v"] == 1
    assert enveloppe["alg"] == "AES-256-GCM"
    assert enveloppe["kdf"] == "PBKDF2-SHA256"
    assert enveloppe["iter"] == ITER_TEST
    for champ in ("salt", "iv", "data"):
        assert enveloppe[champ]


def test_mauvais_mot_de_passe():
    enveloppe = encrypt_manifest({"a": 1}, "bon", iterations=ITER_TEST)
    with pytest.raises(InvalidTag):
        decrypt_manifest(enveloppe, "mauvais")


def test_enveloppe_alteree():
    enveloppe = json.loads(encrypt_manifest({"a": 1}, "pw", iterations=ITER_TEST))
    data = enveloppe["data"]
    enveloppe["data"] = ("A" if data[0] != "A" else "B") + data[1:]
    with pytest.raises(InvalidTag):
        decrypt_manifest(enveloppe, "pw")


def test_sels_aleatoires():
    e1 = json.loads(encrypt_manifest({"a": 1}, "pw", iterations=ITER_TEST))
    e2 = json.loads(encrypt_manifest({"a": 1}, "pw", iterations=ITER_TEST))
    assert e1["salt"] != e2["salt"] and e1["iv"] != e2["iv"]


def _fichiers(n: int) -> list[RemoteFile]:
    return sorted(
        (RemoteFile(f"Photos/2024/07/img{i:04d}.jpg", 100) for i in range(n)),
        key=lambda f: f.path,
    )


def test_pick_daily_deterministe():
    fichiers = _fichiers(100)
    jour = date(2025, 1, 15)
    tirage1 = [f.path for f in pick_daily(fichiers, 12, jour)]
    tirage2 = [f.path for f in pick_daily(fichiers, 12, jour)]
    assert tirage1 == tirage2
    assert len(tirage1) == 12
    assert len(set(tirage1)) == 12  # pas de doublons


def test_pick_daily_change_avec_la_date():
    fichiers = _fichiers(100)
    a = {f.path for f in pick_daily(fichiers, 12, date(2025, 1, 15))}
    b = {f.path for f in pick_daily(fichiers, 12, date(2025, 1, 16))}
    assert a != b


def test_pick_daily_plafond_et_vide():
    fichiers = _fichiers(5)
    assert len(pick_daily(fichiers, 12, date(2025, 1, 15))) == 5
    assert pick_daily([], 12, date(2025, 1, 15)) == []


def test_build_manifest():
    m = build_manifest(mode="daily", title="T", intro="I", generated_at="2025-01-15T06:00:00+00:00",
                       day="2025-01-15", photos=[{"src": "s"}])
    assert m["mode"] == "daily" and m["day"] == "2025-01-15" and m["photos"] == [{"src": "s"}]
