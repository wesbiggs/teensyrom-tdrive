#!/usr/bin/env python3
"""Host side of HELDTEST (tests/asm/heldtest.s): hold the C64 by DMA again and again with the TR+'s remote commands while
HELDTEST checks that no RAM outside the DMA changes (docs/DESIGN.md 69). No TDrive needed: stock TeensyROM+ firmware works.

Start HELDTEST on the C64 (build/testdisk/heldtest.prg, also on tdtest.d64), answer its questions, then:
    tools/heldtest.py -H 192.168.1.50 --op mix --seconds 120
    tools/heldtest.py -H 192.168.1.50 --phases all --seconds 10       # each op on its own, counted apart
Ops (each one round; --op mix cycles through them):
  write   WriteC64Mem of --len bytes at $1200 with a new pattern (the TR drives R/W low, then lets it go)
  verify  write, then ReadC64Mem the same bytes back and compare (counts DMA data errors here)
  read    ReadC64Mem of --len bytes (R/W never driven low by the TR)
  peek    --peeks one-byte reads (many short holds, as trmon's peeks)
  pause   pause the C64 for --hold ms and resume it (one long hold: thousands of held cycles)
  none    (phases only) no DMA at all: the baseline
HELDTEST finds a changed byte only when its sweep reaches the page, up to one sweep later (and not at all while paused), so the
script waits --settle seconds without any DMA before it reads a count it reports (default: 1.5 sweeps, timed at the start).
--phases runs each op for --seconds, settles, and reports what that op added. Without it, the counts are also read every --every
seconds while the ops run (each read is a DMA of its own). A loop counter that stops moving means the C64 crashed or hung (a lost
stack push, or a hold never released: section 62's bug, which upstream's remote pause still has under Kernal Replace with the
screen blanked). The end report has every data bit's flips by direction (all errors, counted on the C64) and which address bits
the logged errors (the first and the last 16) have in common. A clean run: GUARD, CPU, REU and DATA all 0.
-H takes host[:port] (TCP) or a USB serial device (/dev/cu.usbmodem..., /dev/ttyACM0; POSIX only). Both show the problem.
Needs trlib.py from teensyrom-rcp (github.com/wesbiggs/teensyrom-rcp): $TRLIB_DIR, next to this script (the HELDTEST kit), or
../teensyrom-rcp next to this repository."""
import argparse
import itertools
import os
import sys
import time
from pathlib import Path

ST, TARGET, TARGET_END = 0x1100, 0x1200, 0x1800
OPS = ("write", "verify", "read", "peek", "pause")
ALL_PHASES = ("none", "read", "peek", "write", "verify", "pause")
KINDS = {1: "guard byte changed", 2: "own store lost", 3: "stack byte wrong", 4: "stack pointer moved", 5: "REU $FF00 trigger fired"}
F_B, F_REU, F_BLANK, F_HASREU = 1, 2, 4, 8
GUARD_PAGES = (0xD0 - 0x18) + 0x20      # one sweep = one loop per guard page


def pattern(i, seed):
    return (i * 0x4D + seed) & 0xFF


def trlib():
    me = Path(__file__).resolve().parent
    d = os.environ.get("TRLIB_DIR") or (str(me) if (me / "trlib.py").exists() else str(me.parent.parent / "teensyrom-rcp"))
    sys.path.insert(0, d)
    try:
        import trlib as t
    except ImportError:
        sys.exit(f"heldtest: trlib.py not found in {d} (set TRLIB_DIR to your teensyrom-rcp checkout)")
    return t


class Status:
    """HELDTEST's status block (tests/asm/heldtest.s, S_*; version 2 and on: the ring and the bit tally)"""
    SIZE = 0x100

    def __init__(self, b):
        w = lambda o: b[o] | b[o + 1] << 8  # noqa: E731
        self.magic = bytes(b[0:2])
        self.flags = b[2]
        self.loops = b[3] | b[4] << 8 | b[5] << 16
        self.sweeps, self.gerr, self.werr, self.reu = w(6), w(8), w(10), w(12)
        self.nlog, self.version = b[14], b[15]
        self.last = tuple(b[16:21])
        self.log = [tuple(b[0x20 + 5 * i:0x25 + 5 * i]) for i in range(min(self.nlog, 16))]
        self.ring, self.up, self.dn = [], [0] * 8, [0] * 8
        if self.version >= 2:
            ridx, total = b[21] & 15, self.gerr + self.werr + self.reu
            ring = [tuple(b[0x80 + 5 * i:0x85 + 5 * i]) for i in range(16)]
            self.ring = ring[ridx:] + ring[:ridx] if total >= 16 else ring[:ridx]
            self.up = [w(0xD0 + 2 * i) for i in range(8)]
            self.dn = [w(0xE0 + 2 * i) for i in range(8)]

    def errors(self): return self.gerr + self.werr + self.reu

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
    return f"${hi << 8 | lo:04x}: {what}, got ${got:02x} expected ${exp:02x}  (bits {got ^ exp:08b} changed)"


def bit_report(s):
    """the C64's per-bit counts, all data errors so far"""
    if not any(s.up) and not any(s.dn):
        return []
    lines = ["data bit flips (all errors): " + "".join(f"{'D' + str(b):>7}" for b in range(7, -1, -1))]
    lines.append("  0 -> 1                    " + "".join(f"{s.up[b]:7}" for b in range(7, -1, -1)))
    lines.append("  1 -> 0                    " + "".join(f"{s.dn[b]:7}" for b in range(7, -1, -1)))
    return lines


def addr_mask(entries):
    """A15..A0 over the logged guard/store/stack errors: 1 = set in all, 0 = clear in all, x = varies"""
    addrs = sorted({e[1] << 8 | e[0] for e in entries if e[4] in (1, 2, 3)})
    if len(addrs) < 2:
        return None, addrs
    out = ""
    for bit in range(15, -1, -1):
        v = {a >> bit & 1 for a in addrs}
        out += ("1" if v == {1} else "0") if len(v) == 1 else "x"
        if bit % 4 == 0 and bit:
            out += " "
    return out, addrs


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
    elif op == "pause":
        tr.pause(True)
        time.sleep(a.hold / 1000)
        tr.pause(False)
    else:
        time.sleep(0.05)
    return 0


class Run:
    def __init__(self, t, tr, a):
        self.t, self.tr, self.a = t, tr, a
        self.counts, self.data_err, self.seed, self.shown = {}, 0, 0, set()

    def status(self):
        return Status(self.tr.read_mem(ST, Status.SIZE))

    def show_new(self, s):
        for e in s.log + s.ring:
            if e not in self.shown:
                self.shown.add(e)
                print("    " + entry(e))

    def ops(self, ops, seconds, every=None):
        """run ops for seconds; with every, print the counts that often. False when the C64 or the TR stopped answering"""
        t0 = last_st = time.monotonic()
        last_loops, stalled = None, 0
        while time.monotonic() - t0 < seconds:
            op = next(ops)
            self.seed = (self.seed + 0x35) & 0xFF
            try:
                self.data_err += one_round(self.tr, self.a, op, self.seed)
            except self.t.TRError as e:
                print(f"TR error in {op}: {e} (a C64 held and never released fails every DMA)")
                return False
            self.counts[op] = self.counts.get(op, 0) + 1
            if self.a.pace:
                time.sleep(self.a.pace)
            now = time.monotonic()
            if every and now - last_st >= every:
                try:
                    s = self.status()
                except self.t.TRError as e:
                    print(f"TR error reading the status: {e} (a C64 held and never released fails every DMA)")
                    return False
                rate = (s.loops - (last_loops if last_loops is not None else s.loops)) % (1 << 24) / (now - last_st)
                last_st = now
                print(f"{now - t0:6.1f} s: loops {s.loops:8} ({rate:5.0f}/s) sweeps {s.sweeps:5}  GUARD {s.gerr}  CPU {s.werr}  "
                      f"REU {s.reu}  DATA {self.data_err}")
                self.show_new(s)
                if s.magic == b"QU":
                    print("HELDTEST quit (RUN/STOP)")
                    return False
                stalled = stalled + 1 if s.loops == last_loops else 0
                last_loops = s.loops
                if stalled >= 2:
                    print("the C64's loop counter stopped: crashed, or held and never released (see the docstring)")
                    return False
        return True

    def settle(self):
        """no DMA for --settle seconds, then the counts; None when the read fails or the C64 stopped"""
        time.sleep(self.a.settle)
        try:
            s = self.status()
        except self.t.TRError as e:
            print(f"TR error reading the status after settling: {e}")
            return None
        return s


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-H", "--host", help="host[:port] or a serial device (else $TR_HOST)")
    ap.add_argument("--op", choices=OPS + ("mix",), default="mix")
    ap.add_argument("--phases", help="comma list of ops (and 'none'), or 'all' (%s): each run for --seconds, then settled and "
                    "counted on its own" % ",".join(ALL_PHASES))
    ap.add_argument("--seconds", type=float, default=60.0, help="run time (per phase with --phases; default 60)")
    ap.add_argument("--len", type=int, default=256, help="bytes per write/verify/read (1-%d, default 256)" % (TARGET_END - TARGET))
    ap.add_argument("--peeks", type=int, default=64, help="one-byte reads per peek round (default 64)")
    ap.add_argument("--hold", type=float, default=50.0, help="ms per pause round (default 50)")
    ap.add_argument("--pace", type=float, default=0.0, help="seconds between rounds (default 0)")
    ap.add_argument("--every", type=float, default=2.0, help="seconds between status reads without --phases (default 2)")
    ap.add_argument("--settle", type=float, help="seconds without DMA before a count is read (default: 1.5 sweeps, timed at the start)")
    ap.add_argument("--selftest", action="store_true", help="write one byte into a guard page ($1800) once: GUARD must count it")
    a = ap.parse_args()
    if not 1 <= a.len <= TARGET_END - TARGET:
        sys.exit(f"heldtest: --len must be 1-{TARGET_END - TARGET}")
    phases = None
    if a.phases:
        phases = list(ALL_PHASES) if a.phases == "all" else [p.strip() for p in a.phases.split(",") if p.strip()]
        bad = [p for p in phases if p not in ALL_PHASES]
        if bad:
            sys.exit(f"heldtest: unknown phase {', '.join(bad)} (pick from {', '.join(ALL_PHASES)})")
    t = trlib()
    with t.TR(*t.split_host(a.host)) as tr:
        run = Run(t, tr, a)
        s0 = run.status()
        if s0.magic != b"HT":
            sys.exit(f"heldtest: no HELDTEST running (${ST:04x} reads {s0.magic.hex()}, want 4854; start it and answer its questions first)")
        print(f"HELDTEST v{s0.version}, mode {s0.mode()}")
        if s0.version < 2:
            print("  (an old HELDTEST: no ring of the last errors, no bit counts; rebuild heldtest.prg)")
        if a.settle is None:
            time.sleep(1.0)
            s1 = run.status()
            rate = (s1.loops - s0.loops) % (1 << 24)
            a.settle = 1.5 * GUARD_PAGES / rate + 0.5 if rate else 10.0
            print(f"idle: {rate} loops/s, a sweep {GUARD_PAGES / rate if rate else 0:.1f} s; settling {a.settle:.1f} s before each count")
            s0 = s1
        start = s0
        run.show_new(s0)
        if a.selftest:
            tr.write_mem(0x1800, bytes([tr.read_mem(0x1800, 1)[0] ^ 0xFF]))
            print("selftest: flipped $1800")
        ok, rows = True, []
        if phases:
            before = s0
            for p in phases:
                print(f"phase {p}: {a.seconds:g} s, then {a.settle:.1f} s quiet")
                ok = run.ops(itertools.repeat(p), a.seconds)
                s = run.settle() if ok else None
                if s is None:
                    rows.append((p, None))
                    break
                rows.append((p, (s.gerr - before.gerr, s.werr - before.werr, s.reu - before.reu)))
                print(f"  GUARD +{rows[-1][1][0]}  CPU +{rows[-1][1][1]}  REU +{rows[-1][1][2]}")
                run.show_new(s)
                before = s
                if s.magic == b"QU":
                    print("HELDTEST quit (RUN/STOP)")
                    break
        else:
            ops = itertools.cycle(OPS) if a.op == "mix" else itertools.repeat(a.op)
            ok = run.ops(ops, a.seconds, every=a.every)
        s = run.settle() if ok else None
        if s is None:
            try:
                s = run.status()
            except t.TRError:
                s = None
        if s is None:
            sys.exit("heldtest: no final status (the C64 or the TR stopped answering)")
        run.show_new(s)
    print("\nrounds: " + ", ".join(f"{k} {v}" for k, v in run.counts.items()))
    if rows:
        print("per phase (after settling):    GUARD    CPU    REU")
        for p, d in rows:
            print(f"  {p:28}" + ("   (stopped: no count)" if d is None else f"{d[0]:7}{d[1]:7}{d[2]:7}"))
    print(f"C64: loops {(s.loops - start.loops) % (1 << 24)}, sweeps {s.sweeps}, guard errors {s.gerr}, CPU errors {s.werr}, "
          f"REU fired {s.reu}; host: DMA data errors {run.data_err}")
    logged = s.log + [e for e in s.ring if e not in s.log]
    if s.log:
        print("first errors:")
        for e in s.log:
            print("  " + entry(e))
    late = [e for e in s.ring if e not in s.log]
    if late:
        print("last errors:")
        for e in late:
            print("  " + entry(e))
    elif s.errors() > len(s.log):
        print(f"  (the log keeps the first 16; last: {entry(s.last)})")
    for line in bit_report(s):
        print(line)
    mask, addrs = addr_mask(logged)
    if mask:
        print(f"address bits of the {len(addrs)} logged addresses, A15..A0 (1/0 = the same in all, x = varies): {mask}")
    if s.errors() + run.data_err == 0:
        print("clean")
    else:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:      # trlib's TRError (no connection, time-out) as one line, not a traceback
        if type(e).__name__ != "TRError":
            raise
        sys.exit(f"heldtest: {e}")
