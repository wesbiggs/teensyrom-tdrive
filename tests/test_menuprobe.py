#!/usr/bin/env python3
"""The TR menu's launch-time bus probe (TDriveProbe in the tree's MainMenu.asm) in a 6502 simulator (py65), for what VICE cannot show: a serial
DATA line stuck low (docs/DESIGN.md 72). tests/menuprobe_vice.py runs the same routine with true-drive 1541s.

The routine is assembled with ACME into the harness menuprobe_vice.py uses (copied here) (IO1 registers as RAM at $C900). The C64's KERNAL calls
LISTEN / SECOND / UNLSN ($FFB1 / $FF93 / $FFAE) are trapped and fake the bus as in test_banner.py; CIA 2's port $DD00 is modelled
for the DATA input (bit 7), which reads low for `data_low` reads after each write (-1: for good). A store to the control register
plays the Teensy, as TDrive_ProbeStep() answers (two units waiting; a number with $40 added was not probed)."""
import pathlib, shutil, subprocess, sys, tempfile

try:
    from py65.devices.mpu6502 import MPU
except ImportError:
    print("SKIP py65 not installed (pip install py65): the menu's bus probe not simulated"); sys.exit(0)
if not shutil.which("acme"):
    print("SKIP acme not installed: the menu's bus probe not simulated"); sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
IO1 = 0xC900                                                  # as in menuprobe_vice.py (which needs VICE and libd64 to import)
SCRATCH, CONTROL, PRESTART = IO1 + 41, IO1 + 4, 24
DONE = 0xC9FF
HARNESS = """
   IO1Port = $c900
   rwRegScratch = 41
   wRegControl = 4
   rCtlKERNALPreStartWAIT = 24
* = $c000
   lda #0
   sta rwRegScratch+IO1Port
   lda #rCtlKERNALPreStartWAIT
   sta wRegControl+IO1Port
   jsr WaitForTRDots
   jsr TDriveProbe
   lda #$42
   sta $c9ff
   rts
WaitForTRDots:  ;the Teensy (this script) answers at the store to the control register
   rts
!src "%s"
"""

sys.path.insert(0, str(ROOT / "tools"))
from trtree import tr
menu = (tr() / "Source/C64/MainMenuCRT/source/MainMenu.asm").read_text()   # the routine as menuprobe_vice.py takes it
start = menu.index(";TDrive: with a TDrive Special IO and a virtual drive without a fixed number")
end = menu.index("TDriveDataUpDone:\n   rts\n", start) + len("TDriveDataUpDone:\n   rts\n")
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / "probe.asm").write_text(menu[start:end])
    (t / "h.asm").write_text(HARNESS % (t / "probe.asm"))
    subprocess.run(["acme", "-f", "plain", "-o", str(t / "h.bin"), str(t / "h.asm")], check=True)
    code = (t / "h.bin").read_bytes()
ST, CIA2 = 0x90, 0xDD00
STUCK, END = 0x40, 0xFF


class C64(list):
    def __init__(self, data, need, data_low):
        super().__init__(data); self.need = need; self.data_low = data_low; self.reads = []; self.offered = []; self.left = 0
    def __getitem__(self, i):
        if i == CIA2:
            if not self.reads: self.reads.append(0)
            self.reads[-1] += 1
            low = self.data_low < 0 or self.reads[-1] <= self.data_low
            return (list.__getitem__(self, i) & 0x3F) | (0x00 if low else 0x80) | 0x40
        return list.__getitem__(self, i)
    def __setitem__(self, i, v):
        if i == CIA2: self.reads.append(0)
        list.__setitem__(self, i, v)
        if i == CONTROL and v == PRESTART:                   # KERNALPreStart() -> TDrive_ProbeStep() / TD_ProbeBegin()
            s = list.__getitem__(self, SCRATCH)
            if s == 0: self.left = self.need
            else:
                self.offered.append(s)
                self.left = 0 if s == END else max(self.left - 1, 0)
            list.__setitem__(self, SCRATCH, self.left)


def probe(bus=(), data_low=0, need=2, steps=6_000_000):
    """-> (numbers offered, bus log, $DD00 reads of each check)"""
    m = MPU()
    c = C64(m.memory, need, data_low)
    m.memory = c
    for i, b in enumerate(code): c[0xC000 + i] = b
    c[DONE] = 0; c[SCRATCH] = 0x77                             # a stale value: the harness clears it
    m.sp = 0xFD; c[0x1FF] = 0x12; c[0x1FE] = 0x33               # returns to $1234
    m.pc = 0xC000
    log, cur = [], [None]

    def rts():
        lo = c[0x101 + m.sp]; hi = c[0x102 + m.sp]; m.sp += 2
        m.pc = (lo | hi << 8) + 1

    for _ in range(steps):
        pc = m.pc
        if pc == 0x1234: break
        if pc == 0xFFB1:
            cur[0] = m.a; log.append("LISTEN %d" % m.a)
            if not bus: c[ST] = c[ST] | 0x80
            rts()
        elif pc == 0xFF93:
            log.append("SECOND %02X" % m.a)
            if cur[0] not in bus: c[ST] = c[ST] | 0x80
            rts()
        elif pc == 0xFFAE: log.append("UNLSN"); rts()
        else:
            assert 0xC000 <= pc < 0xC000 + len(code), "ran off at $%04X" % pc
            m.step()
    else:
        raise AssertionError("no end: %r" % log)
    assert c[DONE] == 0x42 and c[SCRATCH] == 0, (c[DONE], c[SCRATCH])
    return c.offered, log, [r for r in c.reads[1:] if r] if c.reads else []


off, log, reads = probe()                                     # empty bus: LISTEN fails at 8 and 9
assert off == [8, 9] and log == ["LISTEN 8", "LISTEN 9"], (off, log)
off, log, _ = probe(bus=(8, 10))                              # drives at 8 and 10
assert off == [9, 11] and log.count("UNLSN") == 2, (off, log)
off, log, _ = probe(bus=range(8, 31))                         # every number taken: the end marker
assert off == [END] and log.count("UNLSN") == 23, (off, log)
off, log, _ = probe(need=0)                                   # nothing waits: no probe
assert off == [] and log == [], (off, log)

# DATA stuck low (a faulty serial port): no LISTEN, which would wait for good; each number offered with $40 after about 1 s of
# reads (200 x 256 rounds of 19 cycles, two $DD00 reads each; the first round's X is whatever it was)
off, log, reads = probe(bus=(8,), data_low=-1)
assert off == [8 | STUCK, 9 | STUCK] and log == [], (off, log)
assert len(reads) == 2 and all(199 * 256 < r // 2 <= 200 * 256 for r in reads), reads
# a device letting go of DATA after a while: probed as usual
off, log, reads = probe(bus=(8,), data_low=3000)
assert off == [9, 10] and log[0] == "LISTEN 8", (off, log)

print("PASS menu probe (py65): empty bus / drives at 8 and 10 / all taken / nothing to probe; DATA stuck low: no LISTEN, numbers "
      "offered with $40 after ~1 s each; DATA let go late: probed")
