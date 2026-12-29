#!/usr/bin/env python3
"""Build build/util/tdcopy.prg and "build/util/TDrive Config.prg" from the TeensyROM tree's Source/C64/TDriveCopy/tdcopy.asm and
Source/C64/TDriveConfig/tdconfig.asm (ACME 0.97; the tree is tools/trtree.py's). Both all machine code, loading at $0801 with a
BASIC SYS stub; their tables are not in the PRG: from $2800 for TDCOPY, $2200 for TDrive Config.

usage: make_util.py [OUTDIR]       (needs acme)
build(outdir) returns the path of the TDCOPY PRG (also used by make_testdisk.py and tdrive_mock.py); build_config(outdir) the other one.
"""
import pathlib, subprocess, sys

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "tools"))
from trtree import tr

def label(out, name, sym):
    """the address of label sym in the last build of <name>.prg in out (from ACME's VICE label file)"""
    for line in (pathlib.Path(out) / (name + ".labels")).read_text().splitlines():
        f = line.split()
        if len(f) == 3 and f[2] == "." + sym: return int(f[1][2:], 16)
    raise KeyError(sym)

def build(out, mock=False):
    """mock: the device registers where the VICE mock's KERNAL keeps its mailbox (RAM at $C800, Makefile) instead of $DE16"""
    out = pathlib.Path(out).resolve(); out.mkdir(parents=True, exist_ok=True)
    src = tr() / "Source/C64/TDriveCopy/tdcopy.asm"
    prg = out / "tdcopy.prg"
    defs = ["-DDEV0REG=$C806", "-DMIODESC=$C838"] if mock else []
    subprocess.run(["acme", "-f", "cbm", *defs, "--vicelabels", str(out / "tdcopy.labels"), "-o", str(prg), src.name], check=True, cwd=src.parent)
    return prg

def build_config(out):
    out = pathlib.Path(out); out.mkdir(parents=True, exist_ok=True)
    prg = out / "TDrive Config.prg"
    subprocess.run(["acme", "-f", "cbm", "-o", str(prg), str(tr() / "Source/C64/TDriveConfig/tdconfig.asm")], check=True)
    return prg

if __name__ == "__main__":
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "build" / "util"
    prg = build(out)
    print("wrote", prg, "(%d bytes)" % prg.stat().st_size)
    cfg = build_config(out)
    print("wrote", cfg, "(%d bytes)" % cfg.stat().st_size)
