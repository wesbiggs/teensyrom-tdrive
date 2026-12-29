#!/bin/sh
# Build a release firmware hex: the TeensyROM commit named in firmware/UPSTREAM (the fork's tdrive branch, where TDrive's firmware
# sources live), built with TeensyROM's own npm run build:tr / build:tr-plus and its special-build tag, --tag tdrive-<firmware/REV>: TRVersion stays
# upstream's, and the version reads <ver>-tdrive-<REV> on the C64 banner and in the hex name (docs/DESIGN.md 69).
# usage: tools/build_firmware.sh tr|tr-plus [outdir] [--install-toolchain]
#   The tree as it is: TeensyROM+_<ver>-tdrive-<REV>_full.hex, TeensyROM_<ver>-tdrive-<REV>_full.hex. On a TR+, TDrive's DMA (its KERNAL's
#     and the agent's) is Multi IO's setting t, Off until turned on; the plain TR has none (docs/DESIGN.md 77).
#   outdir defaults to build/firmware; the TeensyROM tree goes to build/teensyrom-<target> (fresh every run).
#   --install-toolchain: arduino-cli (TeensyROM's installer), teensy:avr@1.61.0 and CRC32@2.0.1 (CI; skip it on a machine already set up).
# Needs git, node >= 24 (the TeensyROM build scripts) and, without --install-toolchain, arduino-cli with that core and library.
set -e
TARGET="$1"; OUT="${2:-build/firmware}"
case "$TARGET" in tr|tr-plus) ;; *) echo "usage: $0 tr|tr-plus [outdir] [--install-toolchain]"; exit 1 ;; esac
BOARD="$TARGET"
case "$OUT" in --*) OUT=build/firmware ;; esac
INSTALL=0; for a in "$@"; do [ "$a" = --install-toolchain ] && INSTALL=1; done
HERE="$(cd "$(dirname "$0")/.." && pwd)"
# firmware/UPSTREAM: the commit on the fork's tdrive branch, then the repository that has it
read -r SHA REPO < "$HERE/firmware/UPSTREAM"
REPO="${REPO:-https://github.com/wesbiggs/TeensyROM.git}"
TR="$HERE/build/teensyrom-$TARGET"
# upstream's --tag: letters, digits, '.' and '-' (tools/lib/build-tag.mjs), on the 40-column banner after "TeensyROM+ v<ver>-"
TAG="tdrive-$(tr -d '[:space:]' < "$HERE/firmware/REV")"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"

rm -rf "$TR"; mkdir -p "$TR"; cd "$TR"
git init -q
git fetch -q --depth 1 "$REPO" "$SHA"
git -c advice.detachedHead=false checkout -q FETCH_HEAD
# Committed so the tree is clean: the build date comes from the commit, and upstream's build marks a dirty tree's version ('*', -dirty).
git add -A
git diff --cached --quiet || git -c user.name=teensyrom-tdrive -c user.email=noreply@invalid commit -qm "teensyrom-tdrive $(cat "$HERE/firmware/REV")"

if [ $INSTALL = 1 ]; then
  CLI="$(node tools/install-arduino-cli.mjs)"
  [ "$CLI" = arduino-cli ] || PATH="$(dirname "$CLI"):$PATH"
  URL=https://www.pjrc.com/teensy/package_teensy_index.json
  arduino-cli core update-index --additional-urls "$URL"
  arduino-cli core install teensy:avr@1.61.0 --additional-urls "$URL"
  arduino-cli lib install CRC32@2.0.1
fi

# build:tr builds without Fab04_Features (Fab04FeatureCtl.h leaves it commented out upstream).
npm run "build:$BOARD" -- --tag "$TAG" --force
set -- build/firmware/*.hex
[ $# = 1 ] && [ -f "$1" ] || { echo "expected one hex in $TR/build/firmware, found: $*"; exit 1; }
case "$(basename "$1")" in
  *"-${TAG}_full.hex") ;;
  *) echo "expected a hex named <board>_<ver>-${TAG}_full.hex (a dirty tree would add -dirty), got $(basename "$1")"; exit 1 ;;
esac
cp "$1" "$OUT/"
echo "$OUT/$(basename "$1")"
