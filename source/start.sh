#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PYTHON="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
    "$PYTHON" -m venv .venv
fi
# Install only on first use or after requirements change. Subsequent starts work offline.
if ! cmp -s requirements.txt .venv/.installed-requirements; then
    .venv/bin/python -m pip install -r requirements.txt
    cp requirements.txt .venv/.installed-requirements
fi
exec .venv/bin/python server.py "$@"
