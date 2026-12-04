#!/usr/bin/env bash
# SSANTE INF - build the macOS desktop app (dmg + zip) and copy it to ~/Downloads.
#
#   ./build-desktop.sh
#   ./build-desktop.sh --skip-install
#   REPO=/path/to/ssante ./build-desktop.sh --skip-program
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="${REPO:-$ROOT}"
CHANNEL="${CHANNEL:-prod}"
PRODUCT_NAME="${PRODUCT_NAME:-SSANTE INF}"
DOWNLOADS="${DOWNLOADS:-$HOME/Downloads}"
SKIP_INSTALL=0
SKIP_PROGRAM=0
SKIP_CLI=0
SKIP_NETWORK=0

for arg in "$@"; do
  case "$arg" in
    --skip-install) SKIP_INSTALL=1 ;;
    --skip-program) SKIP_PROGRAM=1 ;;
    --skip-cli) SKIP_CLI=1 ;;
    --skip-network) SKIP_NETWORK=1 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n== %s\n' "$1"; }
fail() { echo "error: $1" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || fail "this script builds macOS artifacts on macOS"

case "$(uname -m)" in
  arm64) TARGET=darwin-arm64; EB_ARCH=arm64 ;;
  x86_64) TARGET=darwin-x64; EB_ARCH=x64 ;;
  *) fail "unsupported architecture: $(uname -m)" ;;
esac

command -v bun >/dev/null 2>&1 || fail "bun not found on PATH"
command -v python3 >/dev/null 2>&1 || fail "python3 not found on PATH"
[[ -d "$REPO/packages/desktop" ]] || fail "not a checkout: $REPO"

VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$REPO/packages/desktop/package.json")"
[[ -n "$VERSION" ]] || fail "could not read packages/desktop/package.json version"

export OPENCODE_CHANNEL="$CHANNEL"
export OPENCODE_TARGET="$TARGET"
export OPENCODE_VERSION="$VERSION"
export CSC_IDENTITY_AUTO_DISCOVERY=false
export OPENCODE_EGRESS_NO_AUTOCONNECT=1

step "ssanteinf"
if [[ "$SKIP_PROGRAM" == "1" ]]; then
  echo skipped
else
  (cd "$REPO/ssante-inf/program" && ./build.sh)
fi
PROGRAM="$REPO/ssante-inf/program/dist/ssanteinf"
[[ -x "$PROGRAM" ]] || fail "ssante-inf/program/dist/ssanteinf missing"
DEST="$REPO/packages/desktop/resources/network/ssanteinf"
mkdir -p "$DEST"
cp "$PROGRAM" "$DEST/ssanteinf"
chmod 755 "$DEST/ssanteinf"
echo "bundled $(stat -f%z "$DEST/ssanteinf") bytes"

if [[ "$SKIP_INSTALL" != "1" ]]; then
  step "bun install"
  (cd "$REPO" && bun install --no-progress)
fi

if [[ "$SKIP_NETWORK" != "1" ]]; then
  step "network resources (Tor + ssanteinf)"
  (cd "$REPO/packages/desktop" && bun run script/network-dependencies.ts)
fi

CLI_DIR="$REPO/packages/cli"
if [[ "$TARGET" == "darwin-x64" ]]; then
  CLI_BUILD="$CLI_DIR/dist/cli-darwin-x64-baseline"
  CLI_SOURCE="$CLI_DIR/dist/cli-darwin-x64"
else
  CLI_BUILD="$CLI_DIR/dist/cli-darwin-arm64"
  CLI_SOURCE="$CLI_BUILD"
fi

if [[ "$SKIP_CLI" == "1" ]]; then
  echo "CLI build skipped"
elif [[ -x "$CLI_BUILD/bin/opencode" ]]; then
  echo "CLI already built at $CLI_BUILD"
else
  step "CLI build ($TARGET)"
  (cd "$CLI_DIR" && bun run script/build.ts --single --skip-web-ui)
  if [[ "$CLI_BUILD" != "$CLI_SOURCE" && -x "$CLI_SOURCE/bin/opencode" ]]; then
    rm -rf "$CLI_BUILD"
    cp -R "$CLI_SOURCE" "$CLI_BUILD"
  fi
  [[ -x "$CLI_BUILD/bin/opencode" ]] || fail "CLI build missing at $CLI_BUILD"
fi

step "desktop build"
(cd "$REPO/packages/desktop" && bun run build)

step "electron-builder (mac $EB_ARCH)"
rm -rf "$REPO/packages/desktop/dist"
(cd "$REPO/packages/desktop" && \
  bun x electron-builder --mac "--$EB_ARCH" --publish never \
    --config electron-builder.config.ts \
    "-c.productName=$PRODUCT_NAME" \
    "-c.mac.identity=null")

step "collect"
mkdir -p "$DOWNLOADS"
shopt -s nullglob
found=0
for f in "$REPO/packages/desktop/dist"/*.dmg "$REPO/packages/desktop/dist"/*.zip; do
  [[ -f "$f" ]] || continue
  ext="${f##*.}"
  case "$ext" in
    dmg) out="$DOWNLOADS/SSANTE-INF-Setup-$VERSION-$EB_ARCH.dmg" ;;
    zip) out="$DOWNLOADS/SSANTE-INF-$VERSION-$EB_ARCH.zip" ;;
    *) continue ;;
  esac
  cp "$f" "$out"
  echo "artifact: $out"
  found=1
done
[[ "$found" == "1" ]] || fail "no dmg/zip in packages/desktop/dist"

echo
echo "Unsigned build. If macOS blocks it: xattr -cr \"/Applications/SSANTE INF.app\""
