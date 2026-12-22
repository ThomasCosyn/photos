"""Client Nextcloud : listing WebDAV récursif, téléchargement, lien public (OCS).

Même convention que triphotos : authentification par **mot de passe
d'application** (Réglages -> Sécurité -> Nom de l'appareil), jamais par le mot
de passe principal. Arborescence des photos : `Photos/YYYY/MM`.
"""

from __future__ import annotations

import logging
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import requests

log = logging.getLogger("photos_site.nextcloud")

PROPFIND_TIMEOUT = (10, 180)  # (connexion, lecture) en secondes
DOWNLOAD_TIMEOUT = (10, 600)

DAV = "{DAV:}"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff"}

PROPFIND_BODY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<d:propfind xmlns:d="DAV:">'
    "<d:prop>"
    "<d:getcontentlength/><d:getcontenttype/><d:getlastmodified/><d:resourcetype/>"
    "</d:prop>"
    "</d:propfind>"
)


@dataclass
class DavEntry:
    """Une entrée PROPFIND, chemin relatif à la racine « files » de l'utilisateur."""

    path: str  # ex. "Photos/2024/07/IMG_0042.JPG" (sans slash final)
    is_dir: bool
    size: int


@dataclass
class RemoteFile:
    """Une image distante."""

    path: str  # ex. "Photos/2024/07/IMG_0042.JPG"
    size: int

    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def ext(self) -> str:
        return Path(self.path).suffix.lower()


def parse_multistatus(xml_bytes: bytes, base_href: str) -> list[DavEntry]:
    """Parse une réponse 207 Multi-Status.

    `base_href` est le chemin de la racine WebDAV (ex. `/remote.php/dav/files/user`)
    : il est retiré des href pour ne garder que le chemin relatif.
    """
    root = ET.fromstring(xml_bytes)
    base = base_href.rstrip("/")
    entrees: list[DavEntry] = []
    for resp in root.findall(f"{DAV}response"):
        href = unquote(resp.findtext(f"{DAV}href") or "")
        if base and href.startswith(base):
            href = href[len(base):]
        href = href.strip("/")
        if not href:
            continue
        prop = None
        for propstat in resp.findall(f"{DAV}propstat"):
            status = propstat.findtext(f"{DAV}status") or ""
            if " 200 " in f" {status} ":  # « HTTP/1.1 200 OK »
                prop = propstat.find(f"{DAV}prop")
                break
        if prop is None:
            continue
        is_dir = prop.find(f"{DAV}resourcetype/{DAV}collection") is not None
        try:
            size = int(prop.findtext(f"{DAV}getcontentlength") or "0")
        except ValueError:
            size = 0
        entrees.append(DavEntry(path=href, is_dir=is_dir, size=size))
    return entrees


class Nextcloud:
    """Client minimal : PROPFIND récursif, GET, et partage public OCS."""

    def __init__(
        self,
        base_url: str,
        user: str,
        token: str,
        public_url: str | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.public = (public_url or f"{urlsplit(self.base).scheme}://{urlsplit(self.base).netloc}").rstrip("/")
        self.base_href = "/" + urlsplit(self.base).path.strip("/")
        self.user = user
        self.token = token
        self._injected = session
        self._local = threading.local()
        if session is not None:
            session.auth = (user, token)

    def _session(self) -> requests.Session:
        """Session par thread (le listing parallèle partage les connexions HTTP)."""
        if self._injected is not None:
            return self._injected
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.auth = (self.user, self.token)
            self._local.session = session
        return session

    def _url(self, rel_path: str) -> str:
        return f"{self.base}/{quote(rel_path, safe='/')}"

    def _propfind(self, rel_path: str) -> list[DavEntry]:
        debut = time.monotonic()
        reponse = self._session().request(
            "PROPFIND",
            self._url(rel_path),
            data=PROPFIND_BODY,
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
            timeout=PROPFIND_TIMEOUT,
        )
        if reponse.status_code != 207:
            raise RuntimeError(
                f"PROPFIND {rel_path} : HTTP {reponse.status_code} — {reponse.text[:200]}"
            )
        entrees = parse_multistatus(reponse.content, self.base_href)
        # Un PROPFIND renvoie le dossier lui-même : on l'exclut pour ne pas le re-visiter.
        cible = rel_path.strip("/")
        entrees = [e for e in entrees if e.path != cible]
        log.debug(
            "PROPFIND %s → %d entrées en %.2f s", rel_path, len(entrees), time.monotonic() - debut
        )
        return entrees

    def list_images(
        self, root: str = "Photos", workers: int = 8, log_every: int = 25
    ) -> list[RemoteFile]:
        """Liste récursive des images sous `root` (PROPFIND Depth: 1 par dossier,
        `workers` dossiers en parallèle), triées par chemin.

        Le tri garantit que le tirage aléatoire du jour (seed = date) est identique
        d'un build à l'autre, quel que soit l'ordre renvoyé par le serveur.
        Loggue la progression tous les `log_every` dossiers.
        """
        from concurrent.futures import ThreadPoolExecutor

        images: list[RemoteFile] = []
        dossiers = [root.strip("/")]
        visites = set(dossiers)
        fait = 0
        debut = time.monotonic()
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            while dossiers:
                suivants: list[str] = []
                for entrees in pool.map(self._propfind, dossiers):
                    fait += 1
                    for entree in entrees:
                        if entree.is_dir:
                            if entree.path not in visites:  # jamais deux fois le même dossier
                                visites.add(entree.path)
                                suivants.append(entree.path)
                        elif Path(entree.path).suffix.lower() in IMAGE_EXTS:
                            images.append(RemoteFile(path=entree.path, size=entree.size))
                    if fait % log_every == 0:
                        log.info(
                            "Listing WebDAV : %d dossiers explorés, %d images trouvées…",
                            fait, len(images),
                        )
                dossiers = suivants
        log.info(
            "Listing terminé : %d dossiers, %d images en %.1f s",
            fait, len(images), time.monotonic() - debut,
        )
        return sorted(images, key=lambda f: f.path)

    def download(self, rel_path: str) -> bytes:
        """Télécharge un fichier (GET streamé, jamais de grosse allocation intermédiaire)."""
        session = self._session()
        with session.get(self._url(rel_path), stream=True, timeout=DOWNLOAD_TIMEOUT) as reponse:
            if reponse.status_code != 200:
                raise RuntimeError(
                    f"GET {rel_path} : HTTP {reponse.status_code} — {reponse.text[:200]}"
                )
            return reponse.content

    def _ocs_shares_url(self) -> str:
        return f"{self.public}/ocs/v2.php/apps/files_shares/api/v1/shares"

    def ensure_public_share(self, rel_path: str) -> str:
        """Retourne le token du lien public (lecture seule) sur `rel_path`, le crée sinon.

        shareType 3 = lien public, permissions 1 = lecture seule.
        """
        chemin = "/" + rel_path.strip("/")
        headers = {"OCS-APIRequest": "true"}
        reponse = self._session().get(
            self._ocs_shares_url(), params={"path": chemin, "format": "json"}, headers=headers
        )
        reponse.raise_for_status()
        data = (reponse.json().get("ocs") or {}).get("data") or []
        for share in data:
            if (
                str(share.get("share_type")) == "3"
                and (share.get("path") or "").strip("/") == rel_path.strip("/")
            ):
                return str(share["token"])
        reponse = self._session().post(
            self._ocs_shares_url(),
            params={"format": "json"},
            data={"path": chemin, "shareType": "3", "permissions": "1"},
            headers=headers,
        )
        reponse.raise_for_status()
        ocs = reponse.json().get("ocs") or {}
        if (ocs.get("meta") or {}).get("status") != "ok":
            raise RuntimeError(f"Création du partage {rel_path} : {ocs}")
        return str(ocs["data"]["token"])

    def share_download_base(self, token: str) -> str:
        """Base des URLs de téléchargement du lien public : …/s/<token>/download?path=."""
        return f"{self.public}/s/{token}/download?path="
