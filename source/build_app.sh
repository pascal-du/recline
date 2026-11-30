#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BUILD_PYTHON="${PYTHON:-.venv/bin/python}"
BUILD_DESTINATION="${RECLINE_DIST_DIR:-..}"
BUILD_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/recline-build.XXXXXX")"
trap 'rm -rf "$BUILD_SCRATCH"' EXIT HUP INT TERM
export PYINSTALLER_CONFIG_DIR="$BUILD_SCRATCH/cache"
"$BUILD_PYTHON" -m PyInstaller --noconfirm --clean --distpath "$BUILD_DESTINATION" --workpath "$BUILD_SCRATCH/work" Recline.spec
echo "Built $BUILD_DESTINATION/Recline.app"
