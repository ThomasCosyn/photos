#!/usr/bin/env bash
# Construit deploy/photos-site-function.zip : le code déployable sur une
# Scaleway Serverless Function (runtime Python). Handler attendu :
#   photos_site/handler.handler
# (format Scaleway Python : chemin du fichier .py avec des /, sans extension,
#  puis "." puis le nom de la fonction — le zip contient photos_site/handler.py
#  avec def handler(...)).
#
# ⚠️ Le runtime Functions tourne sur Alpine (musl) : les roues binaires
# Pillow/cryptography compilées sur Ubuntu (glibc, manylinux) ne s'y chargent
# PAS → « cannot import name '_imaging' from 'PIL' » → HTTP 500.
# Quand Docker est disponible, on construit DONC les dépendances DANS l'image
# officielle du runtime (Alpine, musl) : roues musllinux garanties compatibles.
# Sans Docker : build local avec avertissement (relance forcée : --local).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ZIP_DIR="$ROOT/deploy/zip"
VENV="$ROOT/deploy/.venv-zip"
OUT="$ROOT/deploy/photos-site-function.zip"
PY_VERSION="${PY_VERSION:-3.12}"   # doit correspondre à runtime=python312
RUNTIME_IMAGE="rg.fr-par.scw.cloud/scwfunctionsruntimes-public/python-dep:${PY_VERSION}"

rm -rf "$ZIP_DIR" "$VENV" "$OUT"
mkdir -p "$ZIP_DIR"

if command -v docker >/dev/null 2>&1; then
    echo "Build des dépendances dans l'image runtime Alpine : $RUNTIME_IMAGE"
    docker run --rm --platform linux/amd64 \
        -v "$ROOT":/src -w /src "$RUNTIME_IMAGE" \
        sh -c "pip install --quiet --target /src/deploy/zip -r /src/requirements.txt \
               && pip install --quiet --no-deps --target /src/deploy/zip /src"
else
    if [ "${1:-}" != "--local" ]; then
        echo "⚠️  Docker introuvable : build local (glibc). Les roues natives" >&2
        echo "    (Pillow, cryptography) risquent de ne PAS fonctionner sur le" >&2
        echo "    runtime Alpine (musl) → 500 à l'exécution. Installe Docker pour" >&2
        echo "    un build fiable, ou relance avec --local pour forcer le build local." >&2
        exit 1
    fi
    echo "⚠️  Build local (glibc) forcé par --local — risque de 500 sur le runtime Alpine" >&2
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --quiet --target "$ZIP_DIR" "$ROOT"
fi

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
