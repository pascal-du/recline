#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BUILD_PYTHON="${PYTHON:-.venv/bin/python}"
BUILD_DESTINATION="${RECLINE_DIST_DIR:-..}"
if ! "$BUILD_PYTHON" -c 'import PyInstaller' >/dev/null 2>&1; then
  echo "PyInstaller is missing from the selected Python environment ($BUILD_PYTHON)." >&2
  echo "Install the build dependencies, then rerun this script:" >&2
  printf '  "%s" -m pip install -r requirements-build.txt\n' "$BUILD_PYTHON" >&2
  exit 1
fi
BUILD_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/recline-build.XXXXXX")"
trap 'rm -rf "$BUILD_SCRATCH"' EXIT HUP INT TERM
export PYINSTALLER_CONFIG_DIR="$BUILD_SCRATCH/cache"
"$BUILD_PYTHON" -m PyInstaller --noconfirm --clean --distpath "$BUILD_DESTINATION" --workpath "$BUILD_SCRATCH/work" Recline.spec
echo "Built $BUILD_DESTINATION/Recline.app"
