#!/usr/bin/env python3
"""Host side of HELDTEST (tests/asm/heldtest.s): hold the C64 by DMA again and again with the TR+'s remote commands while
HELDTEST checks that no RAM outside the DMA changes (docs/DESIGN.md 69). No TDrive needed: stock TeensyROM+ firmware works.

Start HELDTEST on the C64 (build/testdisk/heldtest.prg, also on tdtest.d64), answer its questions, then:
    tools/heldtest.py -H 192.168.1.50 --op mix --seconds 120
Ops (each one round; --op mix cycles through them):
  write   WriteC64Mem of --len bytes at $1200 with a new pattern (the TR drives R/W low, then lets it go)
  verify  write, then ReadC64Mem the same bytes back and compare (counts DMA data errors here)
  read    ReadC64Mem of --len bytes (R/W never driven low by the TR)
  peek    --peeks one-byte reads (many short holds, as trmon's peeks)
  pause   pause the C64 for --hold ms and resume it (one long hold: thousands of held cycles)
Every --every seconds the script reads HELDTEST's status at $1100 (itself a DMA read) and prints the counts; a loop counter that
stops moving means the C64 crashed or hung (a lost stack push, or a hold never released: section 62's bug, which upstream's
remote pause still has under Kernal Replace with the screen blanked). A clean run: GUARD, CPU, REU and DATA all 0.
Needs trlib.py from teensyrom-rcp: $TRLIB_DIR, or ../teensyrom-rcp next to this repository. Use TCP: a USB reply from the TR
runs with interrupts off and makes late bus answers of its own (CLAUDE.md, remote commands)."""
import argparse
import itertools
import os
import sys
import time
from pathlib import Path

ST, TARGET, TARGET_END = 0x1100, 0x1200, 0x1800
OPS = ("write", "verify", "read", "peek", "pause")
KINDS = {1: "guard byte changed", 2: "own store lost", 3: "stack byte wrong", 4: "stack pointer moved", 5: "REU $FF00 trigger fired"}
F_B, F_REU, F_BLANK, F_HASREU = 1, 2, 4, 8


def pattern(i, seed):
    return (i * 0x4D + seed) & 0xFF


def trlib():
    here = Path(__file__).resolve().parent.parent
    d = os.environ.get("TRLIB_DIR") or str(here.parent / "teensyrom-rcp")
    sys.path.insert(0, d)
    try:
        import trlib as t
    except ImportError:
        sys.exit(f"heldtest: trlib.py not found in {d} (set TRLIB_DIR to your teensyrom-rcp checkout)")
    return t


class Status:
    """HELDTEST's status block (tests/asm/heldtest.s, S_*)"""
    SIZE = 0x80

    def __init__(self, b):
        w = lambda o: b[o] | b[o + 1] << 8  # noqa: E731
        self.magic = bytes(b[0:2])
        self.flags = b[2]
        self.loops = b[3] | b[4] << 8 | b[5] << 16
        self.sweeps, self.gerr, self.werr, self.reu = w(6), w(8), w(10), w(12)
        self.nlog, self.version = b[14], b[15]
        self.last = tuple(b[16:21])
        self.log = [tuple(b[0x20 + 5 * i:0x25 + 5 * i]) for i in range(min(self.nlog, 16))]

    def mode(self):
        f = self.flags
        return (("B (normal: IRQ, KERNAL)" if f & F_B else "A ($01 forced, IRQ off, no KERNAL)")
                + (", REU trigger armed" if f & F_REU else ", REU present" if f & F_HASREU else "")
                + (", screen blanked" if f & F_BLANK else ""))


def entry(e):
    lo, hi, got, exp, kind = e
    what = KINDS.get(kind, f"kind {kind}")
    if kind == 4:
        return f"{what}: SP ${got:02x}, expected ${exp:02x}"
    if kind == 5:
        return f"{what} (status ${got:02x})"
    return f"${hi << 8 | lo:04x}: {what}, got ${got:02x} expected ${exp:02x}"


def one_round(tr, a, op, seed):
    """one op; returns the DMA data errors seen (verify only)"""
    if op in ("write", "verify"):
        data = bytes(pattern(i, seed) for i in range(a.len))
        tr.write_mem(TARGET, data)
        if op == "verify":
            back = tr.read_mem(TARGET, a.len)
            bad = [i for i in range(a.len) if back[i] != data[i]]
            if bad:
                i = bad[0]
                print(f"  DATA: {len(bad)} wrong after the write, first ${TARGET + i:04x} read ${back[i]:02x} wrote ${data[i]:02x}")
            return len(bad)
    elif op == "read":
        tr.read_mem(TARGET, a.len)
    elif op == "peek":
        for i in range(a.peeks):
            tr.read_mem(TARGET + (i * 7) % (TARGET_END - TARGET), 1)
    else:
        tr.pause(True)
        time.sleep(a.hold / 1000)
        tr.pause(False)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-H", "--host", help="host[:port] or a serial device (else $TR_HOST)")
    ap.add_argument("--op", choices=OPS + ("mix",), default="mix")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--len", type=int, default=256, help="bytes per write/verify/read (1-%d, default 256)" % (TARGET_END - TARGET))
    ap.add_argument("--peeks", type=int, default=64, help="one-byte reads per peek round (default 64)")
    ap.add_argument("--hold", type=float, default=50.0, help="ms per pause round (default 50)")
    ap.add_argument("--pace", type=float, default=0.0, help="seconds between rounds (default 0)")
    ap.add_argument("--every", type=float, default=2.0, help="seconds between status reads (default 2)")
    ap.add_argument("--selftest", action="store_true", help="write one byte into a guard page ($1800) once: GUARD must count it")
    a = ap.parse_args()
    if not 1 <= a.len <= TARGET_END - TARGET:
        sys.exit(f"heldtest: --len must be 1-{TARGET_END - TARGET}")
    t = trlib()
    counts = dict.fromkeys(OPS, 0)
    data_err = 0
    with t.TR(*t.split_host(a.host)) as tr:
        s = Status(tr.read_mem(ST, Status.SIZE))
        if s.magic != b"HT":
            sys.exit(f"heldtest: no HELDTEST running (${ST:04x} reads {s.magic.hex()}, want 4854; start it and answer its questions first)")
        print(f"HELDTEST v{s.version}, mode {s.mode()}")
        start_loops = s.loops
        if a.selftest:
            tr.write_mem(0x1800, bytes([tr.read_mem(0x1800, 1)[0] ^ 0xFF]))
            print("selftest: flipped $1800")
        ops = itertools.cycle(OPS) if a.op == "mix" else itertools.repeat(a.op)
        t0 = last_st = time.monotonic()
        last_loops, stalled, seed, shown_log = s.loops, 0, 0, 0
        while time.monotonic() - t0 < a.seconds:
            op = next(ops)
            seed = (seed + 0x35) & 0xFF
            try:
                data_err += one_round(tr, a, op, seed)
            except t.TRError as e:
                print(f"TR error in {op}: {e} (a C64 held and never released fails every DMA)")
                break
            counts[op] += 1
            if a.pace:
                time.sleep(a.pace)
            now = time.monotonic()
            if now - last_st >= a.every:
                try:
                    s = Status(tr.read_mem(ST, Status.SIZE))
                except t.TRError as e:
                    print(f"TR error reading the status: {e} (a C64 held and never released fails every DMA)")
                    break
                rate = (s.loops - last_loops) % (1 << 24) / (now - last_st)
                last_st = now
                print(f"{now - t0:6.1f} s: loops {s.loops:8} ({rate:5.0f}/s) sweeps {s.sweeps:5}  GUARD {s.gerr}  CPU {s.werr}  REU {s.reu}  DATA {data_err}")
                for e in s.log[shown_log:]:
                    print("  " + entry(e))
                shown_log = len(s.log)
                if s.magic == b"QU":
                    print("HELDTEST quit (RUN/STOP)")
                    break
                stalled = stalled + 1 if s.loops == last_loops else 0
                last_loops = s.loops
                if stalled >= 2:
                    print("the C64's loop counter stopped: crashed, or held and never released (see the docstring)")
                    break
        try:
            s = Status(tr.read_mem(ST, Status.SIZE))
        except t.TRError as e:
            print(f"TR error reading the status: {e}; the counts below are from the last status read")
    print("\nrounds: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v))
    print(f"C64: loops {(s.loops - start_loops) % (1 << 24)}, sweeps {s.sweeps}, guard errors {s.gerr}, CPU errors {s.werr}, "
          f"REU fired {s.reu}; host: DMA data errors {data_err}")
    for e in s.log:
        print("  " + entry(e))
    if s.gerr + s.werr + s.reu + data_err == 0:
        print("clean")
    else:
        if s.nlog > len(s.log) or s.gerr + s.werr + s.reu > len(s.log):
            print(f"  (the log keeps the first 16; last: {entry(s.last)})")
        sys.exit(1)


if __name__ == "__main__":
    main()
