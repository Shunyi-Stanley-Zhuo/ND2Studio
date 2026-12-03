#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-1.0.0}"
ARCH="$(uname -m)"

cd "$ROOT_DIR"
rm -rf build dist
pyinstaller --clean --noconfirm packaging/nd2studio.spec

DMG_NAME="ND2Studio-${VERSION}-macOS-${ARCH}.dmg"
STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGE_DIR"' EXIT

cp -R "dist/ND2Studio.app" "$STAGE_DIR/"
ln -s /Applications "$STAGE_DIR/Applications"

hdiutil create \
  -volname "ND2Studio" \
  -srcfolder "$STAGE_DIR" \
  -ov \
  -format UDZO \
  "dist/${DMG_NAME}"

echo "Built dist/${DMG_NAME}"
