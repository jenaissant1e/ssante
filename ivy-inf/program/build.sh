#!/usr/bin/env bash
# Build the IVY INF gateway for the host platform.
#   ./build.sh              install PyInstaller, then build
#   ./build.sh --no-install skip the pip install
set -euo pipefail

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

if [[ "${1:-}" != "--no-install" ]]; then
  "$PYTHON" -m pip install --quiet --upgrade pyinstaller
fi

"$PYTHON" -m PyInstaller --clean --noconfirm ivyinf.spec

BIN="dist/ivyinf"
if [[ ! -x "$BIN" ]]; then
  echo "missing executable: $BIN" >&2
  exit 1
fi

echo "built $BIN"
