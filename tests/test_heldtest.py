#!/usr/bin/env python3
"""HELDTEST (tests/asm/heldtest.s) in py65: the program's own logic, with the faults a DMA hold could cause played by the test
(a guard byte changed under BASIC or the KERNAL, a lost store, a wrong stack byte, a REU command fired). $01 banking of the BASIC
and KERNAL ROMs is modelled (reads see a fake ROM unless banked out; writes always reach RAM), so the program must bank out to
see its guards. The hardware run is tools/heldtest.py against the program on a C64 (docs/DESIGN.md 69)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import py65  # noqa: F401
except ImportError:
    print("SKIP py65 not installed (pip install py65): HELDTEST not run"); sys.exit(0)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
from c64_sim import C64  # noqa: E402
import heldtest  # noqa: E402

ST = heldtest.ST
WBUF = 0x1000
S_FLAGS, S_LOOPS, S_SWEEP, S_GERR, S_WERR, S_REU, S_NLOG, S_LAST, S_LOG = (ST + 2, ST + 3, ST + 6, ST + 8, ST + 10, ST + 12,
                                                                           ST + 14, ST + 16, ST + 0x20)
SWEEP = (0xD0 - 0x18) + 0x20         # guard pages per sweep


def build():
    out = Path(tempfile.mkdtemp())
    cfg = out / "asm.cfg"
    cfg.write_text("MEMORY { LA: start=$07FF, size=2; M: start=$0801, size=$07FF, file=%O; }\n"
                   "SEGMENTS { LOADADDR: load=LA, type=ro; CODE: load=M, type=ro; RODATA: load=M, type=ro; }\n")
    subprocess.run(["ca65", "-o", str(out / "h.o"), str(ROOT / "tests/asm/heldtest.s")], check=True)
    subprocess.run(["ld65", "-C", str(cfg), "-o", str(out / "h.prg"), str(out / "h.o")], check=True)
    return (out / "h.prg").read_bytes()


PRG = build()


def guard(addr):
    return (addr & 0xFF) ^ (((addr >> 8) * 0x3B + 0xC3) & 0xFF)


class Sim(C64):
    """keys: the answers to the questions; stop: the loop count at which RUN/STOP goes down; events: {loop: fn} run once each,
    at the program's per-loop RUN/STOP check; reu: REU registers answer"""

    def __init__(self, keys, stop, events=None, reu=False):
        super().__init__(PRG, drive=None, mem={1: 0x37}, layout=None)
        self.ram = self.mem._subject
        self.stop, self.events, self.reu = stop, dict(events or {}), reu
        self.reu_status, self.reu_cmds, self.ff00_writes = 0, [], 0
        self.mem.subscribe_to_read(range(0xA000, 0xC000), lambda a: 0xEA if self.ram[1] & 3 == 3 else None)
        self.mem.subscribe_to_read(range(0xE000, 0x10000), lambda a: 0x4C if self.ram[1] & 2 else None)
        self.mem.subscribe_to_read([0xDC01], self.matrix)
        self.mem.subscribe_to_read([0xDF00], self.reu_read_status)
        self.mem.subscribe_to_read([0xDF02, 0xDF03], lambda a: None if self.reu else 0xFF)
        self.mem.subscribe_to_write([0xFF00], self.ff00)
        self.traps[0xFFE1] = self.stopkey
        self.press(*keys)
        self.loops_seen = -1
        self.getin_banked = 0

    def io_write(self, addr, v):
        if addr == 0xDF01:
            self.reu_cmds.append(v)
        return None

    def reu_read_status(self, a):
        v, self.reu_status = self.reu_status, 0
        return v if self.reu else 0xFF

    def ff00(self, a, v):
        self.ff00_writes += 1
        return None

    def loops(self): return self.ram[S_LOOPS] | self.ram[S_LOOPS + 1] << 8 | self.ram[S_LOOPS + 2] << 16

    def tick(self):
        """once per loop: due events, then whether RUN/STOP is down"""
        n = self.loops()
        if n != self.loops_seen:
            self.loops_seen = n
            fn = self.events.pop(n, None)
            if fn: fn(self)
        return n >= self.stop

    def matrix(self, a):
        if self.ram[S_FLAGS] & heldtest.F_B: raise AssertionError("mode B read the keyboard matrix itself")
        return 0x7F if self.ram[0xDC00] == 0x7F and self.tick() else 0xFF

    def stopkey(self):
        if not self.ram[S_FLAGS] & heldtest.F_B: raise AssertionError("mode A called the KERNAL's STOP")
        self.ret(a=0 if self.tick() else 0xFF)

    def getin(self):
        if self.keys: return super().getin()
        if self.ram[S_LOOPS] == 0 and self.ram[ST] != ord("H"):
            return "wait"                                   # still at a question
        if not self.ram[S_FLAGS] & heldtest.F_B: raise AssertionError("mode A called GETIN")
        if self.ram[1] != 0x37: self.getin_banked += 1
        self.ret(a=0, carry=0)

    def go(self):
        r = self.run(max_steps=40_000_000)
        assert r == "end", r
        return heldtest.Status(bytes(self.ram[ST:ST + heldtest.Status.SIZE]))

    def w(self, a): return self.ram[a] | self.ram[a + 1] << 8

    def screen_hex(self, row, col, n):
        out = ""
        for c in self.ram[0x0400 + row * 40 + col:0x0400 + row * 40 + col + n]:
            out += chr(c) if c >= 0x30 else chr(c + 0x40)
        return out


class HeldTest(unittest.TestCase):
    def test_mode_a_clean_sweep(self):
        s = Sim("AN", stop=SWEEP + 3)
        st = s.go()
        self.assertEqual(st.magic, b"QU")
        self.assertEqual(st.flags, 0)
        self.assertEqual((st.sweeps, st.gerr, st.werr, st.reu, st.nlog), (1, 0, 0, 0, 0))
        self.assertEqual(s.ram[1], 0x37)                   # ROMs back in after RUN/STOP
        self.assertEqual(s.ram[0x1800], guard(0x1800))
        self.assertEqual(s.ram[0xBFFF], guard(0xBFFF))
        self.assertEqual(s.ram[0xFFF9], guard(0xFFF9))
        nmi = s.ram[0xFFFA] | s.ram[0xFFFB] << 8
        self.assertEqual(s.ram[nmi], 0x40)                 # RTI
        self.assertEqual(s.screen_hex(5, 10, 6), "%06X" % (SWEEP + 3))
        self.assertIn("BYE", s.screen.text())
        self.assertNotEqual(s.ram[0xD020], 2)

    def test_mode_a_stray_write_at_bfff(self):
        def stray(s): s.ram[0xBFFF] = 0xD5                 # what the C64 saw with TDrive's DMA LOAD (docs/DESIGN.md 68)
        s = Sim("AN", stop=0xC0 - 0x18 + 2, events={5: stray})
        st = s.go()
        self.assertEqual((st.gerr, st.werr, st.nlog), (1, 0, 1))
        self.assertEqual(st.log[0], (0xFF, 0xBF, 0xD5, guard(0xBFFF), 1))
        self.assertEqual(s.ram[0xBFFF], guard(0xBFFF))       # repaired
        self.assertEqual(s.ram[0xD020], 2)
        self.assertEqual(heldtest.entry(st.log[0]), f"$bfff: guard byte changed, got $d5 expected ${guard(0xBFFF):02x}  (bits {0xD5 ^ guard(0xBFFF):08b} changed)")
        self.assertEqual(st.version, 2)
        self.assertEqual(st.ring, st.log)                  # one error: the same entry in both
        self.assertEqual(s.screen_hex(12, 10, 4), "BFFF")
        self.assertEqual(s.screen_hex(7, 10, 4), "0001")

    def test_mode_b_banks_for_rom_pages(self):
        def stray(s): s.ram[0xFFFF] ^= 0x10                # the IRQ vector's high byte in RAM: a held write to $FFFF
        s = Sim("BN", stop=SWEEP + 2, events={3: stray})
        st = s.go()
        self.assertEqual(st.flags, heldtest.F_B)
        self.assertEqual((st.sweeps, st.gerr, st.werr), (1, 1, 0))
        self.assertEqual(st.log[0][:2], (0xFF, 0xFF))
        self.assertEqual(s.getin_banked, 0)                # every KERNAL call with the ROMs in
        self.assertEqual(s.ram[1], 0x37)

    def test_lost_store(self):
        def arm(s):
            def drop(a, v):
                if not drop.done:
                    drop.done = True
                    return v ^ 0x01
                return None
            drop.done = False
            s.mem.subscribe_to_write([WBUF + 0x40], drop)
        s = Sim("AN", stop=6, events={4: arm})
        st = s.go()
        self.assertEqual((st.gerr, st.werr), (0, 1))
        lo, hi, got, exp, kind = st.log[0]
        self.assertEqual((lo, hi, kind, got ^ exp), (0x40, 0x10, 2, 0x01))

    def test_stack_byte_wrong(self):
        i = PRG.index(bytes([0x8A, 0x45, 0xFD, 0x48, 0xE8, 0xE0, 0x10]))     # stack's push loop: TXA, EOR seedv, PHA, INX, CPX #16
        pha = 0x07FF + i + 3

        def arm(s):
            def bump(a, v):
                if not bump.done and s.cpu.pc == pha + 1:  # py65 has stepped past the opcode
                    bump.done = True
                    return v ^ 0x80
                return None
            bump.done = False
            s.mem.subscribe_to_write(range(0x0100, 0x0200), bump)
        s = Sim("AN", stop=6, events={4: arm})
        st = s.go()
        self.assertEqual((st.gerr, st.werr), (0, 1))
        lo, hi, got, exp, kind = st.log[0]
        self.assertEqual((hi, kind, got ^ exp), (0x01, 3, 0x80))

    def test_reu_trigger_fired(self):
        def fire(s): s.reu_status = 0x40                   # a held cycle taken for a write to $FF00
        s = Sim("AYN", stop=8, events={5: fire}, reu=True)
        st = s.go()
        self.assertEqual(st.flags, heldtest.F_REU | heldtest.F_HASREU)
        self.assertEqual((st.reu, st.gerr, st.werr), (1, 0, 0))
        self.assertEqual(st.log[0][4], 5)
        self.assertEqual(s.reu_cmds, [0x80, 0x80])         # armed, re-armed after it fired
        self.assertEqual(s.ff00_writes, 1)                 # only the fill wrote $FF00, before arming

    def test_no_reu_no_question(self):
        s = Sim("AN", stop=2)                              # "N" answers the blank question; no REU question
        st = s.go()
        self.assertEqual(st.flags, 0)
        self.assertEqual(s.reu_cmds, [])

    def test_blank_screen(self):
        s = Sim("BY", stop=3, events={2: lambda s: setattr(s, "d011", s.ram[0xD011])})
        s.ram[0xD011] = 0x1B
        st = s.go()
        self.assertEqual(st.flags, heldtest.F_B | heldtest.F_BLANK)
        self.assertEqual(s.d011 & 0x10, 0)
        self.assertEqual(s.ram[0xD011] & 0x10, 0x10)

    def test_log_keeps_16(self):
        def many(s):
            for i in range(20): s.ram[0x1820 + i] ^= 0xFF
        s = Sim("AN", stop=4, events={0: many})
        st = s.go()
        self.assertEqual((st.gerr, st.nlog, len(st.log)), (20, 16, 16))
        self.assertEqual(st.log[15][:2], (0x2F, 0x18))
        self.assertEqual(st.last[:2], (0x33, 0x18))
        self.assertEqual([e[0] for e in st.ring], list(range(0x24, 0x34)))     # the last 16, oldest first
        self.assertEqual(sum(st.up) + sum(st.dn), 20 * 8)                     # every bit of 20 bytes flipped
        for b in range(8):                                                    # each bit counted in the direction it went
            want_up = sum(1 for i in range(20) if not guard(0x1820 + i) >> b & 1)
            self.assertEqual((st.up[b], st.dn[b]), (want_up, 20 - want_up))
        mask, addrs = heldtest.addr_mask(st.log + st.ring)
        self.assertEqual(len(addrs), 20)
        self.assertEqual(mask, "0001 1000 001x xxxx")

    def test_bit_tally_skips_sp_and_reu(self):
        def fire(s): s.reu_status = 0x40
        s = Sim("AYN", stop=8, events={5: fire}, reu=True)
        st = s.go()
        self.assertEqual(st.reu, 1)
        self.assertEqual(sum(st.up) + sum(st.dn), 0)
        self.assertEqual(heldtest.bit_report(st), [])


class Host(unittest.TestCase):
    def test_addr_mask(self):
        e = [(0x01, 0x71, 0, 1, 1), (0x84, 0x73, 0, 1, 1), (0x04, 0xF7, 0, 1, 1), (0, 1, 2, 3, 4)]   # SP entries are left out
        self.assertEqual(heldtest.addr_mask(e), ("x111 0xx1 x000 0x0x", [0x7101, 0x7384, 0xF704]))
        self.assertEqual(heldtest.addr_mask(e[:1])[0], None)


    """tools/heldtest.py's rounds against a fake TR (RAM only)"""
    class FakeTR:
        def __init__(self, flip=None):
            self.ram, self.calls, self.flip = bytearray(0x10000), [], flip

        def write_mem(self, a, d):
            self.calls.append(("w", a, len(d))); self.ram[a:a + len(d)] = d
            if self.flip is not None: self.ram[self.flip] ^= 1

        def read_mem(self, a, n): self.calls.append(("r", a, n)); return bytes(self.ram[a:a + n])

        def pause(self, on): self.calls.append(("p", on))

    def args(self, **k):
        import argparse
        return argparse.Namespace(**{"len": 16, "peeks": 3, "hold": 0, **k})

    def test_ops(self):
        tr = self.FakeTR()
        for op in heldtest.OPS:
            self.assertEqual(heldtest.one_round(tr, self.args(), op, 7), 0)
        self.assertEqual(tr.calls, [("w", 0x1200, 16), ("w", 0x1200, 16), ("r", 0x1200, 16), ("r", 0x1200, 16),
                                    ("r", 0x1200, 1), ("r", 0x1207, 1), ("r", 0x120E, 1), ("p", True), ("p", False)])

    def test_verify_counts_data_errors(self):
        tr = self.FakeTR(flip=0x1205)
        self.assertEqual(heldtest.one_round(tr, self.args(), "verify", 7), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
