#!/usr/bin/env python3
"""The KERNAL's lazy bus scan (bus_scan in patches/vcall.inc) in a 6502 simulator (py65; skipped when it is not installed).

LISTEN 8 through the hook ($ED0C) on a synthetic stock image, as in test_vcall_gate.py. The mailbox is a small model of the Teensy:
the first LISTEN gets STAT_SCAN, SCAN says two drives wait, the scan's own LISTEN / SECOND / UNLSN are not its (the real bus), each
FREE hands out a number, then the LISTEN sent again is its. The real bus is faked where the stock IEC code would drive it, as in
test_banner.py, and the DATA line that data_up checks before each LISTEN is read through DEBPIA ($EEA9). The case this is for
(docs/DESIGN.md 72): a DATA line stuck low, where the stock LISTEN would wait for good."""
import pathlib, subprocess, sys, tempfile

try:
    from py65.devices.mpu6502 import MPU
except ImportError:
    print("SKIP py65 not installed (pip install py65): bus_scan not simulated"); sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
stock = bytearray(8192); stock[0xA31:0xA34] = bytes([0x20, 0xEA, 0xFF]); stock[0x1D9:0x1DB] = bytes([0xA2, 0x01]); stock[0x5EE:0x5F3] = bytes([0xA2, 0x09, 0x78, 0x86, 0xC6])
stock[0x429:0x447] = bytes.fromhex("a973a0e4201eaba53738e52baaa538e52c20cdbda960a0e4201eab4c44a6")   # INITMS from $E429 (the banner patch)
stock[0x49A:0x4AC] = b" 64K RAM SYSTEM  \0"                                       # the stock line's text (the banner reuses it)
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); (t / "stock.bin").write_bytes(stock)
    subprocess.run([sys.executable, "-I", str(ROOT / "tools/build.py"), str(t / "stock.bin"), str(t / "k.bin")], check=True, capture_output=True)
    img = (t / "k.bin").read_bytes()

CMD, ARG, DATA, STAT, MST, ID0, ID1 = 0xDE0A, 0xDE0B, 0xDE0C, 0xDE0D, 0xDE0E, 0xDF38, 0xDF39   # ID0/ID1: Multi IO's descriptor "TR"
C_LISTEN, C_SECOND, C_UNLSN, C_SCAN, C_FREE = 1, 3, 7, 14, 15
OK, NOTMINE, SCAN = 0x5A, 0xA5, 0x3C
ST = 0x90
RET = 0x1234                                                    # LISTEN's caller: a JSR from $1231
JUMPS = {0xFFB1: 0xED0C, 0xFF93: 0xEDB9, 0xFFAE: 0xEDFE}        # the jump table (not in the synthetic image) -> the hooked entries


class Teensy(list):
    """IO1 as TDrive answers it during a run's first LISTEN: a mailbox model, the transactions recorded in `log`."""
    def __init__(self, data, need):
        super().__init__(data); self.need = need; self.scanning = self.scanned = False; self.free = []; self.log = []
        self.stat = 0x80; self.data = 0
    def __getitem__(self, i):
        if i == ID0: return 0x54
        if i == ID1: return 0x52
        if i == STAT: return self.stat
        if i == DATA: return self.data
        if i == MST: return 0
        if 0xDE00 <= i < 0xE000: return i >> 8
        return list.__getitem__(self, i)
    def __setitem__(self, i, v):
        if i == CMD:
            arg = list.__getitem__(self, ARG)
            self.log.append((v, arg)); self.data = 0
            if v == C_SCAN: self.scanning = True; self.stat, self.data = OK, self.need
            elif v == C_FREE:
                self.free.append(arg); self.data = max(self.need - len(self.free), 0); self.stat = OK
                if not self.data: self.scanning, self.scanned = False, True
            elif self.scanning: self.stat = NOTMINE                 # the scan's probes go to the real bus
            elif v == C_LISTEN and not self.scanned: self.stat = SCAN
            else: self.stat = OK
            return
        list.__setitem__(self, i, v)


def listen(bus=(), data_low=0, need=2, steps=4_000_000):
    """LISTEN 8 at the run's first transaction. bus: numbers a real drive answers at; data_low: reads after each DATAHI that find DATA
    low (-1: for good) -> (numbers handed out, real-bus log, DATA reads of each check, mailbox log)"""
    m = MPU()
    m.memory[0xE000:0xE000 + 8192] = list(img)
    t = Teensy(m.memory, need)
    m.memory = t
    m.sp = 0xFD; t[0x1FF] = (RET - 1) >> 8; t[0x1FE] = (RET - 1) & 0xFF
    m.a, m.x, m.y, m.pc = 8, 0x33, 0x44, 0xED0C
    t[ST] = 0
    log, cur, reads = [], [None], []

    def rts():
        lo = t[0x101 + m.sp]; hi = t[0x102 + m.sp]; m.sp += 2
        m.pc = (lo | hi << 8) + 1

    for _ in range(steps):
        pc = m.pc
        if pc == RET: break
        if pc in JUMPS: m.pc = JUMPS[pc]
        elif pc == 0xF0A4: rts()                                # RS-232 NMI check before LISTEN
        elif pc == 0xED11:                                      # byte under ATN: LISTEN n, or UNLISTEN $3F
            if m.a == 0x3F: log.append("UNLSN")
            else:
                cur[0] = m.a & 0x1F; log.append("LISTEN %d" % cur[0])
                if not bus: t[ST] = t[ST] | 0x80
            rts()
        elif pc == 0xED36:                                      # SECOND ($95)
            log.append("SECOND %02X" % t[0x95])
            if cur[0] not in bus: t[ST] = t[ST] | 0x80
            rts()
        elif pc in (0xEDBE, 0xEE03): rts()
        elif pc == 0xEE97: reads.append(0); rts()               # DATAHI: a new check starts
        elif pc == 0xEEA9:                                      # DEBPIA: C = DATA in
            reads[-1] += 1
            m.p = (m.p | 1) if data_low >= 0 and reads[-1] > data_low else (m.p & ~1)
            rts()
        else:
            assert pc >= 0xF000 or pc < 0xE000 or 0xED00 <= pc < 0xEE20, "ran into stock code at $%04X" % pc
            m.step()
    else:
        raise AssertionError("no end: %r" % log)
    assert t[ST] == 0, "ST left at %02X" % t[ST]
    assert t.log[0] == (C_LISTEN, 8) and t.log[-1] == (C_LISTEN, 8) and t.stat == OK, t.log   # sent again after the scan, and taken
    return t.free, log, reads, t.log


free, log, reads, _ = listen()                                   # empty bus: LISTEN itself fails
assert free == [8, 9] and log == ["LISTEN 8", "LISTEN 9"] and reads == [1, 1], (free, log, reads)
free, log, reads, _ = listen(bus=(8, 10))                        # real drives at 8 and 10: LISTEN + SECOND, UNLSN where one answers
assert free == [9, 11], free
assert log == ["LISTEN 8", "SECOND 6F", "UNLSN", "LISTEN 9", "SECOND 6F", "LISTEN 10", "SECOND 6F", "UNLSN", "LISTEN 11", "SECOND 6F"], log
assert reads == [1] * 4, reads
free, log, reads, _ = listen(need=1)                             # one unit waits (the other fixed or absent)
assert free == [8] and len(reads) == 1, (free, reads)

# DATA stuck low (a faulty serial port, docs/DESIGN.md 72): no LISTEN on the real bus at all (the stock one would wait for good),
# each number free after about 1 s of reads (128 x 256; the first round's X is whatever it was)
free, log, reads, mb = listen(bus=(8,), data_low=-1)
assert free == [8, 9] and log == [], (free, log)
assert len(reads) == 2 and all(127 * 256 < r <= 128 * 256 for r in reads), reads
assert not any(c in (C_SECOND, C_UNLSN) for c, _ in mb), mb
# a device that lets go of DATA after a while: probed as usual
free, log, reads, _ = listen(bus=(8,), data_low=3000)
assert free == [9, 10] and reads == [3001] * 3 and log[0] == "LISTEN 8", (free, reads, log)

print("PASS bus_scan: empty bus / real drives / one unit; DATA stuck low: no LISTEN, numbers free after ~1 s each; DATA let go late: probed")
