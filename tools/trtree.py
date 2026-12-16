"""Where the TeensyROM tree with TDrive's firmware sources is (the fork's tdrive branch): $TR, as the Makefile exports it,
else build/teensyrom, which `make tr-tree` (or tools/tr_tree.sh) fetches at the commit in firmware/UPSTREAM."""
import os, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMMON = "Source/Teensy/MinimalBoot/Common"


def tr():
    p = pathlib.Path(os.environ.get("TR") or ROOT / "build/teensyrom")
    if not p.is_absolute():
        p = ROOT / p
    if not (p / COMMON / "IO_Handlers/IOH_TDrive.c").exists():
        sys.exit(f"{p}: no TeensyROM tree with TDrive; run `make tr-tree` or set TR to a checkout of the tdrive branch")
    return p
