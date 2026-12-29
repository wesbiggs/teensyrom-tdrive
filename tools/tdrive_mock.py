#!/usr/bin/env python3
"""VICE-side mock of the TR+ virtual-drive mailbox (RAM at MBX, see Makefile).

The drive itself is the real C code (tdrive/tdrive.c via ctypes); only the mailbox
transport is faked here.

Drives x64sc through its binary monitor: a store-checkpoint on MBX+0 (CMD)
stops the CPU, this script plays the Teensy (state machine for IEC devices
8/9 backed by a tiny in-memory 'disk'), writes DATA/STAT/ST and resumes.
usage: tdrive_mock.py KERNAL.bin [basic|scan|variant]
       tdrive_mock.py STOCK.bin agent|agentscan TDAGENT.prg
       tdrive_mock.py - agent128|agent128scan TDAGENT128.prg
  basic    the whole feature test, no physical drives (the SD drive ends up as device 8 after the start-up scan)
  scan     physical 1541s at 8 and 10: the SD and USB drives must end up at 9 and 11
  agent    the plain-TeensyROM build (docs/DESIGN.md 52, 53) on the stock KERNAL: the agent (the tree's Source/C64/TDriveAgent/tdagent.asm) served from GeoRAM's
           page at $DE00 (the stand-in for the Teensy's IO1 page), all logic in tdrive/tdrive_vec.c (VVec); SYS to its INSTALL entry
  agentscan  the same with physical 1541s at 8 and 10: chaining to the real drives, copies between a real drive and ours
  agent128 the agent on a C128 in 128 mode (docs/DESIGN.md 56): x128 with its own ROMs (BASIC 7.0), the agent in GeoRAM as above,
           the mailbox in RAM at $3F00 / $3F80 (below $4000: RAM in the system bank) and mirrored into both RAM banks, since the
           engine switches bank 1 in to reach BASIC 7's strings and BLOAD / BSAVE data (on the Teensy both are in I/O, seen in every bank)
  agent128scan  the same with a physical 1541 at 8
"""
import socket, struct, subprocess, sys, time, threading, queue

MBX = 0xC800
WIN = 0xCA00                      # IO2 window (RAM here)
MIO = 0xC838                      # TeensyROM Multi IO's descriptor ($DF38 on hardware; the Makefile's -D MIO_ID): "TR" while a TDrive handler answers
CMD, ARG, DATA, STAT, ST, LEN, DEV0, DEV1 = (MBX + i for i in range(8))
(C_LISTEN, C_TALK, C_SECOND, C_TKSA, C_CIOUT, C_ACPTR, C_UNLSN, C_UNTLK) = range(1, 9)
NOT_MINE = 0xA5                   # STAT answer tokens (see tdrive/tdrive_io.h)
ANSWERED = 0x5A

# ---- drive backed by libd64 ------------------------------------------------
import ctypes, os, random, shutil, tempfile, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from d64py import LIB, Disk, TDrive, VIO, VVec, R_DEV0, R_DEV1, R_CMD, WIN_SIZE
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tests"))
from test_vio import HostStruct               # ctypes layout of td_host_t
import suite_files

OK = b"00, OK,00,00\r"

def make_image(workdir, bad):
    """Build a test disk with c1541: TEST (BASIC), BIG (multi-sector, load $2000), TDSUITE (bad = TDBAD.D64's bad file sector)."""
    rnd = random.Random(1)
    big = b"\x00\x20" + bytes(rnd.randrange(256) for _ in range(6000))
    prg = b"\x01\x08" + bytes.fromhex("0e08 0a00 99 22 48 49 22 00 00 00".replace(" ", ""))  # 10 PRINT"HI"
    (workdir / "test.prg").write_bytes(prg)
    (workdir / "big.prg").write_bytes(big)
    img = workdir / "t.d64"
    def c(*a): subprocess.run(["c1541", *a], check=True, capture_output=True)
    c("-format", "mockdisk,md", "d64", str(img))
    c("-attach", str(img), "-write", str(workdir / "test.prg"), "test")
    c("-attach", str(img), "-write", str(workdir / "big.prg"), "big")
    c("-attach", str(img), "-write", str(suite_files.build_tdsuite(workdir / "suite", bad, mock=True)), "tdsuite")   # BUSTEST on the RAM mailbox
    from make_util import build as build_util
    c("-attach", str(img), "-write", str(build_util(workdir / "util", mock=True)), "tdcopy")
    return img.read_bytes(), big


# ---- VICE binary monitor ---------------------------------------------------
# TD_MONITOR_PORT moves it off 6502, so two VICE runs (another checkout's tests, say) do not meet on one monitor
MON_PORT = int(os.environ.get("TD_MONITOR_PORT", "6502"))


class Mon:
    def __init__(self, port=MON_PORT):
        for _ in range(100):
            try:
                self.s = socket.create_connection(("127.0.0.1", port)); break
            except OSError: time.sleep(0.1)
        self.rid = 0
        self.screen_bank = 0              # x128: RAM bank 0 (the CPU may be stopped with bank 1 switched in)
        self.ev = queue.Queue()
        self.resp = {}
        self.cv = threading.Condition()
        threading.Thread(target=self.rx, daemon=True).start()

    def rx(self):
        buf = b""
        while True:
            d = self.s.recv(65536)
            if not d: return
            buf += d
            while len(buf) >= 12:
                ln = struct.unpack_from("<I", buf, 2)[0]
                if len(buf) < 12 + ln: break
                typ, err, rid = buf[6], buf[7], struct.unpack_from("<I", buf, 8)[0]
                body = buf[12:12 + ln]; buf = buf[12 + ln:]
                if rid == 0xFFFFFFFF: self.ev.put((typ, body))
                else:
                    with self.cv: self.resp[rid] = (typ, err, body); self.cv.notify_all()

    def req(self, cmd, body=b""):
        self.rid += 1
        self.s.sendall(struct.pack("<BBIIB", 2, 2, len(body), self.rid, cmd) + body)
        with self.cv:
            self.cv.wait_for(lambda: self.rid in self.resp, 10)
            return self.resp.pop(self.rid)

    def read(self, a, n, bank=0):     # bank: a VICE bank id (0 = what the CPU sees now; see banks())
        _, _, b = self.req(0x01, struct.pack("<BHHBH", 0, a, a + n - 1, 0, bank))
        return b[2:2 + n]
    def write(self, a, data, bank=0):
        self.req(0x02, struct.pack("<BHHBH", 0, a, a + len(data) - 1, 0, bank) + bytes(data))
    def banks(self):
        _, _, b = self.req(0x82)
        out, i = {}, 2
        for _ in range(struct.unpack_from("<H", b, 0)[0]):
            ln, bid, nl = b[i], struct.unpack_from("<H", b, i + 1)[0], b[i + 3]
            out[b[i + 4:i + 4 + nl].decode()] = bid; i += 1 + ln
        return out
    def go(self): self.req(0xAA)
    def jump(self, pc): self.req(0x32, struct.pack("<BHBBH", 0, 1, 3, 3, pc))   # registers set: PC (id 3)
    def keys(self, text): self.req(0x72, bytes([len(text)]) + text.encode("latin1"))
    def screen(self):
        raw = self.read(0x0400, 1000, self.screen_bank)
        out = []
        for r in range(25):
            row = ""
            for c in raw[r * 40:(r + 1) * 40]:
                c &= 0x7F
                row += chr(c + 64) if c < 32 else chr(c) if c < 64 else "?"
            out.append(row.rstrip())
        return out

def main(kernal, scenario="basic", vecprg=None):
    global MBX, WIN, CMD, ARG, DATA, STAT, ST, LEN, DEV0, DEV1
    c128 = scenario in ("agent128", "agent128scan")
    agent = scenario in ("agent", "agentscan") or c128
    scan = scenario in ("scan", "agentscan", "agent128scan")
    if c128:       # below $4000: RAM bank 0 in the system bank, where BASIC 7 calls the KERNAL from (see the docstring)
        MBX, WIN = 0x3F00, 0x3F80
        CMD, ARG, DATA, STAT, ST, LEN, DEV0, DEV1 = (MBX + i for i in range(8))
    workdir = pathlib.Path(tempfile.mkdtemp())
    drives = ["-drive8type", "0"]
    if scan:       # real 1541s at 8 and 10, each with a blank disk so that a LOAD gets a quick FILE NOT FOUND instead of a long "no disk" wait
        for n in (8, 10):
            subprocess.run(["c1541", "-format", "real%d,r%d" % (n, n), "d64", str(workdir / ("real%d.d64" % n))], check=True, capture_output=True)
            if c128: break
        rnd = random.Random(5)
        real = {"rprg": b"\x00\x40" + bytes(rnd.randrange(256) for _ in range(5000)),         # a PRG of 20 sectors
                "rseq": bytes([13, 0, 10, 255, 34, 44, 58] * 400),                                 # SEQ with CR, NUL, quotes, commas
                "test": b"\x01\x08" + b"real drive version"}                                      # exists on the SD already
        if agent:                                                                                 # a short SEQ for the byte-by-byte copies
            real["rsml"] = bytes([13, 0, 10, 255, 34, 44, 58, 65, 66, 67] * 12)
        for nm_, data in real.items():
            (workdir / (nm_ + ".bin")).write_bytes(data)
            subprocess.run(["c1541", "-attach", str(workdir / "real8.d64"), "-write", str(workdir / (nm_ + ".bin")), nm_ + (",s" if nm_ in ("rseq", "rsml") else "")],
                           check=True, capture_output=True)
        drives = ["-drive8type", "1541", "-drive8truedrive", "-drive9type", "0", "-drive10type", "1541", "-drive10truedrive", "-drive11type", "0",
                  "-8", str(workdir / "real8.d64"), "-10", str(workdir / "real10.d64")]
        if c128: drives = ["-drive8type", "1541", "-drive8truedrive", "-drive9type", "0", "-drive10type", "0", "-8", str(workdir / "real8.d64")]
    # the banner bytes as TD_BannerUnits (IOH_TDrive.c) writes them into the served image: SD automatic, USB automatic
    # in `scan` (a stick is attached there) and absent in `basic`
    if not c128:
        kimg = bytearray(pathlib.Path(kernal).read_bytes())
        tag = kimg.find(b"TDUNITS:")
        if tag >= 0: kimg[tag + 8:tag + 10] = bytes([0xFF, 0xFF if scan else 0xFE])
        kernal = str(workdir / "kernal.bin"); pathlib.Path(kernal).write_bytes(kimg)
    # -config + -default: start from VICE's defaults, not the user's vicerc (another VICE session saved e.g. Drive8Type=1581 with
    # TrapDevice8 there, which put a virtual drive at 8 and moved the SD drive to 9); a blank config file here also catches SaveResourcesOnExit
    (workdir / "vicerc").write_text("")
    geo = []
    if agent:      # the agent in GeoRAM's first page, at its link address: VICE's stand-in for the page the Teensy serves
        prg = pathlib.Path(vecprg).read_bytes()
        at = struct.unpack_from("<H", prg, 0)[0] - 0xDE00
        gimg = bytearray(512 * 1024); gimg[at:at + len(prg) - 2] = prg[2:]
        (workdir / "geo.bin").write_bytes(gimg)
        geo = ["-georam", "-georamsize", "512", "-georamimage", str(workdir / "geo.bin"), "+georamimagerw"]
    machine = ["x128"] if c128 else ["x64sc", "-kernal", kernal]                    # x128: its own ROMs (VICE's C128 data folder)
    reu = ["-reu", "-reusize", "512"] if scenario == "basic" else []   # TDSUITE's REUTEST (section 14)
    vice = subprocess.Popen([machine[0], "-config", str(workdir / "vicerc"), "-default", "-warp", *drives, *geo, *reu, *machine[1:],
                             "-binarymonitor", "-binarymonitoraddress", "ip4://127.0.0.1:%d" % MON_PORT],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        m = Mon()
        sdroot = workdir / "sdroot"; sdroot.mkdir()
        bad = suite_files.bad_image(sdroot / "tdbad.d64")                # TDSUITE's card files
        (sdroot / "tdplain.prg").write_bytes(suite_files.plain_prg())
        image, big = make_image(workdir, bad)
        if c128:       # a C128 boot sector on 1/0 (and taken in the BAM): "CBM", no extra sectors, the name, no file, code that marks $0C00
            image = bytearray(image)
            image[0:256] = (b"CBM" + bytes(4) + b"TDBOOT\x00" + b"\x00" + bytes([0xA9, 0x5A, 0x8D, 0x00, 0x0C, 0x60])).ljust(256, b"\x00")
            bam = 0x16500 + 4
            image[bam] -= 1; image[bam + 1] &= 0xFE
            image = bytes(image)
        disk = Disk(image)
        io = VIO()
        # a fake SD card for CD:/mount/renumber tests (tdsuite.bas)
        (sdroot / "mock.d64").write_bytes(image)
        for fmt, nm_, fn in (("d81", "bigdisk", "big.d81"), ("d71", "twodisk", "two.d71")):
            subprocess.run(["c1541", "-format", nm_ + ",xx", fmt, str(sdroot / fn)], check=True, capture_output=True)
            (workdir / "h.prg").write_bytes(b"\x01\x08" + bytes.fromhex("0b08 0a00 99 22 48 49 22 00 00 00".replace(" ", "")))   # 10 PRINT"HI"
            subprocess.run(["c1541", "-attach", str(sdroot / fn), "-write", str(workdir / "h.prg"), "hello"], check=True, capture_output=True)
        hs = {"cwd": sdroot, "disks": {}, "entries": [], "i": 0, "saved": [], "cur": None, "snap": None, "plain": None}
        def h_mount(ctx, unit, name, out):              # an image keeps its contents across unmount / mount (written back, as on the card)
            p = hs["cwd"] / name.decode().lower()
            if not p.exists() or p.is_dir(): return 62
            d = hs["disks"].get(p) or hs["disks"].setdefault(p, Disk(p.read_bytes())); hs["cur"] = d; out[0] = ctypes.addressof(d.d); return 0
        def h_create(ctx, unit, name, size, out):
            p = hs["cwd"] / name.decode().lower()
            if p.exists(): return 63
            p.write_bytes(bytes(size)); return h_mount(ctx, unit, name, out)
        def h_popen(ctx, unit, name, size):
            p = hs["cwd"] / name.decode().lower()
            if not p.is_file(): return 62
            hs["plain"] = [p.read_bytes(), 0]; size[0] = len(hs["plain"][0]); return 0
        def h_pread(ctx, unit, buf, n):
            data, pos = hs["plain"]; part = data[pos: pos + n]; hs["plain"][1] += len(part)
            ctypes.memmove(buf, part, len(part)); return len(part)
        def h_mkdir(ctx, unit, name):
            q = hs["cwd"] / name.decode().lower()
            if q.exists(): return 63
            q.mkdir(); return 0
        def h_rmdir(ctx, unit, name):
            q = hs["cwd"] / name.decode().lower()
            if not q.is_dir(): return 62
            if any(q.iterdir()): return 63
            q.rmdir(); return 0
        def h_scratch(ctx, unit, name):
            q = hs["cwd"] / name.decode().lower()
            if not q.is_file(): return 62
            q.unlink(); hs["disks"].pop(q, None); return 0
        def h_unmount(ctx, unit): hs["cur"] = None
        def h_chdir(ctx, unit, name):
            n = name.decode().lower()
            if n == "/": hs["cwd"] = sdroot; return 0
            q = hs["cwd"].parent if n == ".." else hs["cwd"] / n
            if not q.is_dir(): return 62
            hs["cwd"] = q; return 0
        def h_dir_open(ctx, unit, title):
            ctypes.memmove(title, b"SD:/\0", 5)
            hs["entries"] = sorted(hs["cwd"].iterdir()); hs["i"] = 0; return 0
        def h_dir_next(ctx, unit, name, size, is_dir):
            if hs["i"] >= len(hs["entries"]): return 0
            p = hs["entries"][hs["i"]]; hs["i"] += 1
            ctypes.memmove(name, p.name.upper().encode()[:16] + b"\0", min(len(p.name), 16) + 1)
            size[0] = 0 if p.is_dir() else p.stat().st_size; is_dir[0] = int(p.is_dir()); return 1
        cbs = HostStruct()
        cbs.mount = HostStruct.MOUNT(h_mount); cbs.unmount = HostStruct.UNMOUNT(h_unmount); cbs.chdir = HostStruct.CHDIR(h_chdir)
        cbs.dir_open = HostStruct.DIROPEN(h_dir_open); cbs.dir_next = HostStruct.DIRNEXT(h_dir_next)
        cbs.save_devices = HostStruct.SAVEDEV(lambda c, a, b: hs["saved"].append((a, b)))
        def h_push(ctx, unit): hs["snap"] = (hs["cwd"], hs["cur"])
        def h_pop(ctx, unit, out):
            if not out: return 0
            hs["cwd"], hs["cur"] = hs["snap"]
            out[0] = ctypes.addressof(hs["cur"].d) if hs["cur"] else None; return 0
        cbs.push = HostStruct.PUSH(h_push); cbs.pop = HostStruct.POP(h_pop)
        cbs.create = HostStruct.CREATE(h_create); cbs.mkdir = HostStruct.MKDIR(h_mkdir); cbs.rmdir = HostStruct.MKDIR(h_rmdir); cbs.scratch = HostStruct.MKDIR(h_scratch)
        cbs.plain_open = HostStruct.HOPEN(h_popen); cbs.plain_read = HostStruct.HREAD(h_pread)
        cbs.plain_close = HostStruct.HCLOSE(lambda c, u: hs.update(plain=None))
        LIB.tdrive_set_host(io.v, ctypes.byref(cbs))
        io.attach(0, disk)
        if scan:
            usb = workdir / "usb.d64"
            subprocess.run(["c1541", "-format", "usbdisk,us", "d64", str(usb)], check=True, capture_output=True)
            usbd = Disk(usb.read_bytes())
            io.attach(1, usbd, present=True)
        else:
            io.attach(1, None, present=False)      # the USB drive is not present in the mock
        io.arm_scan()                              # the first IEC transaction triggers the bus scan, like on the TR+
        vv = VVec(io, struct.unpack_from("<H", pathlib.Path(vecprg).read_bytes(), 0)[0], VVec.C128 if c128 else VVec.C64) if agent else None
        mirror = []
        if c128:       # the mailbox in both RAM banks (the engine leaves bank 1 switched in while the agent sends a PEEK's data)
            bk = m.banks(); mirror = [bk["ram00"], bk["ram01"]]; m.screen_bank = bk["ram00"]
        def mw(a, data):
            for b in mirror or [0]: m.write(a, data, b)
        log = []
        last_devs = [None]
        fault = {"at": 0, "n": 0}               # fault injection: answer NOT_MINE to the Nth FLOAD_BLK / FLOAD_DMA of a run
        # DMA LOAD (VIO_FLOAD_DMA, docs/DESIGN.md 49) in the basic run: the CPU is stopped at the CMD checkpoint while the engine
        # answers, so a monitor write is what the TR+'s DMA does. The scan and variant runs keep the window path.
        # DMA SAVE and VERIFY (VIO_FSAVE_DMA, VIO_FVERIFY_OPEN, docs/DESIGN.md 51): a monitor read is the TR+'s DMA read.
        dma = {"on": scenario == "basic", "pending": [], "writes": [], "reads": []}
        if dma["on"]:
            def dma_write(addr, data):
                dma["pending"].append((addr, data)); dma["writes"].append((addr, len(data))); return True
            def dma_read(addr, n):                          # (an engine call reads before it writes: nothing pending can overlap)
                dma["reads"].append((addr, n)); return bytes(m.read(addr, n))
            io.set_dma(dma_write, read=dma_read)
        menu = {"asked": 0}

        def service(timeout, limit=None):
            """handle mailbox stops until quiet for `timeout` s (or `limit` s in total, for programs that never go quiet)"""
            deadline = time.time() + limit if limit else None
            while True:
                if deadline and time.time() > deadline: return
                try: typ, body = m.ev.get(timeout=timeout)
                except queue.Empty: return
                if typ == 0x62:  # stopped
                    regs = m.read(MBX, 6)
                    c, a, ln = regs[0], regs[1], regs[5]
                    if 1 <= c <= 19 and not menu.get("dead"):   # dead: the handler is gone, a stop for any other reason answers nothing
                        if c in (9, 11, 12, 19):                # commands that consume the window
                            io.win_write(bytes(m.read(WIN, WIN_SIZE)))
                        nm, d, st = io.call(c, a, ln, allow_scan=True)
                        for addr, data in dma["pending"]:      # DMA: into RAM before the answer token
                            m.write(addr, data)
                        dma["pending"].clear()
                        if c in (10, 17) and fault["at"]:
                            fault["n"] += 1
                            if fault["n"] == fault["at"]: nm = True
                        if c == 16: menu["asked"] += LIB.vio_take_menu(io.v)   # VIO_MENU: the Teensy would now reset into the TR menu
                        log.append((c, a, d, st, nm))
                        if c in (9, 10, 17, 19):                # commands that produce window data
                            m.write(WIN, io.win_read(WIN_SIZE))
                        m.write(DATA, [d]); m.write(ST, [st])
                        devs = (io.r(R_DEV0), io.r(R_DEV1))
                        if devs != last_devs[0]: m.write(DEV0, list(devs)); last_devs[0] = devs
                        m.write(STAT, [NOT_MINE if nm else io.stat])      # (nm may also come from fault injection)
                        m.write(CMD, [0])
                    elif c in (20, 21) and vv:                  # the agent: frame / data in, script out
                        io.win_write(bytes(m.read(WIN, WIN_SIZE)))
                        io.w(R_CMD, c)
                        assert vv.poll() == 1
                        log.append((c, a, 0, 0, False))
                        mw(WIN, io.win_read(WIN_SIZE))
                        devs = (io.r(R_DEV0), io.r(R_DEV1))
                        if devs != last_devs[0]: mw(DEV0, list(devs)); last_devs[0] = devs
                        mw(STAT, [io.r(3)])
                        mw(CMD, [0])
                    m.go()

        idle_at = (0xD0, 0x0A27) if c128 else (0xC6, 0xCC)
        def settle(limit=30.0, want=None):
            """serve the mailbox until the machine waits for keyboard input (READY. or a program's INPUT) with no key left to type: the
            keyboard buffer empty and the screen editor's cursor flag on ($C6/$CC; $D0/$0A27 on a C128: 0 only in the editor's input
            loop), seen twice 0.1 s apart; and `want` on the screen when given (a reset clears both bytes before the editor runs).
            At most `limit` s. Not for programs that wait in GETIN: they never look idle."""
            t_end = time.time() + limit; n = 0
            while time.time() < t_end:
                service(0.1, limit=0.5)
                idle = m.read(idle_at[0], 1, m.screen_bank)[0] == 0 and m.read(idle_at[1], 1, m.screen_bank)[0] == 0
                n = n + 1 if idle and (want is None or any(want in r for r in m.screen())) else 0
                if n >= 2: break
            service(0.05)                       # the reads stopped the CPU: let it go again
        def jump_settle(pc, want="READY.", limit=15.0):
            """jump to a reset / warm-start routine and settle; the screen is blanked first, so the READY. still on it does not count"""
            m.write(0x0400, [0x20] * 1000, m.screen_bank); m.jump(pc); settle(limit, want)
        service.settle = settle                 # for agent_tests / agent128_tests, which get `service`
        service.jump = jump_settle

        mw(MBX, [0] * 5)
        mw(MIO, [0x54, 0x52, 0x20, 0, 0, 0])    # the descriptor: "TR", TDrive KERNAL; the KERNAL's reset hook asks for the TR menu
        cp = m.req(0x12, struct.pack("<HHBBBB", CMD, CMD, 1, 1, 2, 0))  # store checkpoint on CMD
        cp_num = struct.unpack_from("<I", cp[2], 0)[0]
        time.sleep(0.5); service(1.0)       # boot

        ok = True
        def run(keys, expect=None, absent=None, limit=30.0):
            nonlocal ok
            m.keys(keys); settle(limit)
            scr = m.screen()
            hit = expect is None or any(expect in r for r in scr)
            if absent: hit = hit and not any(absent in r for r in scr)
            print(("PASS" if hit else "FAIL"), repr(keys), "| expect", expect)
            if not hit: ok = False; print("\n".join(scr))
        def check(label, cond):
            nonlocal ok
            print(("PASS" if cond else "FAIL"), label)
            ok = ok and cond
        def shift_run():
            """SHIFT+RUN/STOP ($83 in the keyboard buffer): LOAD"*",8,1 then RUN; "*" = TEST, the disk's first file (10 PRINT"HI")"""
            run('POKE43,1:POKE44,8:NEW:PRINTCHR$(147);\r')          # BASIC at $0801 again (the BIG2 save moved it)
            col = m.read(0x0286, 1)
            m.write(0x0277, [0x83]); m.write(0xC6, [1]); settle(want="HI")        # straight into the buffer (the monitor's key feed maps characters)
            scr = [r.rstrip() for r in m.screen()]
            i = next((k for k, r in enumerate(scr) if r == 'LOAD"*",8,1'), None)
            check("SHIFT+RUN: LOAD\"*\",8,1 typed, the first file loaded and RUN (screen %r)" % [r for r in scr if r][-8:],
                  i is not None and "SEARCHING FOR *" in scr[i:] and "RUN" in scr[i:] and "HI" in scr[i:])
            check("SHIFT+RUN: text colour ($0286) untouched", m.read(0x0286, 1) == col)

        if c128:
            good = agent128_tests(m, run, check, service, log, disk, big, workdir, pathlib.Path(vecprg).read_bytes(), real if scan else None,
                                  mirror)
            return 0 if good and ok else 1
        if agent:
            good = agent_tests(m, run, check, service, log, disk, big, workdir, pathlib.Path(vecprg).read_bytes(), real if scan else None)
            return 0 if good and ok else 1
        banner = " 64K RAM  38911 FREE  TDRIVE " + ("SD 9 USB11" if scan else "SD 8 NOUSB")
        check("banner: %r (the KERNAL probed the bus itself at power-on)" % banner, banner in m.screen())
        if scan:
            # the first transaction below is a LOAD: the Teensy answers "scan first", the KERNAL probes 8, 9, 10, 11 and reports the free ones
            run('LOAD"$",9\r', "SEARCHING FOR $")
            run('LIST\r', '0 "MOCKDISK')
            check("scan: SD drive is device 9 (8 is a real 1541), USB drive device 11 (10 is a real 1541): regs %r" % (bytes(m.read(DEV0, 2)),),
                  bytes(m.read(DEV0, 2)) == bytes([9, 11]))
            check("scan: the bus was probed (SCAN, then FREE for 9 and 11 only)",
                  [(e[0], e[1]) for e in log if e[0] in (14, 15)] == [(14, 0), (15, 9), (15, 11)])
            run('LOAD"$",11\r', "SEARCHING FOR $")
            run('LIST\r', '0 "USBDISK')
            n0 = len(log)
            run('LOAD"X",8\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")     # the real drive 8 answers (with a DOS error), not us
            run('LOAD"X",10\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")
            check("scan: nothing for 8 or 10 was handled by the mock", all(e[4] for e in log[n0:] if e[1] in (8, 10)))
            run('LOAD"X",12\r', "DEVICE NOT PRESENT")
            # how long does probing an empty number take with drives on the bus? (jiffies = 1/60 s; LISTEN + SECOND as the scan does it)
            # ST is 128, or 131 when the 1541s at 8 and 10 still held DATA after ATN and the KERNAL timed out as well ($03, seen in CI):
            # bit 7 is what bus_scan tests (BMI @empty)
            run('T=TI:POKE780,12:SYS65457:POKE780,111:SYS65427:PRINT"P=";PEEK(144);"T=";TI-T\r', "T= ")
            import re; probe = [(int(p), int(t)) for p, t in re.findall(r"P= (\d+) T= (\d+)", "".join(m.screen()))]
            check("scan: probing an empty number gives ST bit 7 (DEVICE NOT PRESENT): %s" % probe, bool(probe and probe[-1][0] & 0x80))
            check("scan: probing an empty number takes %s jiffies (< 4 = 66 ms)" % [t for _, t in probe], bool(probe and probe[-1][1] < 4))
            # --- TDCOPY: copy from the real 1541 (8) to the SD drive (9), then the other directions ---
            def tdcopy(sel, replace, expect, src="", dst=""):
                m.keys('RUN\r'); service(1.5); m.keys('F'); service(0.5)                # the menu: F = files
                m.keys(src + '\r'); service(0.5); m.keys(dst + '\r'); service(0.5)     # default units: 8 -> 9 (PEEK(56848) says the SD is 9)
                for _ in range(40):                       # the directory is read from the true-drive 1541
                    service(1.0, limit=3)
                    if any("COPY: A=ALL" in r for r in m.screen()): break
                for ch in sel: m.keys(ch); service(0.3)
                m.keys('\r'); service(0.5); m.keys('Y' if replace else 'N'); service(1.0)
                for _ in range(60):
                    service(1.0, limit=3)
                    if any("COPIED," in r for r in m.screen()): break
                scr = m.screen()
                check("tdcopy %r replace=%s: %s" % (sel, replace, expect), any(expect in " ".join(r.split()) for r in scr))
                if not ok: print("\n".join(scr))
                m.keys('\r'); service(1.0); m.keys('Q'); service(1.0)      # RETURN at the prompt: the menu; Q quits
            run('LOAD"TDCOPY",9\r', "READY.")
            tdcopy("A", False, "2 COPIED, 1 SKIPPED, 0 FAILED")           # TEST exists on the SD
            img = workdir / "after.d64"; img.write_bytes(disk.dump())
            for nm_ in ("rprg", "rseq"):
                f = workdir / (nm_ + ".out")
                subprocess.run(["c1541", "-attach", str(img), "-read", nm_ + (",s" if nm_ == "rseq" else ""), str(f)], capture_output=True)
                want = real[nm_]
                got = f.read_bytes() if f.exists() else b""
                check("tdcopy: %s copied byte for byte" % nm_, got == want)
                if got != want:
                    print("  got %d bytes, want %d, first difference at %s" % (len(got), len(want), next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), None)))
            tdcopy("3", True, "1 COPIED, 0 SKIPPED, 0 FAILED")            # replace the existing TEST
            tdcopy("1,2-3", False, "0 COPIED, 3 SKIPPED, 0 FAILED")       # a list and a range, all exist now
            img.write_bytes(disk.dump())
            subprocess.run(["c1541", "-attach", str(img), "-read", "test", str(workdir / "test.out")], capture_output=True)
            check("tdcopy: the replaced TEST is the real drive's", (workdir / "test.out").exists() and (workdir / "test.out").read_bytes() == real["test"])
            def usb_file(name):
                f = workdir / "usb.out"; f.unlink(missing_ok=True)
                img_ = workdir / "usb_after.d64"; img_.write_bytes(usbd.dump())
                subprocess.run(["c1541", "-attach", str(img_), "-read", name, str(f)], capture_output=True)
                return f.read_bytes() if f.exists() else b""
            # tdrive -> tdrive: SD (9) to USB (11); the SD listing is TEST BIG ... tdcopy RPRG RSEQ, so 1 = TEST and 2 = BIG
            tdcopy("1", False, "1 COPIED, 0 SKIPPED, 0 FAILED", "9", "11")
            check("tdcopy: SD -> USB, TEST byte for byte", usb_file("test") == real["test"])
            tdcopy("2", False, "1 COPIED, 0 SKIPPED, 0 FAILED", "9", "11")
            check("tdcopy: SD -> USB, BIG (6000 bytes) byte for byte", usb_file("big") == big)
            tdcopy("1-2", False, "0 COPIED, 2 SKIPPED, 0 FAILED", "9", "11")
            # tdrive -> real drive: SD (9) to the 1541 (8), BIG; the 1541 then lists RPRG RSEQ TEST BIG. Back to the SD with replace (8 -> 9)
            # proves the bytes the real drive stored, and 8 -> 11 puts RPRG on the USB image.
            tdcopy("2", False, "1 COPIED, 0 SKIPPED, 0 FAILED", "9", "8")
            tdcopy("2", False, "0 COPIED, 1 SKIPPED, 0 FAILED", "9", "8")        # the real drive answers 63
            tdcopy("4", True, "1 COPIED, 0 SKIPPED, 0 FAILED", "8", "9")
            sd_img = workdir / "sd_after.d64"; sd_img.write_bytes(disk.dump())
            (workdir / "big.out").unlink(missing_ok=True)
            subprocess.run(["c1541", "-attach", str(sd_img), "-read", "big", str(workdir / "big.out")], capture_output=True)
            check("tdcopy: BIG went SD -> 1541 -> SD byte for byte", (workdir / "big.out").exists() and (workdir / "big.out").read_bytes() == big)
            tdcopy("1", False, "1 COPIED, 0 SKIPPED, 0 FAILED", "8", "11")
            check("tdcopy: 1541 -> USB, RPRG byte for byte", usb_file("rprg") == real["rprg"])

            # --- TDCOPY D: whole disks, sector by sector, through the true-drive 1541 at 8 ---
            # Every byte to or from a tdrive unit stops VICE for this mock, so a whole disk would take ~10 minutes here: the test patches
            # TDCOPY to copy tracks 17-19 (both sides of a speed-zone change, and track 18 with the BAM); the tree's tools/c64/tdcopy-run.test.mjs copies all 683.
            from make_util import label
            m.write(label(workdir / "util", "tdcopy", "tfirst"), [17, 19])
            span = slice(16 * 21 * 256, (17 * 21 + 2 * 19) * 256)
            def until(text, secs):
                for _ in range(secs):
                    if any(text in r for r in m.screen()): return True
                    service(1.0, limit=1)
                return any(text in r for r in m.screen())
            def vdisk(label_, steps):
                t0 = time.time()
                m.keys('RUN\r'); service(1.5)
                for prompt, k in steps:
                    if not until(prompt, 120): print("  no %r on the screen" % prompt); print("\n".join(m.screen())); break
                    m.keys(k); service(0.5)
                until("PRESS A KEY", 900)
                scr = m.screen()
                print("  tdcopy disk %s: %.0f s from RUN (59 sectors)" % (label_, time.time() - t0))
                m.keys(' '); service(1.0); m.keys('Q'); service(1.0)
                return scr
            # the SD's mounted image (the mock disk) onto the real floppy, formatted first with its name and ID
            want = disk.dump()
            scr = vdisk("SD -> 1541", [(" Q ", 'D'), ("COPY FROM UNIT", '9\r'), ("COPY TO UNIT", '8\r'), ("(RETURN = THE MOUNTED ONE)", '\r'),
                                       ("WILL BE OVERWRITTEN", 'F')])
            check("tdcopy disk: SD image -> 1541 done without errors (row 1: %r)" % scr[1], "DONE, 0 READ ERRORS" in scr[1])
            floppy = (workdir / "real8.d64").read_bytes()
            check("tdcopy disk: tracks 17-19 of the 1541's disk are the SD image's", floppy[span] == want[span])
            check("tdcopy disk: the 1541 formatted with the image's name and ID", floppy[(17 * 21) * 256 + 0x90: (17 * 21) * 256 + 0xA4] == want[(17 * 21) * 256 + 0x90: (17 * 21) * 256 + 0xA4])
            # and back: the floppy into a new image on the USB unit
            scr = vdisk("1541 -> new USB image", [(" Q ", 'D'), ("COPY FROM UNIT", '8\r'), ("COPY TO UNIT", '11\r'), ("(RETURN = WRITE OVER", 'FROMREAL\r')])
            check("tdcopy disk: 1541 -> new USB image done without errors (row 1: %r)" % scr[1], "DONE, 0 READ ERRORS" in scr[1])
            made = hs["disks"].get(sdroot / "fromreal.d64")
            check("tdcopy disk: FROMREAL.D64 made, tracks 17-19 are the floppy's", made is not None and made.dump()[span] == floppy[span])
            return 0 if ok else 1

        if scenario == "variant":
            # the patch on another base ROM (make test-variants): the drive, a SAVE / LOAD round trip, and the reset hook
            run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '0 "MOCKDISK')
            run('NEW\r'); run('10 PRINT"VARIANT"\r'); run('SAVE"VARIANT",8\r', "SAVING VARIANT")
            run('NEW\r'); run('LOAD"VARIANT",8\r', "READY."); run('RUN\r', "VARIANT")
            n0 = len(log)
            run('VERIFY"VARIANT",8\r', "OK")       # no DMA host here: FVERIFY_OPEN is not mine, the stock byte-level VERIFY (docs/DESIGN.md 51)
            cs = [e for e in log[n0:]]
            check("VERIFY without DMA: the stock path (FVERIFY_OPEN not mine, then byte-level ACPTR)",
                  any(e[0] == 6 for e in cs) and any(e[0] == 19 and e[4] for e in cs))
            run('OPEN15,8,15,"S:VARIANT":CLOSE15\r')
            shift_run()
            n0 = len(log)
            run('SYS64738\r', "SYS64738", limit=2)                             # waits for the Teensy's reset: never idle
            check("SYS64738: VIO_MENU sent (calls %r)" % [e[0] for e in log[n0:]], [e[0] for e in log[n0:]] == [16] and menu["asked"] == 1)
            m.write(MIO, [0x10, 0x03])          # no descriptor (the menu's handler during a launch): the stock cold start
            jump_settle(0xFCE2)   # what a reset does; no `go` while VICE runs (it leaves the monitor stopping after every command)
            check("reset without the ID: the stock cold start, banner and READY.", banner in m.screen() and any("READY." in r for r in m.screen()))
            m.write(MIO, [0x54, 0x52])          # the TDrive handler again (the launch is over)
            run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '0 "MOCKDISK')      # the drive still answers after it
            return 0 if ok else 1

        # --- read side ---
        run('LOAD"$",8\r', "SEARCHING FOR $")
        check("scan: the first transaction made the KERNAL probe the (empty) bus and the SD drive keeps 8",
              [(e[0], e[1]) for e in log if e[0] in (14, 15)] == [(14, 0), (15, 8)] and bytes(m.read(DEV0, 2)) == bytes([8, 0]))
        run('LIST\r', '0 "MOCKDISK')
        run('LIST\r', '"BIG"')
        run('LOAD"$:T*",8\r', "SEARCHING FOR $:T*")
        run('LIST\r', '"TEST"')
        run('NEW\r')
        run('LOAD"TEST",8\r', "READY.")
        run('LIST\r', '10 PRINT"HI"')
        run('LOAD"NOPE",8\r', "FILE NOT FOUND")
        run('LOAD"X",11\r', "DEVICE NOT PRESENT")
        run('LOAD"X",9\r', "DEVICE NOT PRESENT")
        run('LOAD"BIG",8,1\r', "READY.")
        check("BIG (6000 bytes, multi-sector) loaded to $2000 intact", bytes(m.read(0x2000, len(big) - 2)) == big[2:])
        n_blk = sum(1 for e in log if e[0] in (10, 17))
        n_acptr = sum(1 for e in log if e[0] == 6)
        check("LOAD used the fast path (%d block calls, %d byte-level ACPTR calls in the whole run so far)" % (n_blk, n_acptr),
              n_blk >= (3 if dma["on"] else 24) and n_acptr == 0)
        if dma["on"]:
            big_parts = [w for w in dma["writes"] if 0x2000 <= w[0] < 0x2000 + len(big)]
            check("... BIG came in by DMA: %d parts of at most 2 KB, none below $0200 or in $D000-$DFFF" % len(big_parts),
                  len(big_parts) == 3 and all(n <= 2048 for _, n in big_parts)
                  and all(a == 0xAE or (a >= 0x200 and (a + n <= 0xD000 or a >= 0xE000)) for a, n in dma["writes"]))

        # --- names and the 128-byte window: 127 characters still go the fast way, 128 and more fall back to the byte-level open ---
        n0 = len(log)
        run('N$="":FORI=1TO127:N$=N$+"X":NEXT:LOAD N$,8\r', "FILE NOT FOUND")
        check("127-character name: fast open with the whole name in the window",
              any(e[0] == 9 for e in log[n0:]) and not any(e[0] == 5 for e in log[n0:]))
        n0 = len(log)
        run('N$="":FORI=1TO130:N$=N$+"X":NEXT:LOAD N$,8\r', "FILE NOT FOUND")
        check("130-character name: no fast open, the name goes byte by byte (CIOUT)",
              not any(e[0] == 9 for e in log[n0:]) and sum(1 for e in log[n0:] if e[0] == 5) >= 130)

        # --- regression: CIOUT must return the byte sent (CHROUT tail-jumps into it); numbers followed by more PRINT items broke BASIC ---
        run('NEW\r')
        run('OPEN2,8,2,"NUMTST,S,W"\r')
        run('PRINT#2,1;"A";2:PRINT#2,12;34\r', None, absent="SYNTAX")
        run('CLOSE2\r')
        run('OPEN15,8,15,"S:NUMTST":CLOSE15\r')

        # --- the shipped BASIC test program (TDSUITE), run for real inside VICE ---
        def on_screen(text):
            return any(" ".join(text.split()) in " ".join(r.split()) for r in m.screen())
        def prog(name, answers, expect, limit=600.0, dev=8):
            """run the program, typing each answer (RETURN added) when it waits for input; at most `limit` s for each"""
            run('NEW\r')
            run('LOAD"%s",%d\r' % (name.upper(), dev), "READY.")
            m.keys('RUN\r'); settle(limit)
            for a in answers:
                m.keys(a + '\r'); settle(limit)
            scr = m.screen()
            norm = [" ".join(r.split()) for r in scr]
            ok_ = all(any(" ".join(e.split()) in r for r in norm) for e in expect)
            print(("PASS" if ok_ else "FAIL"), "BASIC program", name, "| expect", expect)
            if not ok_:
                print("\n".join(scr))
            return ok_
        # --- fault injection: a bad answer in the middle of a LOAD must give an error, never silent corruption ---
        m.write(0x2000, bytes(6000))                                  # known contents to see whether anything was copied after the fault
        fault["at"], fault["n"] = 3, 0
        run('LOAD"BIG",8,1\r', "DEVICE NOT PRESENT")
        fault["at"] = 0
        run('LOAD"BIG",8,1\r', "READY.")                             # and the machine/drive recover cleanly
        check("LOAD works again after the injected fault", bytes(m.read(0x2000, len(big) - 2)) == big[2:])

        # --- SAVE a BASIC program, replace, collision ---
        run('NEW\r')
        run('10 PRINT"SAVED"\r')
        run('SAVE"SAVEME",8\r', "SAVING SAVEME")
        run('NEW\r')
        run('LOAD"SAVEME",8\r', "READY.")
        run('RUN\r', "SAVED")
        n0 = len(log)
        run('VERIFY"SAVEME",8\r', "OK")                           # with DMA: compared by the Teensy (FVERIFY_OPEN), else the stock byte-level path
        if dma["on"]:
            check("... VERIFY went the DMA way: FVERIFY_OPEN taken, parts as FLOAD_DMA with no window data, no byte-level ACPTR",
                  any(e[0] == 19 and not e[4] for e in log[n0:]) and all(e[2] == 0 for e in log[n0:] if e[0] == 17)
                  and not any(e[0] == 6 for e in log[n0:]))
        run('POKE 2049,0:POKE 2050,0\r')                           # corrupt the program in RAM
        run('VERIFY"SAVEME",8\r', "VERIFY  ERROR")
        run('NEW\r')
        run('10 PRINT"V2"\r')
        run('SAVE"SAVEME",8\r')                                  # exists: drive refuses (63)
        run('20 OPEN15,8,15:INPUT#15,A,B$:PRINT"ER=";A;B$:CLOSE15\r')
        run('RUN\r', "ER= 63 FILE EXISTS")
        run('SAVE"@0:SAVEME",8\r', "SAVING @0:SAVEME")
        run('NEW\r')
        run('LOAD"SAVEME",8\r', "READY.")
        run('LIST\r', 'PRINT"V2"')
        # no device number: 8, as on the SX-64 (stock: 1, the tape); "\x93" clears the screen so an earlier listing can't pass for this one
        run('NEW\r')
        run('\x93LOAD"SAVEME"\r', "SEARCHING FOR SAVEME", absent="PRESS PLAY")
        run('\x93LIST\r', 'PRINT"V2"')
        run('\x93VERIFY"SAVEME"\r', "OK", absent="PRESS PLAY")
        run('10 PRINT"V3"\r')
        run('\x93SAVE"@0:SAVEME"\r', "SAVING @0:SAVEME", absent="PRESS RECORD")
        run('NEW\r')
        run('\x93LOAD"SAVEME",8\r', "READY.")
        run('\x93LIST\r', 'PRINT"V3"')

        # --- sequential file round trip ---
        run('NEW\r')
        run('10 OPEN2,8,2,"DATA,S,W":PRINT#2,"HELLO":PRINT#2,"WORLD":CLOSE2\r')
        run('20 OPEN3,8,3,"DATA,S,R":INPUT#3,A$,B$:CLOSE3:PRINT"GOT:";A$;B$\r')
        run('RUN\r', "GOT:HELLOWORLD")

        # --- big SAVE from RAM (multi-sector), then scratch ---
        rnd = random.Random(9)
        ram = bytes(rnd.randrange(256) for _ in range(6000))
        m.write(0x2000, ram)
        run('NEW\r')
        r0 = len(dma["reads"])
        run('POKE43,0:POKE44,32:POKE45,112:POKE46,55:SAVE"BIG2",8\r', "SAVING BIG2")
        if dma["on"]:
            parts = [r for r in dma["reads"][r0:] if r[0] != 0xAC]
            check("... BIG2 went by DMA: %d reads of RAM, 6000 bytes in all, none outside $0200-$CFFF" % len(parts),
                  len(parts) == 3 and sum(n for _, n in parts) == 6000 and all(0x200 <= a and a + n <= 0xD000 for a, n in parts))
        run('VERIFY"BIG2",8,1\r', "OK")
        m.write(0x2000 + 5999, [ram[5999] ^ 0xFF])                 # the last byte differs
        run('\x93VERIFY"BIG2",8,1\r', "VERIFY  ERROR")
        run('POKE43,1:POKE44,8:NEW\r')                              # BASIC back at $0801: after a LOAD it relinks the program at 43/44
        m.write(0x2000, bytes(6000))
        run('\x93LOAD"BIG2",8,1\r', "READY.")
        check("BIG2 (6000 bytes saved from $2000) loads back intact", bytes(m.read(0x2000, 6000)) == ram)
        run('NEW\r')
        run('OPEN15,8,15,"S:SAVEME":CLOSE15\r')
        run('LOAD"SAVEME",8\r', "FILE NOT FOUND")

        # --- paths in LOAD names, UI, D71 / D81 images ---
        run('NEW\r')
        run('10 OPEN15,8,15,"UI":INPUT#15,A,B$:PRINT"UI=";A;B$:CLOSE15\r')
        run('RUN\r', "UI= 73 TRTDRIVE V1.0")
        run('NEW\r')
        run('OPEN15,8,15,"CD:/":CLOSE15\r')
        run('LOAD"$/MOCK.D64",8\r', "SEARCHING FOR $/MOCK.D64")      # lists the image (mounted only while it is listed)
        run('LIST\r', '0 "MOCKDISK')
        run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '"SD:/')     # nothing stayed selected
        run('LOAD"/MOCK.D64/TEST",8\r', "READY.")                       # a file through a path
        run('LIST\r', '10 PRINT"HI"')
        run('LOAD"BIG.D81",8\r', "FILE NOT FOUND")                      # with an image mounted a bare name is a file inside it
        run('OPEN15,8,15,"CD:_":CLOSE15\r')                                                # nothing mounted: now it is an image to mount,
        run('LOAD"BIG.D81",8\r', "READY.")                  # and its directory is the "file" (listed only, not mounted)
        run('LIST\r', '0 "BIGDISK')
        run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '"SD:/')
        run('LOAD"$==BIG.D81",8\r', "READY."); run('LIST\r', '0 "BIGDISK')     # $== selects it for good
        run('LOAD"HELLO",8\r', "READY."); run('LIST\r', '10 PRINT"HI"')  # load from the D81 (fast path through the 1581 layout)
        run('NEW\r'); run('10 PRINT"SAVED81"\r'); run('SAVE"S81",8\r', "SAVING S81")
        run('NEW\r'); run('LOAD"S81",8\r', "READY."); run('RUN\r', "SAVED81")
        run('LOAD"$/TWO.D71",8\r', "SEARCHING FOR $/TWO.D71"); run('LIST\r', '0 "TWODISK')
        run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '0 "BIGDISK')    # the D81 is still the selected one
        run('LOAD"$==TWO.D71",8\r', "READY."); run('LIST\r', '0 "TWODISK')
        run('LOAD"HELLO",8\r', "READY."); run('LIST\r', '10 PRINT"HI"')
        run('LOAD"$/",8\r', "SEARCHING FOR $/"); run('LIST\r', '"SD:/')               # a folder path: the host directory
        run('OPEN15,8,15,"CD:/MOCK.D64":CLOSE15\r')                                       # leave the card as the later tests expect
        run('NEW\r')
        shift_run()

        # --- TDSUITE: every section ("9" = run all) on the mock card (images made with N:, MD/RD, plain files, TDBAD.D64, CMD paths,
        #     the clean-up with S:/RD:) ---
        def quit_suite():
            """RETURN to TDSUITE's menu, 0 = quit: SYS 64738 asks for the TR menu; then the Teensy's reset (no ID: the stock cold start)"""
            n0 = len(log)
            m.keys('\r'); settle(); m.keys('0\r'); t_end = time.time() + 10
            while not menu["asked"] and time.time() < t_end: service(0.1, limit=0.5)   # waits for the reset after VIO_MENU: never idle
            service(0.2)
            check("tdsuite: 0 asks for the TR menu (calls %r)" % [e[0] for e in log[n0:]], 16 in [e[0] for e in log[n0:]] and menu["asked"] == 1)
            m.write(MIO, [0x10, 0x03]); jump_settle(0xFCE2)
            check("tdsuite: then the reset, banner and READY.", banner in m.screen() and any("READY." in r for r in m.screen()))
            m.write(MIO, [0x54, 0x52]); menu["asked"] = 0
            run('OPEN15,8,15,"CD:/MOCK.D64":CLOSE15\r')                       # the suite ends at the card root
            run('PRINT CHR$(147)\r')                                            # no banner left for the later SYS64738 check

        ok = prog("tdsuite", ["", "1", "", "6", "", "6"], ["CARD FILES: 20 PASSED, 0 FAILED"])  and ok   # 6 twice: T2/E.D64 left by the first
        quit_suite()
        ok = prog("tdsuite", ["", "9"], ["TOTAL 191 PASSED, 0 FAILED"])  and ok
        quit_suite()
        check("tdsuite: its clean-up left no TDSCRATCH folder", not (sdroot / "tdscratch").exists() and (sdroot / "tdplain.prg").exists())
        # the machine-code checks appended to TDSUITE (BUSTEST on the RAM mailbox, VAULTTEST, REUTEST with VICE's 512 KB REU; LOADTEST
        # is not run: its LDD000 overwrites the mock's mailbox at $C800), the soak, the status probe and the renumbering
        def step(keys, text, limit, label, enter=True, loops=False):
            """keys (RETURN added unless enter is False), then wait up to limit s until it waits for input again (loops: until text
            is on the screen, for the soak's GET loop) and check text"""
            m.keys(keys + ('\r' if enter else ''))
            if loops:
                t_end = time.time() + limit
                while time.time() < t_end and not on_screen(text): service(0.5, limit=2)
            else: settle(limit)
            good = on_screen(text); check("tdsuite: " + label, good)
            if not good: print("\n".join(m.screen()))
        ok = prog("tdsuite", [""], ["CHOICE"]) and ok
        step("11", "BUS STRESS: 1 PASSED, 0 FAILED", 240, "11 bus stress (BUSTEST), no wrong read")
        step("", "CHOICE", 10, "back to the menu")
        step("13", "RAM UNDER ROM: 1 PASSED, 0 FAILED", 120, "13 RAM under ROM (VAULTTEST)")
        step("", "CHOICE", 10, "back to the menu")
        step("14", "REU: 2 PASSED, 0 FAILED", 240, "14 REUTEST")
        check("tdsuite: ... it found 512 KB", on_screen("REU, 512 KB"))
        step("", "CHOICE", 10, "back to the menu")
        step("15", "PASS 3 ERRORS 0", 120, "15 soak, 3 loads without an error", loops=True)
        step(" ", "SOAK: 2 PASSED, 0 FAILED", 60, "any key ends the soak, clean", enter=False)
        step("", "CHOICE", 10, "back to the menu")
        step("16", "STATUS TEXT: 0 PASSED, 0 FAILED", 30, "16 status text")
        check("tdsuite: ... the raw replies in brackets (nothing mounted: 74)", on_screen("[74,DRIVE NOT READY,00,00]"))
        # renumber (U0> sent with PRINT#'s CR), the suite goes on with the new number; then back to 8
        step("", "CHOICE", 10, "back to the menu")
        step("17", "NEW DEVICE (8-30)", 10, "17 renumber asks for the number")
        step("10", "RENUMBER: 1 PASSED, 0 FAILED", 30, "device 10 answers after U0>")
        check("tdsuite: ... NEW DEVICE 10 ANSWERS: 0 OK", on_screen("NEW DEVICE 10 ANSWERS: 0 OK"))
        check("U0> reported the new number for persistence", hs["saved"] and hs["saved"][-1] == (10, 0))
        step("", "SUITE, DEVICE 10", 10, "the menu shows device 10")
        step("17", "NEW DEVICE (8-30)", 10, "17 renumber asks for the number")
        step("8", "NEW DEVICE 8 ANSWERS: 0 OK", 30, "device 8 answers again")
        check("... an explicit 8 is a fixed number now (saved as 8, not as 'automatic')", hs["saved"][-1] == (8, 0))
        quit_suite()
        check("tdsuite: the soak's TDSCRATCH is left (the clean-up removes it)", (sdroot / "tdscratch" / "vs64.d64").exists())
        run('OPEN15,8,15,"U0>"+CHR$(0):CLOSE15\r')                    # CHR$(0): back to automatic numbering
        check("U0>CHR$(0) saves 'automatic'", hs["saved"][-1] == (0, 0))
        run('LOAD"$",8\r', "SEARCHING FOR $")
        check("... and the drive still answers as 8", bytes(m.read(DEV0, 1)) == bytes([8]))
        run('NEW\r')

        # --- SYS64738 while the handler answers: the cold start asks for the TR menu (VIO_MENU) and waits for the Teensy's reset ---
        n0 = len(log)
        run('SYS64738\r', "SYS64738", limit=2)                                 # waits for the Teensy's reset: never idle
        check("SYS64738: VIO_MENU sent, nothing else (calls %r)" % [e[0] for e in log[n0:]], [e[0] for e in log[n0:]] == [16] and menu["asked"] == 1)
        check("SYS64738: the KERNAL waits for the reset (no banner, no READY.)", not any("38911" in r for r in m.screen()))
        # without the ID (the TR menu's handler during a launch, or no TDrive) the cold start is the stock one
        m.write(MIO, [0x10, 0x03])          # not "TR" (the menu's handler leaves $DF38 unanswered)
        jump_settle(0xFCE2)   # through the RESET vector's target, as a reset (not the monitor's reset command, nor a `go` while VICE runs: both leave it stopping after every command)
        check("reset without the ID: banner and READY. (calls %r)" % [e[0] for e in log[n0 + 1:]],
              banner in m.screen() and any("READY." in r for r in m.screen()) and menu["asked"] == 1)
        m.write(MIO, [0x54, 0x52])          # the TDrive handler again (the launch is over)
        run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '0 "MOCKDISK')      # the drive still answers after it
        run('NEW\r')

        # --- no TDrive handler (no ID: no TR, another Special IO, a KERNAL in a ROM socket): nothing written to the mailbox, the real
        #     bus at once (td_here), not after vcall's ~1 s time-out per call ---
        n0 = len(log)
        m.write(MIO, [0xDE, 0xDE]); m.write(MBX, [0x77, 0x55]); m.write(MBX + 5, [0x33])
        run('LOAD"X",8\r', "DEVICE NOT PRESENT")
        check("no ID: no mailbox command, CMD/ARG/LEN untouched (calls %r, %r)" % ([e[0] for e in log[n0:]], m.read(MBX, 6)),
              len(log) == n0 and m.read(MBX, 2) == b"\x77\x55" and m.read(MBX + 5, 1) == b"\x33")
        m.write(MIO, [0x54, 0x52]); m.write(MBX, [0, 0])
        run('LOAD"$",8\r', "SEARCHING FOR $"); run('LIST\r', '0 "MOCKDISK')      # and with the ID back, the drive again
        run('NEW\r')

        # --- handler absent (BUSY never clears): KERNAL must time out and use the real IEC code ---
        m.req(0x13, struct.pack("<I", cp_num))                  # delete the checkpoint: nobody answers any more
        menu["dead"] = True                                     # (every monitor stop used to answer CMD as well: the drive never went away)
        m.write(STAT, [0x80])
        run('\x93LOAD"X",8\r', "DEVICE NOT PRESENT", limit=60)
        run('\x93SAVE"X",8\r', "DEVICE NOT PRESENT", limit=60)    # same for the SAVE hook
        run('\x93OPEN1,8,15:PRINT"ST=";ST\r', "ST=", limit=60)
        run('\x93LOAD"X",8\r', "DEVICE NOT PRESENT", limit=60)
        menu["dead"] = False

        # --- the resulting disk must be a valid D64 that c1541 can read ---
        img = workdir / "after.d64"; img.write_bytes(disk.dump())
        def c(*a):
            return subprocess.run(["c1541", "-attach", str(img), *a], capture_output=True, text=True, encoding="latin1").stdout
        listing = c("-list").lower()
        check("c1541 lists SEQ file 'data' and 'big2', not scratched 'saveme'",
              '"data"' in listing and '"big2"' in listing and '"saveme"' not in listing)
        out = workdir / "big2.out"; c("-read", "big2", str(out))
        check("BIG2 (saved from RAM through the bus) read back by c1541 == RAM", out.exists() and out.read_bytes() == b"\x00\x20" + ram)
        before = disk.dump()[357 * 256 + 4: 357 * 256 + 0x90]
        c("-validate")
        check("BAM written by the drive equals what c1541 validate computes",
              img.read_bytes()[357 * 256 + 4: 357 * 256 + 0x90] == before)
        n_save = sum(1 for e in log if e[0] == 12)
        n_dma = sum(1 for e in log if e[0] == 18 and e[2] == 0 and not e[4])      # VIO_FSAVE_DMA parts (docs/DESIGN.md 51)
        check("SAVE used the fast path (%d block writes, %d DMA parts)" % (n_save, n_dma),
              n_save + n_dma >= (6 if dma["on"] else 24) and (n_dma >= 3) == dma["on"])
        print("mailbox calls:", len(log))
        return 0 if ok else 1
    finally:
        vice.terminate()
        shutil.rmtree(workdir, ignore_errors=True)

def agent_tests(m, run, check, service, log, disk, big, workdir, vec, real):
    """The plain-TeensyROM build on the stock KERNAL: the tree's tdagent.asm in GeoRAM, the logic in tdrive/tdrive_vec.c. `real` is set in
    agentscan (true-drive 1541s at 8 and 10)."""
    res = {"ok": True}
    def chk(label, cond):
        check(label, cond); res["ok"] = res["ok"] and bool(cond)
    def expect(keys, want=None, absent=None):
        n = len(log); run(keys, want, absent)
        scr = m.screen()
        good = (want is None or any(want in r for r in scr)) and not (absent and any(absent in r for r in scr))
        res["ok"] = res["ok"] and good
        return log[n:]
    def prog(name, dev, answers, want, limit=600.0):
        expect('NEW\r'); expect('LOAD"%s",%d\r' % (name.upper(), dev), "READY.")
        m.keys('RUN\r'); service.settle(limit)
        for a in answers:
            m.keys(a + '\r'); service.settle(limit)
        norm = [" ".join(r.split()) for r in m.screen()]
        good = all(any(" ".join(e.split()) in r for r in norm) for e in want)
        chk("BASIC program %s: %s" % (name, want), good)
        if not good: print("\n".join(m.screen()))
    def file_on(d, name):
        img = workdir / "vec_after.d64"; img.write_bytes(d.dump())
        out = workdir / "vec.out"; out.unlink(missing_ok=True)
        subprocess.run(["c1541", "-attach", str(img), "-read", name, str(out)], capture_output=True)
        return out.read_bytes() if out.exists() else b""

    D = 9 if real else 8                               # the SD unit after the scan
    start = struct.unpack_from("<H", vec, 0)[0]
    sys_at = start + 12                                # the agent's INSTALL entry (VV_OFS_ENTRIES)
    expect('LOAD"$",%d\r' % D, "DEVICE NOT PRESENT")
    chk("not installed: the stock KERNAL, nothing reached the mailbox", not log)
    expect('SYS%d\r' % sys_at, "READY.")
    v_load = bytes(m.read(0x0330, 2))
    chk("SYS: ILOAD points into the agent ($%04X)" % struct.unpack("<H", v_load)[0],
        start <= struct.unpack("<H", v_load)[0] < start + len(vec) - 2)
    expect('SYS%d\r' % sys_at, "READY.")               # twice: must not save its own handlers as the "old" vectors (an endless loop)
    expect('LOAD"$",%d\r' % D, "SEARCHING FOR $")
    expect('LIST\r', '0 "MOCKDISK')
    want_devs = bytes([9, 11]) if real else bytes([8, 0])
    chk("the first OPEN/LOAD/SAVE ran the bus scan: DEV0/DEV1 %r" % bytes(m.read(0xC800 + 6, 2)), bytes(m.read(0xC800 + 6, 2)) == want_devs)

    if real:
        # both error channels in one line: the real 1541 through the chained stock code, ours through the mailbox
        expect('NEW\r')
        expect('10 OPEN1,8,15:INPUT#1,A,B$:CLOSE1:OPEN2,9,15,"UI":INPUT#2,C,D$:CLOSE2\r')
        expect('20 PRINT A;B$;"/";C;D$\r')
        expect('RUN\r', "CBM DOS V2.6 1541/ 73 TRTDRIVE")
        expect('LOAD"X",8\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")
        expect('LOAD"X",10\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")
        expect('LOAD"X",12\r', "DEVICE NOT PRESENT")
        expect('NEW\r')
        m.keys('\x93LOAD"RPRG",8,1\r')                      # the stock load from the true drive sends nothing to the mailbox:
        service.settle(60, want="READY.")                   # its READY. on a cleared screen
        chk("RPRG (5000 bytes) from the real 1541 through the chained stock LOAD", bytes(m.read(0x4000, 5000)) == real["rprg"][2:])
        expect('LOAD"$",11\r', "SEARCHING FOR $")
        expect('LIST\r', '0 "USBDISK')
        # byte-by-byte copies through BASIC: real -> ours, ours -> real, real -> ours (CHKIN / CHKOUT alternating between the two)
        def copy(src, sname, dst, dname):
            expect('NEW\r')
            expect('10 OPEN2,%d,2,"%s,S,R":OPEN3,%d,3,"%s,S,W"\r' % (src, sname, dst, dname))
            expect('20 GET#2,A$:S=ST:IFA$=""THENA$=CHR$(0)\r')
            expect('30 PRINT#3,A$;:IFS=0THEN20\r')
            expect('40 CLOSE2:CLOSE3:PRINT"COPIED";S\r')
            n = len(log)
            m.keys('RUN\r')
            service.settle(60, want="COPIED")
            good = any("COPIED 64" in r for r in m.screen())
            chk("BASIC copy %s,%d -> %s,%d ends at EOI" % (sname, src, dname, dst), good)
            if not good:      # what the C64 shows and the mailbox calls of the run (cmd, arg, data, st, not-mine)
                print("\n".join(m.screen()))
                print("mailbox calls of the copy (%d):" % (len(log) - n), log[n:n + 60], "...", log[-20:])
        copy(8, "RSML", 9, "CP")
        chk("real -> ours: CP == RSML byte for byte", file_on(disk, "cp,s") == real["rsml"])
        copy(9, "CP", 10, "BACK")
        copy(10, "BACK", 9, "CP2")
        chk("ours -> real -> ours: CP2 == RSML byte for byte", file_on(disk, "cp2,s") == real["rsml"])

    # --- LOAD / VERIFY / SAVE ---
    expect('NEW\r')
    expect('LOAD"TEST",%d\r' % D, "READY.")
    expect('LIST\r', '10 PRINT"HI"')
    expect('LOAD"NOPE",%d\r' % D, "FILE NOT FOUND")
    n0 = len(log)
    expect('LOAD"BIG",%d,1\r' % D, "READY.")
    chk("BIG (6000 bytes) loaded to $2000 intact", bytes(m.read(0x2000, len(big) - 2)) == big[2:])
    chk("LOAD in %d agent round trips (118-byte POKEs)" % len(log[n0:]), len(log[n0:]) < 80)
    expect('VERIFY"BIG",%d,1\r' % D, "OK")
    m.write(0x2000 + 3000, [m.read(0x2000 + 3000, 1)[0] ^ 0xFF])
    expect('VERIFY"BIG",%d,1\r' % D, "VERIFY  ERROR")
    expect('N$="":FORI=1TO127:N$=N$+"X":NEXT:LOAD N$,%d\r' % D, "FILE NOT FOUND")
    expect('N$="":FORI=1TO130:N$=N$+"X":NEXT:LOAD N$,%d\r' % D, "FILE NOT FOUND")   # names of any length: PEEKed in pieces
    expect('NEW\r')
    expect('OPEN2,%d,2,"NUMTST,S,W"\r' % D)
    expect('PRINT#2,1;"A";2:PRINT#2,12;34\r', None, absent="SYNTAX")     # CHROUT returns the byte sent
    expect('CLOSE2\r')
    expect('OPEN15,%d,15,"S:NUMTST":CLOSE15\r' % D)
    expect('NEW\r'); expect('10 PRINT"SAVED"\r')
    new = expect('SAVE"SAVEME",%d\r' % D, "SAVING SAVEME")
    chk("SAVE in %d agent round trips" % len(new), len(new) < 20)
    expect('NEW\r'); expect('LOAD"SAVEME",%d\r' % D, "READY."); expect('RUN\r', "SAVED")
    expect('VERIFY"SAVEME",%d\r' % D, "OK")
    expect('NEW\r'); expect('10 PRINT"V2"\r')
    expect('SAVE"SAVEME",%d\r' % D)
    expect('20 OPEN15,%d,15:INPUT#15,A,B$:PRINT"ER=";A;B$:CLOSE15\r' % D)
    expect('RUN\r', "ER= 63 FILE EXISTS")
    expect('SAVE"@0:SAVEME",%d\r' % D, "SAVING @0:SAVEME")
    expect('NEW\r'); expect('LOAD"SAVEME",%d\r' % D, "READY."); expect('LIST\r', 'PRINT"V2"')
    expect('NEW\r')
    expect('10 OPEN2,%d,2,"DATA,S,W":PRINT#2,"HELLO":PRINT#2,"WORLD":CLOSE2\r' % D)
    expect('20 OPEN3,%d,3,"DATA,S,R":INPUT#3,A$,B$:CLOSE3:PRINT"GOT:";A$;B$\r' % D)
    expect('RUN\r', "GOT:HELLOWORLD")
    expect('NEW\r')

    if not real:
        # TDSUITE on device 8: setup (CD, MD, N: of three images) and the D64 section (SEQ, DOS commands, B-/U1/U2, REL, C:, V)
        prog("tdsuite", 8, ["", "1", "", "2"], ["D64 IMAGE: 44 PASSED, 0 FAILED"])   # (the menu cleared setup's line)
        service.jump(0xFE66)          # leave its INPUT: RUN/STOP+RESTORE (tested on its own below); NEW closes the files
        expect('NEW\r')
        expect('OPEN15,8,15,"CD:/MOCK.D64":CLOSE15\r')
        expect('NEW\r')

    # --- RUN/STOP+RESTORE: the NMI routine's RESTOR / IOINIT / CINT / BASIC warm start ($FE66). IMAIN survives and hooks again ---
    service.jump(0xFE66)
    chk("RUN/STOP+RESTORE: READY. and ILOAD is ours again (%r)" % bytes(m.read(0x0330, 2)),
        any("READY." in r for r in m.screen()) and bytes(m.read(0x0330, 2)) == v_load)
    expect('LOAD"$",%d\r' % D, "SEARCHING FOR $")
    expect('LIST\r', '0 "MOCKDISK')
    # --- a reset ($FCE2): INITV resets IMAIN too, so the drives are gone until SYS ---
    service.jump(0xFCE2)
    chk("reset: READY., the stock vectors", any("READY." in r for r in m.screen()) and bytes(m.read(0x0330, 2)) != v_load)
    n0 = len(log)
    expect('LOAD"$",%d\r' % D, "DEVICE NOT PRESENT")
    chk("reset: nothing reached the mailbox", len(log) == n0)
    expect('SYS%d\r' % sys_at, "READY.")
    expect('LOAD"$",%d\r' % D, "SEARCHING FOR $")
    expect('LIST\r', '0 "MOCKDISK')

    # (no dead-mailbox test: the agent has no time-out, since while its code is visible the handler serving it runs; DESIGN.md 53)
    if not res["ok"]: print("\n".join(m.screen()))
    print("mailbox calls:", len(log))
    return res["ok"]


def agent128_tests(m, run, check, service, log, disk, big, workdir, vec, real, mirror):
    """The agent on a C128 in 128 mode (docs/DESIGN.md 56): x128's own KERNAL and BASIC 7.0, the agent in GeoRAM, the engine in its
    C128 profile. BASIC 7's disk statements (DIRECTORY, DLOAD, DSAVE, DVERIFY, BLOAD/BSAVE in bank 1, DOPEN/DCLOSE, DS$, SCRATCH,
    RENAME, COPY, COLLECT, BOOT) all go through the KERNAL's vectors or not: this finds out. `real`: a true-drive 1541 at 8."""
    res = {"ok": True}
    ram0, ram1 = mirror
    def chk(label, cond):
        check(label, cond); res["ok"] = res["ok"] and bool(cond)
    def expect(keys, want=None, absent=None, limit=30.0):
        n = len(log); m.keys(keys); service.settle(limit)
        scr = m.screen()
        good = (want is None or any(want in r for r in scr)) and not (absent and any(absent in r for r in scr))
        print(("PASS" if good else "FAIL"), repr(keys), "| expect", want)
        if not good: print("\n".join(scr))
        res["ok"] = res["ok"] and good
        return log[n:]
    def typed(lines):                     # a program typed in line by line (the keyboard buffer is 10 keys: feed one line at a time)
        expect('NEW\r')
        for ln in lines: expect(ln + '\r')
    def file_on(d, name):
        img = workdir / "vec_after.d64"; img.write_bytes(d.dump())
        out = workdir / "vec.out"; out.unlink(missing_ok=True)
        subprocess.run(["c1541", "-attach", str(img), "-read", name, str(out)], capture_output=True)
        return out.read_bytes() if out.exists() else b""

    service.settle(10, want="READY.")      # x128's cold start
    D = 9 if real else 8
    start = struct.unpack_from("<H", vec, 0)[0]
    sys_at = start + 12
    expect('LOAD"$",%d\r' % D, "DEVICE NOT PRESENT")
    chk("not installed: BASIC 7's own KERNAL, nothing reached the mailbox", not log)
    expect('SYS%d,165\r' % sys_at, "READY.")                         # A = $A5: as the boot ROM's loader, against the ROM's tables
    scr = m.screen()
    line = " ALL RIGHTS RESERVED  TDRIVE " + ("SD 9 USB10" if real else "SD 8 NOUSB")
    chk("the start-up message's last line: %r (docs/DESIGN.md 59)" % scr[4], scr[4] == line)
    at = next((i for i, r in enumerate(scr) if r.startswith("SYS")), -1)
    chk("the cursor put back: READY. where BASIC 7 prints it after any SYS (a blank line, then READY.), rows 5-6 untouched",
        0 <= at < 23 and scr[at + 1:at + 3] == ["", "READY."] and scr[5:7] == ["", "READY."])
    v_load = bytes(m.read(0x0330, 2, ram0))
    chk("launch INSTALL (A=$A5, the C128 ROM's RESTOR and BASIC 7 tables): ILOAD points into the agent ($%04X)" % struct.unpack("<H", v_load)[0],
        start <= struct.unpack("<H", v_load)[0] < start + len(vec) - 2)
    expect('SYS%d\r' % sys_at, "READY.")
    expect('DIRECTORY U%d\r' % D, '0 "MOCKDISK')
    want_devs = bytes([9, 10]) if real else bytes([8, 0])            # scan: the 1541 holds 8, the SD unit takes 9, the USB stick 10
    chk("the launch INSTALL ran the bus scan: DEV0/DEV1 %r" % bytes(m.read(DEV0, 2, ram0)), bytes(m.read(DEV0, 2, ram0)) == want_devs)
    expect('LOAD"$",%d\r' % D, "SEARCHING FOR $")
    expect('LIST\r', '0 "MOCKDISK')

    if real:
        typed(['10 OPEN1,8,15:INPUT#1,A,B$:CLOSE1:OPEN2,9,15,"UI":INPUT#2,C,D$:CLOSE2', '20 PRINT A;B$;"/";C;D$'])
        expect('RUN\r', "CBM DOS V2.6 1541/ 73 TRTDRIVE")
        expect('LOAD"X",8\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")
        expect('LOAD"X",10\r', "FILE NOT FOUND", absent="DEVICE NOT PRESENT")   # the USB unit
        expect('LOAD"X",11\r', "DEVICE NOT PRESENT")
        expect('NEW\r')
        m.keys('\x93BLOAD"RPRG",U8,B0,P16384\r')
        service.settle(60, want="READY.")
        chk("RPRG (5000 bytes) from the real 1541 through the chained stock LOAD", bytes(m.read(0x4000, 5000, ram0)) == real["rprg"][2:])
        def copy(src, sname, dst, dname):
            typed(['10 OPEN2,%d,2,"%s,S,R":OPEN3,%d,3,"%s,S,W"' % (src, sname, dst, dname),
                   '20 GET#2,A$:S=ST:IFA$=""THENA$=CHR$(0)', '30 PRINT#3,A$;:IFS=0THEN20', '40 CLOSE2:CLOSE3:PRINT"COPIED";S'])
            m.keys('\x93RUN\r')                       # a clear screen: the last copy's COPIED must not count
            service.settle(60, want="COPIED")
            chk("BASIC copy %s,%d -> %s,%d ends at EOI" % (sname, src, dname, dst), any("COPIED 64" in r for r in m.screen()))
        copy(8, "RSML", 9, "CP")
        chk("real -> ours: CP == RSML", file_on(disk, "cp,s") == real["rsml"])
        copy(9, "CP", 8, "BACK")
        copy(8, "BACK", 9, "CP2")
        chk("ours -> real -> ours: CP2 == RSML", file_on(disk, "cp2,s") == real["rsml"])

    # --- LOAD / VERIFY: bank 0, the C128's own messages ---
    expect('NEW\r')
    expect('DLOAD"TEST",U%d\r' % D, "LOADING")
    expect('LIST\r', '10 PRINT"HI"')
    expect('RUN\r', 'HI')
    expect('LOAD"NOPE",%d\r' % D, "FILE NOT FOUND")
    expect('PRINT DS;DS$\r', "62 62,FILE NOT FOUND,00,00")
    n0 = len(log)
    expect('LOAD"BIG",%d,1\r' % D, "READY.")
    chk("BIG (6000 bytes) loaded to $2000 in bank 0 intact", bytes(m.read(0x2000, len(big) - 2, ram0)) == big[2:])
    chk("LOAD in %d agent round trips" % len(log[n0:]), len(log[n0:]) < 90)
    expect('VERIFY"BIG",%d,1\r' % D, "OK")
    m.write(0x2000 + 3000, [m.read(0x2000 + 3000, 1, ram0)[0] ^ 0xFF], ram0)
    expect('VERIFY"BIG",%d,1\r' % D, "VERIFY ERROR")
    # --- bank 1: BLOAD / BSAVE, names in string variables (BASIC 7 keeps strings in bank 1) ---
    expect('NEW\r')
    n0 = len(log)
    expect('N$="BIG":BLOAD(N$),U%d,B1,P16384\r' % D, "READY.")
    chk("BLOAD into bank 1 at $4000: 6000 bytes intact", bytes(m.read(0x4000, len(big) - 2, ram1)) == big[2:])
    chk("BLOAD into bank 1 in %d round trips (108-byte POKEs between two $FF00 POKEs)" % len(log[n0:]), len(log[n0:]) < 100)
    chk("bank 0 at $4000 left alone (BASIC 7's ROM there in the system bank)", bytes(m.read(0x4000, 64, ram0)) != big[2:66])
    expect('BSAVE"B1COPY",U%d,B1,P16384 TO P22000\r' % D, "READY.")
    chk("BSAVE from bank 1: the file is the bytes there", file_on(disk, "b1copy") == b"\x00\x40" + big[2:2 + 22000 - 16384])
    expect('NEW\r')
    expect('N$="":FORI=1TO130:N$=N$+"X":NEXT:LOAD N$,%d\r' % D, "FILE NOT FOUND")   # a long name from bank 1, PEEKed in pieces
    # --- DSAVE / DVERIFY / DOPEN / DCLOSE / DS$ ---
    typed(['10 PRINT"SAVED"'])
    new = expect('DSAVE"SAVEME",U%d\r' % D, "SAVING")
    chk("DSAVE in %d agent round trips" % len(new), len(new) < 25)
    expect('DVERIFY"SAVEME",U%d\r' % D, "OK")
    expect('NEW\r'); expect('DLOAD"SAVEME",U%d\r' % D, "READY."); expect('RUN\r', "SAVED")
    expect('DSAVE"SAVEME",U%d\r' % D)
    expect('PRINT DS$\r', "63,FILE EXISTS")
    expect('DSAVE"@SAVEME",U%d\r' % D)
    expect('PRINT DS$\r', "00, OK,00,00")
    typed(['10 DOPEN#2,"DATA",U%d,W:PRINT#2,"HELLO":PRINT#2,"WORLD":DCLOSE#2' % D,
           '20 DOPEN#3,"DATA",U%d:INPUT#3,A$,B$:DCLOSE#3:PRINT"GOT:";A$;B$' % D])
    expect('RUN\r', "GOT:HELLOWORLD")
    chk("DOPEN/PRINT#/DCLOSE wrote a SEQ file", file_on(disk, "data,s") == b"HELLO\rWORLD\r")
    typed(['10 APPEND#4,"DATA",U%d:PRINT#4,"MORE":DCLOSE#4:PRINT DS' % D])
    expect('RUN\r', " 0")
    data = b"HELLO\rWORLD\rMORE\r"
    chk("APPEND# added to it (,A)", file_on(disk, "data,s") == data)
    typed(['10 OPEN2,%d,2,"NUMTST,S,W":PRINT#2,1;"A";2:PRINT#2,12;34:CLOSE2:PRINT"DONE"' % D])
    expect('RUN\r', "DONE", absent="SYNTAX")
    # --- the DOS statements (through the command channel) ---
    typed(['10 COPY"DATA" TO "DATA2",U%d:PRINT DS' % D, '20 RENAME"DATA2" TO "DATA3",U%d:PRINT DS' % D,
           '30 CONCAT"DATA" TO "DATA3",U%d:PRINT DS' % D, '40 SCRATCH"NUMTST",U%d:PRINT DS' % D, '50 PRINT"DOSDONE"'])
    expect('RUN\r', "DOSDONE")
    chk("COPY, RENAME, CONCAT, SCRATCH (BASIC 7 sends 0: on every name): DATA3 = DATA twice, NUMTST gone",
        file_on(disk, "data3,s") == data * 2 and file_on(disk, "numtst,s") == b"")
    expect('COLLECT U%d\r' % D, "READY.")
    expect('PRINT DS$\r', "00, OK")
    expect('CATALOG U%d\r' % D, '"DATA3"')
    # --- FAST (2 MHz): VICE only; on hardware the IO timing at 2 MHz is the open question (DESIGN.md 56) ---
    expect('FAST:DIRECTORY U%d:SLOW\r' % D, '0 "MOCKDISK')
    # --- BOOT: the KERNAL's boot call reads 1/0 through the drive and runs its code ---
    m.write(0x0C00, [0], ram0)
    expect('BOOT U%d\r' % D, "BOOTING TDBOOT")
    chk("BOOT ran the boot sector's code ($0C00 = $5A)", m.read(0x0C00, 1, ram0) == b"\x5a")
    expect('NEW\r')

    # --- RUN/STOP+RESTORE: the NMI routine's STOP path ($FA53: RESTOR, IOINIT, CINT, JMP ($0A00)) in the system bank, as its
    #     trampoline at $FF05 leaves it. RESTOR leaves $0A00, ours, alone: hooked again on the way to BASIC 7's warm start ---
    m.write(0xFF00, [0]); service.jump(0xFA53)
    chk("RUN/STOP+RESTORE: READY. and ILOAD is ours again (%r)" % bytes(m.read(0x0330, 2, ram0)),
        any("READY." in r for r in m.screen()) and bytes(m.read(0x0330, 2, ram0)) == v_load)
    expect('DIRECTORY U%d\r' % D, '0 "MOCKDISK')
    # --- a reset (the KERNAL's reset routine; VICE's own reset command leaves its monitor stopping on every request): BASIC 7's cold
    #     start sets $0A00 back to its warm start, so the drives are gone until SYS ---
    service.jump(0xE000, "BYTES FREE")
    chk("reset: READY., the stock vectors, $0A00 = BASIC 7's warm start (%r)" % bytes(m.read(0x0A00, 2, ram0)),
        any("READY." in r for r in m.screen()) and bytes(m.read(0x0330, 2, ram0)) != v_load and bytes(m.read(0x0A00, 2, ram0)) == b"\x03\x40")
    n0 = len(log)
    expect('LOAD"$",%d\r' % D, "DEVICE NOT PRESENT")
    chk("reset: nothing reached the mailbox", len(log) == n0)
    expect('SYS%d\r' % sys_at, "READY.")
    expect('DIRECTORY U%d\r' % D, '0 "MOCKDISK')
    # --- HEADER (N:, in a program: no ARE YOU SURE?) last, as it empties the image ---
    typed(['10 HEADER"FRESH",I01,U%d:PRINT"HD";DS' % D])
    expect('RUN\r', "HD 0")
    expect('DIRECTORY U%d\r' % D, '0 "FRESH           " 01')

    if not res["ok"]: print("\n".join(m.screen()))
    print("mailbox calls:", len(log))
    return res["ok"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "basic", sys.argv[3] if len(sys.argv) > 3 else None))
