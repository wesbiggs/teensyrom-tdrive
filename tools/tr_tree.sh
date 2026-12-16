#!/bin/sh
# The TeensyROM tree TDrive builds and tests from: the fork's tdrive branch, where its firmware sources live.
# usage: tools/tr_tree.sh [TR] [STAMP]
#   TR: a TeensyROM checkout to use as it is (your own tdrive branch, edits and all), or build/teensyrom (the default), which
#       this script fills with the commit in firmware/UPSTREAM and refetches when that line changes.
#   STAMP: rewritten only when the tree it names changes, so make rebuilds what reads the tree only then.
set -e
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TR="${1:-$HERE/build/teensyrom}"; STAMP="$2"
read -r SHA REPO < "$HERE/firmware/UPSTREAM"
REPO="${REPO:-https://github.com/wesbiggs/TeensyROM.git}"
case "$TR" in /*) ;; *) TR="$HERE/$TR" ;; esac
if [ "$TR" = "$HERE/build/teensyrom" ]; then
  if [ "$(cat "$TR/.git/tr-upstream" 2>/dev/null)" != "$SHA $REPO" ]; then
    echo "fetching TeensyROM $SHA into build/teensyrom" >&2
    rm -rf "$TR"; mkdir -p "$TR"
    (cd "$TR" && git init -q && git fetch -q --depth 1 "$REPO" "$SHA" && git -c advice.detachedHead=false checkout -q FETCH_HEAD)
    echo "$SHA $REPO" > "$TR/.git/tr-upstream"
  fi
  ID="$SHA"
else
  ID="$TR $(git -C "$TR" rev-parse HEAD 2>/dev/null || echo no-git)"
fi
[ -f "$TR/Source/Teensy/MinimalBoot/Common/IO_Handlers/IOH_TDrive.c" ] || { echo "$TR: no TDrive here (want the tdrive branch)" >&2; exit 1; }
if [ -n "$STAMP" ] && [ "$(cat "$STAMP" 2>/dev/null)" != "$ID" ]; then mkdir -p "$(dirname "$STAMP")"; echo "$ID" > "$STAMP"; fi
