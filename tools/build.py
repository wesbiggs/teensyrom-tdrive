#!/usr/bin/env python3
"""Overlay the TDrive KERNAL patch onto a user-supplied stock KERNAL.

usage: build.py STOCK.bin OUT.bin [-D NAME=VALUE ...] [--patches DIR]
       build.py --table OUT.h [-D NAME=VALUE ...]

The patch is the TeensyROM tree's Source/C64/TDriveKernal/tdkernal.asm (the fork's tdrive branch, tools/trtree.py), assembled with
ACME: each block labeled P_XXXX, up to its P_XXXX_end, lands at $XXXX. -D NAME=VALUE sets the source's options (MBX, WIN, MIO_ID,
TD_DMA_LOAD). Stock ROM bytes are never stored in this repo.

--patches DIR overlays ca65 sources from DIR instead (the bring-up image, bringup/banner.s): segments named P_XXXX, each linked at
$XXXX.

--table writes the runs as a C header instead (TD_KernalPatch[]: address hi, lo, length hi, lo, bytes; a zero length ends it), the
tree's td_kpatch.h with other options: tools/build_firmware.sh writes it with TD_DMA_LOAD=0 for the builds without the DMA LOAD.
No stock ROM is read: the runs are our bytes only.
"""
import pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "tools"))
args = sys.argv[1:]
table = None
if "--table" in args:
    i = args.index("--table"); table = pathlib.Path(args[i + 1]); del args[i:i + 2]
    stock = bytes(8192)
else:
    stock = pathlib.Path(args[0]).read_bytes(); out = pathlib.Path(args[1]); del args[:2]
    assert len(stock) == 8192, "stock KERNAL must be 8192 bytes"
patch_dir = None
if "--patches" in args:
    i = args.index("--patches"); patch_dir = pathlib.Path(args[i + 1]).resolve(); del args[i:i + 2]
defs = [a for a in args if a != "-D"]
img = bytearray(stock)


def acme_runs(t):
    """the tree's tdkernal.asm assembled with ACME: [(address, bytes)] from its P_XXXX / P_XXXX_end labels"""
    from trtree import tr
    src = tr() / "Source/C64/TDriveKernal/tdkernal.asm"
    binf, labels = t / "k.bin", t / "k.labels"
    subprocess.run(["acme", "-f", "plain", "-o", str(binf), "--vicelabels", str(labels), *["-D" + d for d in defs], src.name],
                   check=True, cwd=src.parent)
    sym = {m.group(2): int(m.group(1), 16) for m in re.finditer(r"al C:([0-9a-f]+) \.(\w+)", labels.read_text())}
    data = binf.read_bytes()
    starts = sorted((a, n) for n, a in sym.items() if re.fullmatch(r"P_[0-9A-F]{4}", n))
    lo = starts[0][0]
    runs = []
    for addr, name in starts:
        assert addr == int(name[2:], 16), f"{name} is at ${addr:04X}"
        end = sym[name + "_end"]
        runs.append((addr, data[addr - lo:end - lo]))
    return runs


def ca65_runs(t, srcs):
    segs = sorted({m for s in srcs for m in re.findall(r'\.segment\s+"P_([0-9A-Fa-f]{4})"', s.read_text())})
    objs = []
    for s in srcs:
        o = t / (s.stem + ".o")
        subprocess.run(["ca65", "-o", str(o), *[a for d in defs for a in ("-D", d)], str(s)], check=True)
        objs.append(str(o))
    cfg = t / "k.cfg"
    cfg.write_text("MEMORY {\n" + "\n".join(f'M{a}: start = ${a}, size = $0800, file = "{t}/{a}.bin";' for a in segs)
                   + "\n}\nSEGMENTS {\n" + "\n".join(f"P_{a}: load = M{a}, type = ro;" for a in segs) + "\n}\n")
    subprocess.run(["ld65", "-C", str(cfg), "-o", str(t / "x.bin"), *objs], check=True)
    return [(int(a, 16), (t / f"{a}.bin").read_bytes()) for a in segs]


with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    runs = ca65_runs(t, sorted(patch_dir.glob("*.s"))) if patch_dir else acme_runs(t)

at = {a for a, _ in runs}
if table is None and 0xE1DA in at:   # the default LOAD/SAVE device is the operand of `LDX #$01` at $E1D9
    assert stock[0xE1D9 - 0xE000:0xE1DB - 0xE000] == bytes([0xA2, 0x01]), "no LDX #$01 at $E1D9: not a 901227-03 KERNAL?"
if table is None and 0xE5EE in at:   # SHIFT+RUN: the editor's `LDX #n / SEI / STX $C6` that fills the keyboard buffer (n = 9; 15 on the SX-64)
    assert stock[0xE5EE - 0xE000] == 0xA2 and stock[0xE5F0 - 0xE000:0xE5F3 - 0xE000] == bytes([0x78, 0x86, 0xC6]), "no SHIFT+RUN buffer fill at $E5EE: not a 901227-03 KERNAL?"
if table is None and 0xE43D in at:   # the banner (tdbanner.asm) rewrites the strings INITMS prints and its closing `JMP $A644`
    assert stock[0xE429 - 0xE000:0xE447 - 0xE000] == bytes.fromhex("a973a0e4201eaba537 38e52baaa538e52c20cdbd a960a0e4201eab4c44a6".replace(" ", "")), \
        "INITMS at $E429 is not the 901227-03 one (strings at $E473 / $E460, JMP $A644)"
    assert stock[0xE49A - 0xE000:0xE4AC - 0xE000] == b" 64K RAM SYSTEM  \0", "no \" 64K RAM SYSTEM  \" at $E49A: the banner's stock line prints it from there"

for addr, data in runs:
    assert 0xE000 <= addr and addr + len(data) <= 0x10000, f"P_{addr:04X} out of range"
    img[addr - 0xE000:addr - 0xE000 + len(data)] = data
    if table is None: print(f"P_{addr:04X}: {len(data)} bytes")

if table is None:
    out.write_bytes(img)
else:
    body = bytearray()
    for addr, data in runs: body += bytes([addr >> 8, addr & 0xFF, len(data) >> 8, len(data) & 0xFF]) + data
    body += bytes(4)
    rows = ",\n".join("   " + ", ".join("0x%02x" % b for b in body[i:i + 16]) for i in range(0, len(body), 16))
    table.write_text("// The TDrive KERNAL patches (Source/C64/TDriveKernal/tdkernal.asm), generated by tools/build-tdrive-kernal.mjs: runs of address hi, lo,\n"
                     "// length hi, lo and the bytes, a zero length at the end. Our code only: the firmware lays it over the C64's own KERNAL.\n"
                     "#pragma once\n#define TD_KernalPatchBytes %d   // bytes laid over the KERNAL\n"
                     "static const uint8_t TD_KernalPatch[] PROGMEM = {\n%s\n};\n" % (sum(len(d) for _, d in runs), rows))
