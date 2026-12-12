#!/bin/sh
# Build a release firmware hex: the TeensyROM commit named in firmware/UPSTREAM, firmware/teensyrom-tdrive.patch applied,
# built with TeensyROM's own npm run build:tr / build:tr-plus and its special-build tag, --tag tdrive-<firmware/REV>: TRVersion stays
# upstream's, and the version reads <ver>-tdrive-<REV> on the C64 banner and in the hex name (docs/DESIGN.md 69).
# usage: tools/build_firmware.sh tr|tr-plus|tr-plus-dma [outdir] [--install-toolchain]
#   tr, tr-plus: without DMA LOAD, as the TD_DMA_LOAD=0 patch (docs/DESIGN.md 49): Fab04_TDriveDMALoad taken out again and the KERNAL table
#     (td_kpatch.h) rebuilt with tools/build.py -D TD_DMA_LOAD=0 (needs ca65/ld65). TeensyROM+_<ver>-tdrive-<REV>_full.hex,
#     TeensyROM_<ver>-tdrive-<REV>_full.hex.
#   tr-plus-dma: the committed patch as it is (DMA LOAD on), tag tdrive-<REV>-DMA (TeensyROM+_<ver>-tdrive-<REV>-DMA_full.hex).
#   outdir defaults to build/firmware; the TeensyROM tree goes to build/teensyrom-<target> (fresh every run).
#   --install-toolchain: arduino-cli (TeensyROM's installer), teensy:avr@1.61.0 and CRC32@2.0.1 (CI; skip it on a machine already set up).
# Needs git, node >= 24 (the TeensyROM build scripts) and, without --install-toolchain, arduino-cli with that core and library.
set -e
TARGET="$1"; OUT="${2:-build/firmware}"
case "$TARGET" in tr|tr-plus|tr-plus-dma) ;; *) echo "usage: $0 tr|tr-plus|tr-plus-dma [outdir] [--install-toolchain]"; exit 1 ;; esac
BOARD="${TARGET%-dma}"
case "$OUT" in --*) OUT=build/firmware ;; esac
INSTALL=0; for a in "$@"; do [ "$a" = --install-toolchain ] && INSTALL=1; done
HERE="$(cd "$(dirname "$0")/.." && pwd)"
# firmware/UPSTREAM: the commit, then the repository that has it (default: SensoriumEmbedded's; TDrive builds on the fork's
# tdrive-base branch: upstream main plus the shared disk image engine, Source/Teensy/DiskImage, which upstream does not have yet)
read -r SHA REPO < "$HERE/firmware/UPSTREAM"
REPO="${REPO:-https://github.com/SensoriumEmbedded/TeensyROM.git}"
TR="$HERE/build/teensyrom-$TARGET"
# upstream's --tag: letters, digits, '.' and '-' (tools/lib/build-tag.mjs), on the 40-column banner after "TeensyROM+ v<ver>-"
TAG="tdrive-$(tr -d '[:space:]' < "$HERE/firmware/REV")"
[ "$TARGET" = tr-plus-dma ] && TAG="$TAG-DMA"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"

rm -rf "$TR"; mkdir -p "$TR"; cd "$TR"
git init -q
git fetch -q --depth 1 "$REPO" "$SHA"
git -c advice.detachedHead=false checkout -q FETCH_HEAD
git apply "$HERE/firmware/teensyrom-tdrive.patch"
C=Source/Teensy/MinimalBoot/Common
if [ "$TARGET" = tr-plus-dma ]; then
  grep -Eq '^[[:space:]]*#define[[:space:]]+Fab04_TDriveDMALoad([[:space:]]|$)' "$C/Common_Defs.h" || { echo "Fab04_TDriveDMALoad not found in the patched $C/Common_Defs.h"; exit 1; }
else
  # what TD_DMA_LOAD=0 tools/make_tr_patch.sh writes: no Fab04_TDriveDMALoad, the KERNAL table without the DMA request
  python3 -I - "$C/Common_Defs.h" <<'PY'
import re, sys
p = sys.argv[1]; s = open(p).read()
s, n = re.subn(r'^[ \t]*#define Fab04_TDriveDMALoad\b.*\n', '', s, flags=re.M)
assert n == 1, "Fab04_TDriveDMALoad define not found"
open(p, "w").write(s)
PY
  python3 -I "$HERE/tools/build.py" --table "$C/tdrive/td_kpatch.h" -D TD_DMA_LOAD=0
fi
# Committed so the tree is clean: the build date comes from the commit, and upstream's build marks a dirty tree's version ('*', -dirty).
git add -A
git -c user.name=teensyrom-tdrive -c user.email=noreply@invalid commit -qm "teensyrom-tdrive $(cat "$HERE/firmware/REV")"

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
