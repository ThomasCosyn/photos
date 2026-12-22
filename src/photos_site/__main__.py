"""Permet `python -m photos_site` (équivalent de la commande photos-site-build)."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
