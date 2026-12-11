#!/usr/bin/env python3
"""Build build/testdisk/tdtest.d64: TDSUITE (tests/basic/tdsuite.bas with the machine-code checks of tests/asm/suite.s), DMATEST,
LOADTEST's data files, HELLO + BIG (for TDSUITE's checks by hand), TDCOPY and TDrive Config; and TDSUITE's card files.

usage: make_testdisk.py [OUTDIR]     (needs petcat and c1541 from VICE)
Copy the resulting tdtest.d64, tdbad.d64 and tdplain.prg to the root of the SD card (or USB stick) and mount tdtest.d64 with CD:TDTEST.D64.
"""
import pathlib, random, subprocess, sys

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "tools"))
import suite_files
out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "build" / "testdisk"
out.mkdir(parents=True, exist_ok=True)

rnd = random.Random(2026)
big = bytes(rnd.randrange(256) for _ in range(6000))
(out / "big.prg").write_bytes(b"\x00\x20" + big)                      # loads at $2000

hello_line = bytes([0x99, 0x22]) + b"HELLO FROM D64" + bytes([0x22, 0x00])
(out / "hello.prg").write_bytes(bytes([0x01, 0x08]) + (0x0801 + 4 + len(hello_line)).to_bytes(2, "little")
                                + (10).to_bytes(2, "little") + hello_line + bytes([0, 0]))

def pat(a, k): return ((a & 0xFF) ^ (a >> 8) ^ k) & 0xFF              # LOADTEST's pattern (tests/asm/loadtest.s)
(out / "lda000.prg").write_bytes(b"\x00\xa0" + bytes(pat(a, 0x3C) for a in range(0xA000, 0xBFF0)))   # under BASIC, 4 DMA parts
vic = bytearray(64)                                                    # what LDD000 writes to $D000-$D3FF (16 times): harmless,
vic[0x11], vic[0x16], vic[0x18], vic[0x20], vic[0x21] = 0x1B, 0xC8, 0x15, 0x0E, 0x06   # no VIC IRQ enabled ($D01A = 0),
vic[0x2F], vic[0x30] = 0xFF, 0xFC                                     # C128: no extra keyboard lines driven, 1 MHz
def d_byte(a):
    if a < 0xD000: return pat(a, 0xC3)                                 # RAM: a 2 KB DMA part to $CFF0, then 16 bytes to $D000
    if a < 0xD400: return vic[a & 0x3F]
    if a < 0xD800: return 0                                            # SID silent
    return pat(a, 0xC3) & 0x0F                                         # colour RAM; stops before the CIAs at $DC00
(out / "ldd000.prg").write_bytes(b"\xf0\xc7" + bytes(d_byte(a) for a in range(0xC7F0, 0xDC00)))

bad = suite_files.bad_image(out / "tdbad.d64")                    # TDSUITE's card files (tdbad.d64, tdplain.prg)
(out / "tdplain.prg").write_bytes(suite_files.plain_prg())

img = out / "tdtest.d64"
if img.exists(): img.unlink()
def c1541(*a): subprocess.run(["c1541", *a], check=True, capture_output=True)
c1541("-format", "tdtest,01", "d64", str(img))
c1541("-attach", str(img), "-write", str(out / "hello.prg"), "hello")
c1541("-attach", str(img), "-write", str(out / "big.prg"), "big")
c1541("-attach", str(img), "-write", str(out / "lda000.prg"), "lda000")   # LOADTEST's data files
c1541("-attach", str(img), "-write", str(out / "ldd000.prg"), "ldd000")
c1541("-attach", str(img), "-write", str(suite_files.build_tdsuite(out, bad)), "tdsuite")
from make_util import build as build_util, build_config
c1541("-attach", str(img), "-write", str(build_util(out / "util")), "tdcopy")
c1541("-attach", str(img), "-write", str(build_config(out / "util")), "tdconfig")
# the stand-alone machine-code tests, PRGs with a BASIC SYS stub at $0801 (DMATEST writes $2000-$3FFF, where TDSUITE's BASIC is;
# HELDTEST needs no TDrive and must end below its buffers at $1000; the other tests in tests/asm are TDSUITE's machine code, tests/asm/suite.s).
# heldtest.prg also stays next to the image, for a card with stock firmware.
for src, size in [(root / "tests" / "asm" / "dmatest.s", 0x3000), (root / "tests" / "asm" / "heldtest.s", 0x07FF)]:
    obj, prg, cfg = out / (src.stem + ".o"), out / (src.stem + ".prg"), out / "asm.cfg"
    cfg.write_text(f"MEMORY {{ LA: start=$07FF, size=2; M: start=$0801, size=${size:04X}, file=%O; }}\n"
                   "SEGMENTS { LOADADDR: load=LA, type=ro; CODE: load=M, type=ro; RODATA: load=M, type=ro; }\n")
    subprocess.run(["ca65", "-o", str(obj), str(src)], check=True)
    subprocess.run(["ld65", "-C", str(cfg), "-o", str(prg), str(obj)], check=True)
    c1541("-attach", str(img), "-write", str(prg), src.stem)
print(subprocess.run(["c1541", "-attach", str(img), "-list"], capture_output=True, text=True, encoding="latin1").stdout.split("\n", 2)[2].rsplit("Unit", 1)[0])
print(f"wrote {img}; for TDSUITE also copy {out / 'tdbad.d64'} and {out / 'tdplain.prg'} to the card root")
