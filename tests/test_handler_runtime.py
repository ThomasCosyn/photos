"""Régression : le runtime Scaleway charge handler.py par son chemin, HORS du
package (module standalone, sans parent). Les imports relatifs y échouent
avec « attempted relative import with no known parent package » (HTTP 500).

On reproduit ce chargement standalone ici : exec_module ne doit pas lever
d'ImportError et le handler doit rester appelable.
"""

import importlib.util
from pathlib import Path


def test_handler_chargeable_hors_package_comme_le_runtime_scaleway():
    chemin = Path(__file__).resolve().parents[1] / "src" / "photos_site" / "handler.py"
    spec = importlib.util.spec_from_file_location("handler_standalone", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # lève ImportError si imports relatifs
    assert callable(module.handler)
