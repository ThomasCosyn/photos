#!/usr/bin/env bash
# Construit deploy/photos-site-function.zip : le code déployable sur une
# Scaleway Serverless Function (runtime Python, handler photos_site.handler.handler
# — format module.fonction avec un point ; le zip contient photos_site/handler.py).
#
# Le zip contient le package photos_site + ses dépendances + le dossier site/.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ZIP_DIR="$ROOT/deploy/zip"
VENV="$ROOT/deploy/.venv-zip"
OUT="$ROOT/deploy/photos-site-function.zip"

rm -rf "$ZIP_DIR" "$VENV" "$OUT"
mkdir -p "$ZIP_DIR"

python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet --target "$ZIP_DIR" "$ROOT"
rm -rf "$ZIP_DIR"/*.dist-info "$ZIP_DIR"/*.egg-info 2>/dev/null || true
cp -r "$ROOT/site" "$ZIP_DIR/site"

cd "$ZIP_DIR"
python3 - "$OUT" <<'PY'
import sys, zipfile, os
out = sys.argv[1]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for base, _, fichiers in os.walk("."):
        for f in fichiers:
            p = os.path.join(base, f)
            z.write(p, os.path.relpath(p, "."))
print(f"Zip créé : {out} ({os.path.getsize(out) // 1024} ko)")
PY
