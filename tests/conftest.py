"""Fakes et utilitaires partagés par les tests (aucun serveur requis)."""

from __future__ import annotations

import io
from pathlib import Path
from urllib.parse import quote

import pytest
from PIL import Image

SITE_DIR = Path(__file__).resolve().parents[1] / "site"
BASE_HREF = "/remote.php/dav/files/alice"
NC_BASE = "https://cloud.example.org/remote.php/dav/files/alice"


def make_jpeg(width: int = 1200, height: int = 800, seed: str = "x") -> bytes:
    """Génère un vrai JPEG en mémoire."""
    couleur = int.from_bytes(seed.encode("utf-8"), "little") % 255
    im = Image.new("RGB", (width, height), (couleur, 120, 60))
    tampon = io.BytesIO()
    im.save(tampon, format="JPEG", quality=90)
    return tampon.getvalue()


def make_env(**overrides: str) -> dict[str, str]:
    """Environnement minimal valide pour load_config (SITE_DIR = vrai dossier site/)."""
    env = {
        "NC_URL": NC_BASE,
        "NC_USER": "alice",
        "NC_TOKEN": "tok",
        "SITE_PASSWORD": "test-pw",
        "S3_BUCKET": "photos-site",
        "S3_REGION": "fr-par",
        "SCW_ACCESS_KEY": "ak",
        "SCW_SECRET_KEY": "sk",
        "SITE_DIR": str(SITE_DIR),
        "TZ": "Europe/Paris",
    }
    env.update(overrides)
    return env


class FakeResponse:
    def __init__(self, status_code: int = 200, content: bytes = b"", json_data=None,
                 text: str = ""):
        self.status_code = status_code
        self.content = content
        self._json = json_data
        self.text = text or content.decode("utf-8", "replace")

    def json(self):
        if self._json is None:
            raise ValueError("pas de JSON")
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeSession:
    """Session requests factice : routes (méthode, sous-chaîne d'URL) -> FakeResponse."""

    def __init__(self):
        self.auth = None
        self.routes: list[tuple[str, str, FakeResponse]] = []
        self.calls: list[tuple[str, str, dict]] = []

    def add(self, method: str, substring: str, response: FakeResponse) -> FakeSession:
        self.routes.append((method, substring, response))
        return self

    def _find(self, method: str, url: str) -> FakeResponse:
        for m, sub, reponse in self.routes:
            if m == method and sub in url:
                return reponse
        return FakeResponse(404, text=f"pas de route pour {method} {url}")

    def request(self, method: str, url: str, **kwargs) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        return self._find(method, url)

    def get(self, url: str, **kwargs) -> FakeResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> FakeResponse:
        return self.request("POST", url, **kwargs)


def propfind_xml(entries: list[tuple[str, bool, int]], self_path: str | None = None) -> bytes:
    """Construit un Multi-Status factice. Entrées : (chemin relatif, est_dossier, taille).

    `self_path` : comme un vrai serveur WebDAV, le dossier lui-même est renvoyé
    dans sa propre réponse PROPFIND (entrée collection) — indispensable pour
    reproduire fidèlement le comportement réel.
    """
    parties = ['<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">']
    toutes = ([(self_path, True, 0)] if self_path else []) + list(entries)
    for rel, is_dir, taille in toutes:
        href = f"{BASE_HREF}/{quote(rel, safe='/')}"
        res = "<d:collection/>" if is_dir else ""
        parties.append(
            f"<d:response><d:href>{href}</d:href>"
            f"<d:propstat><d:prop><d:resourcetype>{res}</d:resourcetype>"
            f"<d:getcontentlength>{taille}</d:getcontentlength></d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
        )
    parties.append("</d:multistatus>")
    return "".join(parties).encode("utf-8")


class FakeNC:
    """Imite l'interface de Nextcloud utilisée par build.run_build."""

    def __init__(self, files, public: str = "https://cloud.example.org"):
        self.files = files
        self.public = public
        self._cache: dict[str, bytes] = {}
        self.share_calls: list[str] = []
        self.list_calls = 0

    def list_images(self, root: str = "Photos", workers: int = 8):
        self.list_calls += 1
        return sorted(self.files, key=lambda f: f.path)

    def download(self, path: str) -> bytes:
        if path not in self._cache:
            self._cache[path] = make_jpeg(seed=path)
        return self._cache[path]

    def ensure_public_share(self, rel_path: str) -> str:
        self.share_calls.append(rel_path)
        return "tok123"

    def share_download_base(self, token: str) -> str:
        return f"{self.public}/s/{token}/download?path="


class FakeS3:
    """Imite l'interface de S3Store : objets en mémoire."""

    def __init__(self):
        self.objets: dict[str, dict] = {}

    def put(self, key, data, content_type, cache_control, acl="public-read"):
        self.objets[key] = {
            "data": data,
            "content_type": content_type,
            "cache_control": cache_control,
            "acl": acl,
        }

    def get(self, key):
        obj = self.objets.get(key)
        return None if obj is None else obj["data"]

    def list_prefixes(self, prefix, delimiter="/"):
        prefixes = set()
        for key in self.objets:
            if key.startswith(prefix):
                reste = key[len(prefix):]
                if delimiter in reste:
                    prefixes.add(prefix + reste.split(delimiter)[0] + delimiter)
        return sorted(prefixes)

    def list_keys(self, prefix):
        return sorted(k for k in self.objets if k.startswith(prefix))

    def delete(self, keys):
        for k in keys:
            self.objets.pop(k, None)


@pytest.fixture
def fichiers() -> list:
    from photos_site.nextcloud import RemoteFile

    return [
        RemoteFile(f"Photos/2024/{mois:02d}/img{i:03d}.jpg", 1000)
        for mois in range(1, 13)
        for i in range(5)
    ]
