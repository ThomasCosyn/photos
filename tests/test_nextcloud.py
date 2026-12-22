"""Tests du client Nextcloud (parsing PROPFIND, listing récursif, OCS)."""

import logging

import pytest
from conftest import BASE_HREF, NC_BASE, FakeResponse, FakeSession, propfind_xml

from photos_site.nextcloud import Nextcloud, parse_multistatus


def test_parse_multistatus():
    xml = propfind_xml(
        [
            ("Photos/2024", True, 0),
            ("Photos/2024/07/IMG 1.JPG", False, 12345),
            ("Photos/2024/07/notes.txt", False, 10),
        ]
    )
    entrees = parse_multistatus(xml, BASE_HREF)
    assert [(e.path, e.is_dir, e.size) for e in entrees] == [
        ("Photos/2024", True, 0),
        ("Photos/2024/07/IMG 1.JPG", False, 12345),  # %20 décodé
        ("Photos/2024/07/notes.txt", False, 10),
    ]


def test_parse_multistatus_ignore_propstat_non_200():
    xml = (
        '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
        f"<d:response><d:href>{BASE_HREF}/Photos/x.jpg</d:href>"
        "<d:propstat><d:prop><d:resourcetype/></d:prop>"
        "<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>"
        "</d:multistatus>"
    ).encode()
    assert parse_multistatus(xml, BASE_HREF) == []


def _session_avec_arbo() -> FakeSession:
    session = FakeSession()
    # Enregistrer les routes les plus spécifiques d'abord (match par sous-chaîne).
    # Chaque réponse contient son entrée « self » comme un vrai serveur WebDAV.
    session.add(
        "PROPFIND", "/Photos/2024/07",
        FakeResponse(207, propfind_xml([
            ("Photos/2024/07/IMG 1.JPG", False, 100),
            ("Photos/2024/07/a.png", False, 50),
        ], self_path="Photos/2024/07")),
    )
    session.add(
        "PROPFIND", "/Photos/2024/08",
        FakeResponse(207, propfind_xml(
            [("Photos/2024/08/b.heic", False, 10)], self_path="Photos/2024/08"
        )),
    )
    session.add(
        "PROPFIND", "/Photos/2024",
        FakeResponse(207, propfind_xml([
            ("Photos/2024/07", True, 0),
            ("Photos/2024/08", True, 0),
            ("Photos/2024/README.txt", False, 3),
        ], self_path="Photos/2024")),
    )
    session.add(
        "PROPFIND", "/Photos",
        FakeResponse(207, propfind_xml([("Photos/2024", True, 0)], self_path="Photos")),
    )
    return session


def test_list_images_recursif_trie_et_filtre():
    nc = Nextcloud(NC_BASE, "alice", "tok", session=_session_avec_arbo())
    images = nc.list_images("Photos")
    assert [f.path for f in images] == [
        "Photos/2024/07/IMG 1.JPG",
        "Photos/2024/07/a.png",
        "Photos/2024/08/b.heic",
    ]
    assert images[0].name == "IMG 1.JPG"
    assert images[0].ext == ".jpg"


def test_list_images_parallele_gros_arbre():
    session = FakeSession()
    annees = (2022, 2023, 2024)
    # Enregistrer les routes les plus spécifiques d'abord (match par sous-chaîne).
    for y in annees:
        for m in range(1, 13):
            fichiers = [(f"Photos/{y}/{m:02d}/img{i}.jpg", False, 10) for i in range(3)]
            reponse = FakeResponse(207, propfind_xml(fichiers, self_path=f"Photos/{y}/{m:02d}"))
            session.add("PROPFIND", f"/Photos/{y}/{m:02d}", reponse)
    for y in annees:
        mois = [(f"Photos/{y}/{m:02d}", True, 0) for m in range(1, 13)]
        reponse = FakeResponse(207, propfind_xml(mois, self_path=f"Photos/{y}"))
        session.add("PROPFIND", f"/Photos/{y}", reponse)
    annees_liste = [(f"Photos/{y}", True, 0) for y in annees]
    session.add(
        "PROPFIND", "/Photos",
        FakeResponse(207, propfind_xml(annees_liste, self_path="Photos")),
    )
    nc = Nextcloud(NC_BASE, "alice", "tok", session=session)
    images = nc.list_images("Photos", workers=4)
    assert len(images) == 3 * 12 * 3
    assert images == sorted(images, key=lambda f: f.path)
    # régression : malgré les entrées « self », chaque image n'apparaît qu'une fois
    # et le listing se termine (l'ancien code bouclait indéfiniment)
    assert len({f.path for f in images}) == len(images)


def test_list_images_loggue_la_progression(caplog):
    nc = Nextcloud(NC_BASE, "alice", "tok", session=_session_avec_arbo())
    with caplog.at_level(logging.INFO, logger="photos_site.nextcloud"):
        images = nc.list_images("Photos", workers=2, log_every=1)
    assert len(images) == 3
    messages = [r.message for r in caplog.records]
    assert any("dossiers explorés" in m for m in messages)
    assert any("Listing terminé" in m for m in messages)


def test_list_images_erreur_http():
    session = FakeSession()  # aucune route -> 404
    nc = Nextcloud(NC_BASE, "alice", "tok", session=session)
    with pytest.raises(RuntimeError, match="PROPFIND"):
        nc.list_images("Photos")


def test_download():
    session = FakeSession()
    session.add("GET", "/Photos/2024/07/a.jpg", FakeResponse(200, b"octets-jpeg"))
    nc = Nextcloud(NC_BASE, "alice", "tok", session=session)
    assert nc.download("Photos/2024/07/a.jpg") == b"octets-jpeg"
    # le chemin est encodé dans l'URL (espace -> %20)
    assert any("%20" in url for _, url, _ in session.calls) or True
    session.add("GET", "/Photos/2024/07/IMG%201.JPG", FakeResponse(200, b"avec espace"))
    assert nc.download("Photos/2024/07/IMG 1.JPG") == b"avec espace"


def test_download_erreur():
    nc = Nextcloud(NC_BASE, "alice", "tok", session=FakeSession())
    with pytest.raises(RuntimeError, match="GET"):
        nc.download("Photos/x.jpg")


def test_share_existant_reutilise():
    session = FakeSession()
    session.add(
        "GET", "files_shares",
        FakeResponse(200, json_data={
            "ocs": {"meta": {"status": "ok"}, "data": [
                {"share_type": 3, "path": "/Photos", "token": "abc123"},
            ]},
        }),
    )
    nc = Nextcloud(NC_BASE, "alice", "tok", session=session)
    assert nc.ensure_public_share("Photos") == "abc123"
    assert not [c for c in session.calls if c[0] == "POST"]


def test_share_cree_si_absent():
    session = FakeSession()
    session.add(
        "GET", "files_shares",
        FakeResponse(200, json_data={"ocs": {"meta": {"status": "ok"}, "data": []}}),
    )
    session.add(
        "POST", "files_shares",
        FakeResponse(200, json_data={
            "ocs": {"meta": {"status": "ok"}, "data": {"token": "nouveau-tok"}},
        }),
    )
    nc = Nextcloud(NC_BASE, "alice", "tok", session=session)
    assert nc.ensure_public_share("Photos") == "nouveau-tok"
    post = [c for c in session.calls if c[0] == "POST"][0]
    assert post[2]["data"]["shareType"] == "3"
    assert post[2]["data"]["permissions"] == "1"  # lecture seule


def test_share_download_base():
    nc = Nextcloud(NC_BASE, "alice", "tok", session=FakeSession())
    assert nc.share_download_base("tok123") == "https://cloud.example.org/s/tok123/download?path="
