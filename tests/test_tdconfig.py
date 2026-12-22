#!/usr/bin/env python3
"""TDrive Config.prg (Source/C64/TDriveConfig/tdconfig.asm, machine code) run in py65 (tests/c64_sim.py answers its KERNAL calls) against a model of the drive.

The model follows tdrive/tdrive.c and IOH_TDrive.c: "!CONFIG[,W]" / "!STATE" host text files, "$path" listings by path (they do not change
what is mounted), "CD:" with paths, the error channel, and the rule that closing channel 15 closes every channel of the unit. The real channel
code is tested in tests/fw_host; this tests the program's logic, screen layout and keystrokes."""
import pathlib, re, sys, tempfile, unittest

try:
    import py65  # noqa: F401
except ImportError:
    print("SKIP py65 not installed (pip install py65): TDrive Config not run"); sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests")); sys.path.insert(0, str(ROOT / "tools"))
from c64_sim import C64
import make_util

with tempfile.TemporaryDirectory() as _t:
    PRG = make_util.build_config(_t).read_bytes()


class DriveError(Exception): pass
UP, DOWN, RET, DEL, LEFTARROW = 145, 17, 13, 20, 95
IMG = b"d64"


class Chan:
    def __init__(self, kind, dev, data=b"", name=""):
        self.kind, self.dev, self.data, self.pos, self.name, self.out = kind, dev, data, 0, name, b""


class Unit:
    def __init__(self, title, files):
        self.title, self.files = title, dict(files)       # files: lower-case absolute path -> bytes, or None for a folder
        self.mounted = None
        self.cwd = ""
        self.status = "00, OK,00,00"


class FakeDrive:
    def __init__(self, sd, usb=None):
        self.units = {8: Unit("SD", sd)}
        if usb is not None: self.units[9] = Unit("USB", usb)
        self.chans, self.st = {}, 0
        self.log = []
        self.colours = None             # the TR menu's colour references for the third "!STATE" line (None: a firmware without it)

    # ---- host side helpers ----
    def unit(self, dev): return self.units[dev]

    def children(self, u, folder):
        folder = folder.rstrip("/")
        out = []
        for p, v in sorted(u.files.items()):
            par, _, name = p.rpartition("/")
            if par == folder and name and not name.startswith("."): out.append((name, v))
        return out

    @staticmethod
    def bas_line(blocks, text):
        return bytes([0x01, 0x04, blocks & 255, blocks >> 8]) + text + b"\0"

    def listing(self, u, folder):
        out = bytes([1, 4])
        out += self.bas_line(0, b"\x12\"" + (u.title + ":" + (folder or "/")).upper().encode().ljust(16)[:16] + b"\" 08 2A")
        for name, v in self.children(u, folder):
            n = name.upper()
            if len(n) > 16: continue
            kind = "DIR" if v is None else (n[-3:] if n[-4:-3] == "." and n[-3:] in ("D64", "D71", "D81") else "PRG")
            blocks = 0 if v is None else (len(v) + 253) // 254
            out += self.bas_line(blocks, b" " * (3 if blocks < 10 else 2 if blocks < 100 else 1 if blocks < 1000 else 0) + b'"' + n.encode() + b'"' + b" " * (16 - len(n)) + b" " + kind.encode() + b" ")
        out += self.bas_line(0, b"BLOCKS FREE.             ")
        return out + b"\0\0"

    def set_status(self, u, code, msg=""):
        u.status = "%02d,%s,00,00" % (code, " " + msg if msg else " OK")

    def command(self, dev, text):
        u = self.unit(dev)
        t = text.strip("\r")
        self.log.append((dev, t))
        if t.upper().startswith("CD:"):
            arg = t[3:]
            if arg in ("/",): u.mounted = None; u.cwd = ""; self.set_status(u, 0); return
            if arg == "_":
                if u.mounted: u.mounted = None
                elif u.cwd: u.cwd = u.cwd.rpartition("/")[0]
                self.set_status(u, 0); return
            p = arg.lower()
            if p in u.files:
                if u.files[p] is None: u.mounted = None; u.cwd = p
                else: u.mounted = p; u.cwd = p.rpartition("/")[0]
                self.set_status(u, 0)
            else: self.set_status(u, 62, "FILE NOT FOUND")
            return
        self.set_status(u, 31, "SYNTAX ERROR")

    # ---- the interpreter's I/O interface ----
    def open(self, lf, dev, sa, name):
        if dev not in self.units: raise DriveError("device not present %d" % dev)
        if lf in self.chans: raise DriveError("FILE OPEN lf=%d" % lf)
        u = self.unit(dev)
        if sa == 15:
            self.chans[lf] = Chan("cmd", dev)
            if name: self.command(dev, name)
            return
        if any(c.dev == dev and c.name == str(sa) for c in self.chans.values()): raise DriveError("secondary %d busy on %d" % (sa, dev))
        if name.startswith("$"):
            spec = name[1:].lower()
            if "/" in spec:
                folder = spec.rstrip("/") if spec != "/" else ""
                if folder and folder not in u.files: self.set_status(u, 62, "FILE NOT FOUND"); self.chans[lf] = Chan("none", dev, name=str(sa)); return
                self.chans[lf] = Chan("r", dev, self.listing(u, folder), str(sa))
            else:
                self.chans[lf] = Chan("r", dev, self.listing(u, u.cwd), str(sa))
            self.set_status(u, 0)
            return
        if name.startswith("!"):
            base, _, flag = name.partition(",")
            if base == "!STATE":
                if flag.upper() == "W": self.set_status(u, 26, "WRITE PROTECT ON"); self.chans[lf] = Chan("none", dev, name=str(sa)); return
                path = (u.mounted or "").upper()
                text = path + "\r" + (u.cwd.upper() or "/") + "\r" + ("" if self.colours is None else self.colours + "\r")
                self.chans[lf] = Chan("r", dev, text.encode(), str(sa)); self.set_status(u, 0); return
            if base == "!CONFIG":
                if flag.upper() == "W":
                    self.chans[lf] = Chan("w", dev, name=str(sa)); self.chans[lf].target = "/tdrive-config.txt"
                    u.files["/tdrive-config.txt"] = b""; self.set_status(u, 0); return
                data = u.files.get("/tdrive-config.txt")
                if data is None: self.set_status(u, 62, "FILE NOT FOUND"); self.chans[lf] = Chan("none", dev, name=str(sa)); return
                text = data.decode().replace("\r", "").replace("\n", "\r").upper().encode()
                self.chans[lf] = Chan("r", dev, text, str(sa)); self.set_status(u, 0); return
        self.set_status(u, 62, "FILE NOT FOUND"); self.chans[lf] = Chan("none", dev, name=str(sa))

    def close(self, lf):
        c = self.chans.pop(lf, None)
        if c is None: return
        if c.kind == "cmd":
            for k in [k for k, v in self.chans.items() if v.dev == c.dev]: self.chans.pop(k)    # closing channel 15 closes everything on the unit
            self.closed_all = getattr(self, "closed_all", 0) + 1

    def get(self, lf):
        c = self.chans.get(lf)
        if c is None or c.kind != "r" or c.pos >= len(c.data): self.st = 66; return 13
        b = c.data[c.pos]; c.pos += 1
        self.st = 64 if c.pos >= len(c.data) else 0
        return b

    def getline(self, lf):
        c = self.chans[lf]
        if c.kind != "cmd": raise DriveError("status read from a data channel")
        u = self.unit(c.dev); s = u.status; self.set_status(u, 0); return s

    def put(self, lf, text):
        c = self.chans[lf]
        if c.kind == "cmd": self.command(c.dev, text)
        elif c.kind == "w":
            u = self.unit(c.dev)
            u.files[c.target] += text.replace("\r", "\n").lower().encode()
        else: raise DriveError("write to a read channel")


def make_sd():
    f = {"/games": None, "/games/zork.d64": IMG * 100, "/games/sub": None, "/games/sub/deep.d64": IMG, "/util": None, "/util/tools.d64": IMG,
         "/big.d81": IMG, "/readme.txt": b"hello", "/.tdrive": b"/big.d81", "/ninechars_ok.d64": IMG}
    return f


CONFIG = ("# my disks\r\n/GAMES/ZORK.D64, 5, 2\r\n/UTIL/TOOLS.D64,7\r\n\r\n/BIG.D81\r\n/GONE/NOWHERE.D64, 2, 9\r\n").lower()


class T(unittest.TestCase):
    def start(self, sd=None, usb=None, cfg=CONFIG, usb_cfg=None, devs=(8, 9), mounted=None, fast=True):
        files = make_sd() if sd is None else sd
        if cfg is not None: files["/tdrive-config.txt"] = cfg.encode()
        ufiles = None
        if usb is not False and devs[1]:
            ufiles = {"/usb.d64": IMG, "/disks": None, "/disks/a.d64": IMG}
            if usb_cfg is not None: ufiles["/tdrive-config.txt"] = usb_cfg.encode()
        self.drive = FakeDrive(files, ufiles)
        if mounted: self.drive.units[8].mounted = mounted; self.drive.units[8].cwd = mounted.rpartition("/")[0]
        self.b = C64(PRG, self.drive, {56854: devs[0], 56855: devs[1], 53280: 14, 53281: 6, 646: 14}, fast=fast)
        self.assertEqual(self.b.run(), "key")
        return self.b

    def keys(self, *k):
        self.b.press(*k)
        r = self.b.run()
        self.assertEqual(r, "key", "program ended: " + self.b.screen.text())
        self.assertEqual(self.b.screen.scrolled, 0, "the screen scrolled:\n" + self.b.screen.text())
        return self.b.screen

    def row(self, r): return self.b.screen.row(r)

    def entry(self, r):
        m = re.match(r"^[> ][* ]\s*(\d+) (\S+)\s+(\d+)\s+(\d+)x$", self.row(r))
        return m.groups() if m else None

    def config(self, dev=8): return self.drive.units[dev].files.get("/tdrive-config.txt", b"").decode()

    # ---------------------------------------------------------------- tests
    def test_first_screen(self):
        self.start(mounted="/games/zork.d64")
        self.assertIn("TDrive Config", self.row(0))
        self.assertEqual(self.row(1), "SD  8: /games/zork.d64")
        self.assertEqual(self.row(2), "USB 9: (Nothing mounted)")
        self.assertEqual(self.row(3), "List: SD (4 entries)" + " " * 8 + "Alt: 1 tap")
        self.assertTrue(re.match(r"^>\*\s+1 /games/zork\.d64\s+5\s+2x$", self.row(4)), self.row(4))
        self.assertTrue(re.match(r"^ {2}\s*2 /util/tools\.d64\s+7\s+1x$", self.row(5)), self.row(5))
        self.assertTrue((self.entry(6) or ())[:2] == tuple(["3", "/big.d81"]), self.row(6))
        self.assertTrue((self.entry(7) or ())[:2] == tuple(["4", "/gone/nowhere.d64"]), self.row(7))
        self.assertEqual(self.row(8), "")
        self.assertEqual(self.row(20), "Ready. Alt: 1 tap = SD, 2 taps = USB")
        self.assertEqual(self.row(21), "Return Mount B Browse+Mount U Unmount")
        self.assertEqual(self.row(23), "T SD/USB list R Refresh Q Exit to menu")
        # the colour cell: reverse, in colour 5 (green) for entry 1, nothing else on that row is reversed after the path
        cells = [c for c in range(40) if self.b.screen.rev[4][c] and self.b.screen.ch[4][c] == " "]
        self.assertTrue(cells and all(self.b.screen.col[4][c] == 5 for c in cells[-2:]), cells)

    def test_colour_codes(self):
        self.start()
        for r, col in ((4, 5), (5, 7), (6, 1)):
            cells = [c for c in range(40) if self.b.screen.rev[r][c] and self.b.screen.ch[r][c] == " " and c > 28]
            self.assertTrue(cells and all(self.b.screen.col[r][c] == col for c in cells), (r, cells))

    def colours_at(self, r, text):
        c = self.row(r).index(text)
        return {self.b.screen.col[r][i] for i in range(c, c + len(text))}, {self.b.screen.rev[r][i] for i in range(c, c + len(text))}

    def test_menu_colours_default(self):
        # a firmware without the colour line: the TR menu's defaults (black, purple border and banner, light red, yellow, light blue, light green)
        self.start(mounted="/games/zork.d64")
        self.assertEqual((self.b.mem[53280], self.b.mem[53281]), (4, 0))
        self.assertEqual(self.colours_at(0, "TDrive Config"), ({4}, {True}))
        self.assertEqual((self.b.mem[0x0427], self.b.mem[0xD827]), (0xA0, 4), "the banner's last column")
        self.assertEqual(self.colours_at(21, "Return"), ({7}, {True}))      # a key: reverse, option colour
        self.assertEqual(self.colours_at(21, " Mount"), ({14}, {False}))    # what it does: sources colour
        self.assertEqual(self.colours_at(1, "SD  8:"), ({7}, {True}))       # the shown unit
        self.assertEqual(self.colours_at(2, "USB 9:"), ({14}, {False}))
        self.assertEqual(self.colours_at(1, "/games/zork.d64"), ({13}, {False}))
        self.assertEqual(self.colours_at(4, "/games/zork.d64"), ({13}, {True}))  # the path on the cursor
        self.assertEqual(self.colours_at(5, "/util/tools.d64"), ({13}, {False}))
        self.assertEqual(self.colours_at(3, "Alt: 1 tap"), ({10}, {False}))
        self.assertEqual(self.colours_at(20, "Ready."), ({10}, {False}))    # messages: time colour

    def test_menu_colours_from_state(self):
        self.drive = FakeDrive(make_sd() | {"/tdrive-config.txt": CONFIG.encode()})
        self.drive.colours = "6E1F3C5"                   # background 6, border 14, banner 1, time 15, option 3, sources 12, name 5
        self.b = C64(PRG, self.drive, {56854: 8, 56855: 0})
        self.assertEqual(self.b.run(), "key")
        self.assertEqual((self.b.mem[53280], self.b.mem[53281]), (14, 6))
        self.assertEqual(self.colours_at(0, "TDrive Config"), ({1}, {True}))
        self.assertEqual(self.colours_at(22, "+/-"), ({3}, {True}))
        self.assertEqual(self.colours_at(22, " Reorder"), ({12}, {False}))
        self.assertEqual(self.colours_at(4, "/games/zork.d64"), ({5}, {True}))
        self.assertEqual(self.colours_at(20, "Ready."), ({15}, {False}))
        cells = [c for c in range(40) if self.b.screen.rev[4][c] and self.b.screen.ch[4][c] == " " and c > 28]
        self.assertTrue(cells and all(self.b.screen.col[4][c] == 5 for c in cells), cells)   # the entry's own colour stays its own
        self.keys("a")                                   # the browser: names in the name colour, types in the sources colour
        r = next(r for r in range(4, 12) if "DIR" in self.row(r))
        self.assertEqual(self.colours_at(r, "DIR"), ({12}, {False}))
        self.assertEqual(self.colours_at(21, "Return"), ({3}, {True}))

    def test_menu_colours_partial_line_ignored(self):
        self.drive = FakeDrive(make_sd() | {"/tdrive-config.txt": CONFIG.encode()})
        self.drive.colours = "6E1"                       # not all seven: the defaults stay
        self.b = C64(PRG, self.drive, {56854: 8, 56855: 0})
        self.assertEqual(self.b.run(), "key")
        self.assertEqual((self.b.mem[53280], self.b.mem[53281]), (4, 0))

    def test_cursor_and_mount(self):
        self.start()
        s = self.keys(DOWN)
        self.assertTrue(self.row(5).startswith(">") and self.row(4).startswith(" "))
        self.keys(RET)                                   # mount entry 2
        self.assertEqual(self.drive.units[8].mounted, "/util/tools.d64")
        self.assertEqual(self.row(1), "SD  8: /util/tools.d64")
        self.assertEqual(self.row(20), "Mounted")
        self.assertTrue(self.row(5).startswith(">*"))
        self.keys(UP, UP)                                # stays on the first entry
        self.assertTrue(self.row(4).startswith(">"))
        self.keys(DOWN, DOWN, DOWN, RET)                 # entry 4 does not exist
        self.assertTrue(self.row(20).startswith("Error 62"), self.row(20))
        self.assertEqual(self.drive.units[8].mounted, "/util/tools.d64")

    def test_unmount(self):
        self.start(mounted="/big.d81")
        self.keys("u")
        self.assertIsNone(self.drive.units[8].mounted)
        self.assertEqual(self.row(20), "Unmounted"); self.assertEqual(self.row(1), "SD  8: (Nothing mounted)")
        self.keys("u")
        self.assertEqual(self.row(20), "Nothing mounted")
        self.assertEqual([c for d, c in self.drive.log if c.upper() == "CD:_"], ["CD:_"])         # a second U must not climb out of the folder

    def test_delete_and_move(self):
        self.start()
        self.keys("d")
        self.assertTrue(self.row(20).startswith("Delete entry 1?"))
        self.keys("n")
        self.assertEqual(self.config(), CONFIG)           # nothing written
        self.keys(DOWN, "+")                              # entry 2 moves down
        lines = self.config().split("\n")
        order = [l.split(",")[0] for l in lines if l.startswith("/")]
        self.assertEqual(order, ["/games/zork.d64", "/big.d81", "/util/tools.d64", "/gone/nowhere.d64"])
        self.assertEqual(lines[0], "# my disks")                                  # comments stay in place
        self.assertTrue((self.entry(6) or ())[:2] == tuple(["3", "/util/tools.d64"]) and self.row(6).startswith(">"), self.row(6))
        self.keys("-")                                                           # back up: the cursor follows the entry
        order = [l.split(",")[0] for l in self.config().split("\n") if l.startswith("/")]
        self.assertEqual(order, ["/games/zork.d64", "/util/tools.d64", "/big.d81", "/gone/nowhere.d64"])
        self.keys("-")
        order = [l.split(",")[0] for l in self.config().split("\n") if l.startswith("/")]
        self.assertEqual(order[0], "/util/tools.d64")
        self.keys("-")                                                           # already first: nothing happens
        self.keys("d", "y")
        order = [l.split(",")[0] for l in self.config().split("\n") if l.startswith("/")]
        self.assertEqual(order, ["/games/zork.d64", "/big.d81", "/gone/nowhere.d64"])
        self.assertEqual(self.row(20), "Saved")
        self.assertTrue(self.row(3).startswith("List: SD (3 entries)"))
        self.keys(DOWN, DOWN, DOWN, DOWN)
        self.keys("d", "y", "d", "y", "d", "y")
        self.assertEqual([l for l in self.config().split("\n") if l.startswith("/")], [])
        self.assertEqual(self.row(3), "List: SD (0 entries)" + " " * 8 + "Alt: 1 tap")
        self.keys("d", "e", RET)                                                  # on an empty list these do nothing
        self.assertEqual(self.row(4), "")

    def test_add_through_browser(self):
        self.start(mounted="/big.d81")
        self.keys("a")
        self.assertEqual(self.row(3), "Browse: /")
        names = [self.row(r) for r in range(4, 12)]
        self.assertTrue(any("games" in n and "DIR" in n for n in names) and any("big.d81" in n and "D81" in n for n in names), names)
        self.assertFalse(any("readme" in n for n in names), "plain files are not listed")
        self.assertTrue(self.row(4).startswith(">"))
        idx = next(i for i, n in enumerate(names) if "games" in n)
        self.keys(*([DOWN] * idx), RET)                  # into GAMES
        self.assertEqual(self.row(3), "Browse: /games")
        self.assertTrue(self.row(4).strip().startswith(">") and ".." in self.row(4))
        self.assertEqual(self.drive.units[8].mounted, "/big.d81", "browsing must not change the mounted image")
        names = [self.row(r) for r in range(5, 9)]
        sub = next(i for i, n in enumerate(names) if "sub" in n)
        self.keys(*([DOWN] * (sub + 1)), RET)            # into GAMES/SUB
        self.assertEqual(self.row(3), "Browse: /games/sub")
        self.keys(DOWN, RET)                             # DEEP.D64
        self.assertEqual(self.row(23).startswith("Color 0-15: 1"), True, self.row(23))
        self.keys(DEL, "1", "2", RET)
        self.assertTrue(self.row(23).startswith("Flashes 0-20: 1"), self.row(23))
        self.keys(DEL, "4", RET)
        self.assertEqual(self.config().split("\n")[-2], "/games/sub/deep.d64, 12, 4")
        self.assertEqual(self.row(20), "Saved")
        self.assertEqual(self.row(3), "List: SD (5 entries)" + " " * 8 + "Alt: 1 tap")
        self.assertTrue(self.row(8).startswith(">"), self.row(8))                # cursor on the new entry
        self.assertEqual(self.drive.units[8].mounted, "/big.d81")

    def test_browse_up_and_cancel(self):
        self.start()
        self.keys("a", DOWN, RET)                        # into the first directory
        self.assertTrue(self.row(3).startswith("Browse: /"), self.row(3))
        self.keys(RET)                                   # ".." goes back to the root
        self.assertEqual(self.row(3), "Browse: /")
        self.keys(LEFTARROW)
        self.assertTrue("TDrive Config" in self.row(0) and self.row(3).startswith("List:"))
        self.assertEqual(self.config(), CONFIG)

    def test_browse_and_mount_any_image(self):
        self.start()
        self.keys("b")
        names = [self.row(r) for r in range(4, 12)]
        k = next(i for i, n in enumerate(names) if "big.d81" in n)
        self.keys(*([DOWN] * k), RET)
        self.assertEqual(self.drive.units[8].mounted, "/big.d81")
        self.assertEqual(self.row(1), "SD  8: /big.d81"); self.assertEqual(self.row(20), "Mounted")
        self.assertEqual(self.config(), CONFIG, "mounting from the browser does not touch the list")

    # ---- the browser's listings in 128-byte blocks (FLOAD_OPEN / FLOAD_BLK), OPEN + CHRIN when those are not answered ----
    def browse_screens(self, sd=None, fast=True, path=()):
        self.start(sd=sd, fast=fast)
        self.keys("b", *path)
        return [self.row(r) for r in range(1, 25)]

    def test_browser_reads_listings_in_blocks(self):
        rows = self.browse_screens()
        self.assertGreaterEqual(self.b.fast_opens, 1)
        self.assertGreaterEqual(self.b.fast_blocks, 1)
        self.assertTrue(any("big.d81" in r for r in rows), rows)
        self.assertFalse(any(c.dev == 8 and c.name == "0" for c in self.drive.chans.values()), "no channel left open")

    def test_browser_falls_back_to_byte_reads(self):
        fast = self.browse_screens(fast=True, path=(DOWN, RET))
        slow = self.browse_screens(fast=False, path=(DOWN, RET))
        self.assertEqual(self.b.fast_blocks, 0)
        self.assertEqual(fast, slow)

    def test_browser_big_folder(self):
        sd = make_sd()
        sd["/many"] = None
        for i in range(400): sd["/many/prog%03d.prg" % i] = b"x"                       # what the browser skips
        for i in range(150): sd["/many/disk%03d.d64" % i] = IMG                         # more images than it keeps (MAXB = 100)
        fast = self.browse_screens(sd=sd, path=(DOWN, DOWN, RET))
        self.assertTrue(self.row(3).startswith("Browse: /many"), self.row(3))
        self.assertTrue(any("disk000.d64" in r for r in fast), fast)
        n = len(self.drive.listing(self.drive.units[8], "/many"))
        self.assertLessEqual(self.b.fast_blocks, 2 + (n + 127) // 128 + 2, "one block per 128 bytes (root and /many)")
        slow = self.browse_screens(sd=sd, fast=False, path=(DOWN, DOWN, RET))
        self.assertEqual(fast, slow)

    def test_browser_folder_gone(self):
        for fast in (True, False):
            self.start(fast=fast)
            self.keys("b")
            del self.drive.units[8].files["/games"]                                     # gone between the listing and the RETURN
            self.keys(DOWN, RET)
            self.assertEqual(self.row(20), "Cannot list: file not found", fast)     # the drive's 62, from the error channel either way

    def test_edit(self):
        self.start()
        self.keys("e")
        self.assertTrue(self.row(23).startswith("Path(?=browse): /games/zork.d64"), self.row(23))
        for _ in range(len("zork.d64")): self.keys(DEL)
        self.keys(*"ZORK2.D64", RET)
        self.assertTrue(self.row(23).startswith("Color 0-15: 5"))
        self.keys(DEL, "9", RET)
        self.keys(DEL, "0", RET)                         # 0 flashes = silent but valid
        self.assertEqual(self.config().split("\n")[1], "/games/zork2.d64, 9, 0")
        self.assertEqual(self.config().split("\n")[0], "# my disks")
        self.keys("e", LEFTARROW)                        # cancel keeps everything
        self.assertEqual(self.config().split("\n")[1], "/games/zork2.d64, 9, 0")
        self.keys("e", *([DEL] * 30), "X", RET)          # not a path
        self.assertEqual(self.row(20), "Path must start with /")
        self.keys("e", *([DEL] * 30), "?", RET)          # browse for a new path
        self.assertTrue(self.row(3).startswith("Browse"))
        self.keys(LEFTARROW)

    def test_bad_numbers_are_ignored(self):
        self.start()
        self.keys("e", RET, "9", "9", RET)               # colour 99 -> kept (5)
        self.keys("9", "9", RET)
        self.assertEqual(self.config().split("\n")[1], "/games/zork.d64, 5, 2")

    def test_toggle_to_usb(self):
        self.start(usb_cfg="/usb.d64, 3, 3\n/disks/a.d64\n")
        self.keys("t")
        self.assertEqual(self.row(3), "List: USB (2 entries)" + " " * 7 + "Alt: 2 taps")
        self.assertTrue((self.entry(4) or ())[:2] == tuple(["1", "/usb.d64"]), self.row(4))
        self.keys(RET)
        self.assertEqual(self.drive.units[9].mounted, "/usb.d64")
        self.assertEqual(self.row(2), "USB 9: /usb.d64")
        self.assertEqual(self.drive.units[8].mounted, None)
        self.keys("d", "y")
        self.assertEqual(self.config(9), "/disks/a.d64\n")
        self.assertEqual(self.config(8), CONFIG)
        self.keys("t")
        self.assertEqual(self.row(3), "List: SD (4 entries)" + " " * 8 + "Alt: 1 tap")

    def test_no_usb_drive(self):
        self.start(devs=(8, 0))
        self.assertEqual(self.row(2), "USB  : No drive")
        self.keys("t")
        self.assertEqual(self.row(20), "No drive on that unit")
        self.assertEqual(self.row(3), "List: SD (4 entries)" + " " * 8 + "Alt: 1 tap")

    def test_only_usb(self):
        self.start(devs=(0, 9), usb_cfg="/usb.d64\n")
        self.assertEqual(self.row(1), "SD   : No drive")
        self.assertEqual(self.row(3), "List: USB (1 entries)" + " " * 7 + "Alt: 2 taps")
        self.keys(RET)
        self.assertEqual(self.drive.units[9].mounted, "/usb.d64")

    def test_no_drive_at_all(self):
        self.drive = FakeDrive({})
        self.b = C64(PRG, self.drive, {56854: 0, 56855: 0})
        self.assertEqual(self.b.run(), "end")
        self.assertIn("not active", self.b.screen.text())

    def test_missing_and_empty_config(self):
        self.start(cfg=None)
        self.assertEqual(self.row(3), "List: SD (0 entries)" + " " * 8 + "Alt: 1 tap")
        self.keys("a")                                  # browse + add creates the file
        names = [self.row(r) for r in range(4, 12)]
        k = next(i for i, n in enumerate(names) if "big.d81" in n)
        self.keys(*([DOWN] * k), RET, DEL, "2", RET, DEL, "3", RET)
        self.assertEqual(self.config(), "/big.d81, 2, 3\n")

    def test_parser_cases(self):
        cfg = ("  /A/B,C.D64 , 3 , 4  \r\n/NO/NUMBERS.D64\r\n/ONE.D64, 99\r\n/TOOMANY.D64, 1, 99\r\n/COMMA,IN,NAME.D64,6\r\n"
               "not a path\r\n#/commented.d64\r\n/SPACED.D64 ,12,0\r\n").lower()
        self.start(cfg=cfg)
        rows = [self.row(r) for r in range(4, 12)]
        got = [re.match(r"^.. *(\d+) (\S+) +(\d+) +(\d+)x$", r) for r in rows if r.strip()]
        self.assertEqual(len(got), 6, rows)
        self.assertEqual([g.groups() for g in got], [
            ("1", "/a/b,c.d64", "3", "4"), ("2", "/no/numbers.d64", "1", "1"), ("3", "/one.d64", "3", "1"),
            ("4", "/toomany.d64", "1", "20"), ("5", "/comma,in,name.d64", "6", "1"), ("6", "/spaced.d64", "12", "0")])

    def test_unparsed_lines_survive_a_save(self):
        self.start()
        self.keys("-", "d", "n")                        # no change
        self.keys("+")                                  # entry 1 swaps with 2
        text = self.config()
        self.assertIn("# my disks\n", text)
        self.assertEqual(text.count("\n\n"), 1, "the blank line stays")

    def test_long_names_and_many_entries(self):
        lines = "".join("/DIR%02d/IMAGE_%02d.D64,%d,%d\n" % (i, i, i % 16, i % 5) for i in range(32)).lower()
        self.start(cfg=lines)
        self.assertEqual(self.row(3), "List: SD (32 entries)" + " " * 7 + "Alt: 1 tap")
        self.keys(*([DOWN] * 31))
        self.assertTrue(self.row(19).startswith(">"), self.row(19))        # last visible row after scrolling
        self.assertTrue((self.entry(19) or ())[:2] == tuple(["32", "/dir31/image_31.d64"]), self.row(19))
        self.keys("a")                                                      # full
        self.assertEqual(self.row(20), "List is full")
        self.keys(UP, *([UP] * 20))
        self.assertTrue(self.row(4).startswith(">") or self.row(4).split()[1] == "1")

    def test_refresh_shows_a_mount_done_elsewhere(self):
        self.start()
        self.drive.units[8].mounted = "/util/tools.d64"                    # the alt button switched the disk meanwhile
        self.keys("r")
        self.assertEqual(self.row(1), "SD  8: /util/tools.d64"); self.assertTrue(self.row(5).startswith(" *"))

    def test_quit_returns_to_the_tr_menu(self):
        self.start()
        self.b.press("q")
        self.assertEqual(self.b.run(), "menu")                           # VIO_MENU written: the Teensy resets into its menu
        self.assertEqual(self.drive.chans, {}, "every file closed first")

    def test_quit_without_an_answer_returns_to_basic(self):
        self.drive = FakeDrive(make_sd() | {"/tdrive-config.txt": CONFIG.encode()})
        self.b = C64(PRG, self.drive, {56854: 8, 56855: 0, 53280: 14, 53281: 6, 646: 14}, menu_answer=False)
        self.assertEqual(self.b.run(), "key")
        self.b.press("q")
        self.assertEqual(self.b.run(), "end")
        self.assertEqual((self.b.mem[53280], self.b.mem[53281], self.b.mem[646]), (14, 6, 14))
        self.assertEqual(self.drive.chans, {})
        self.assertFalse(self.b.screen.lower, "upper case again for BASIC")
        self.assertIn("BYE", self.b.screen.text())

    def test_lower_case_screen(self):
        self.start()
        self.assertTrue(self.b.screen.lower)
        self.assertEqual(self.row(0), " " * 13 + "TDrive Config")
        self.keys("a")
        self.assertTrue(any("DIR" in self.row(r) for r in range(4, 12)), "listing types in capitals")

    def test_uses_the_numbers_the_menu_probe_left(self):
        # the TR menu probed the bus before the launch (a real drive at 8): $DE16 already says 9, and nothing is probed again
        self.drive = FakeDrive(make_sd() | {"/tdrive-config.txt": CONFIG.encode()})
        self.drive.units = {9: self.drive.units.pop(8)}
        self.b = C64(PRG, self.drive, {56854: 9, 56855: 0})
        probes = []
        self.b.traps[0xFFB1] = lambda: probes.append(self.b.cpu.a)
        self.assertEqual(self.b.run(), "key")
        self.assertEqual(probes, [])
        self.assertEqual(self.b.scans, [], "no bus scan of its own under the KERNAL build")
        self.assertEqual(self.row(1), "SD  9: (Nothing mounted)")
        self.keys(RET)
        self.assertEqual(self.drive.units[9].mounted, "/games/zork.d64")

    # ---- the TDrive agent (plain TeensyROM; "TDrive Agent" on the TR+): registers at $DF40, IO1 is the agent's code ----
    def agent(self, real=(), usb=True):
        self.drive = FakeDrive(make_sd() | {"/tdrive-config.txt": CONFIG.encode()}, {"/usb.d64": IMG} if usb else None)
        self.b = C64(PRG, self.drive, {56854: 8, 56855: 9 if usb else 0, 53280: 14, 53281: 6, 646: 14}, layout="agent", real=real)
        self.assertEqual(self.b.run(), "key", self.b.screen.text())
        self.assertTrue(all(0xDF40 <= a for a in self.b.io_writes), "nothing written to IO1 (the agent's code)")

    def test_agent(self):
        self.agent()
        self.assertEqual(self.b.scans, [14, 15, 15], "VIO_SCAN, then the free numbers 8 and 9")
        self.assertEqual(self.row(1), "SD  8: (Nothing mounted)")
        self.assertEqual(self.row(3), "List: SD (4 entries)" + " " * 8 + "Alt: 1 tap")
        self.keys(RET)
        self.assertEqual(self.drive.units[8].mounted, "/games/zork.d64")
        self.keys("a")
        self.assertGreater(self.b.fast_opens, 0, "the browser's block listings through the agent's registers")
        self.b.press(LEFTARROW, "q")
        self.assertEqual(self.b.run(), "menu")
        self.assertEqual(self.b.mem[0xDF40], 16, "VIO_MENU at the agent's command register")

    def test_agent_with_a_real_drive_at_8(self):
        # the units' numbers are provisional (8, 9) until a scan; the program scans first, so its OPENs never reach the 1541 at 8
        self.agent(real={8})
        self.assertEqual(sorted(self.drive.units), [9, 10])
        self.assertEqual(self.row(1), "SD  9: (Nothing mounted)")
        self.keys(RET)
        self.assertEqual(self.drive.units[9].mounted, "/games/zork.d64")

    def test_agent_without_usb(self):
        self.agent(real={8, 9}, usb=False)
        self.assertEqual(self.b.scans, [14, 15])
        self.assertEqual(self.row(1), "SD 10: (Nothing mounted)")

    def test_no_tdrive_handler(self):
        # another Special IO (or none): no descriptor at $DF38, so not one write to IO1 / IO2 (the TR menu's handler keeps settings there)
        self.drive = FakeDrive(make_sd())
        self.b = C64(PRG, self.drive, {56854: 8, 56855: 9}, layout=None)
        self.assertEqual(self.b.run(), "end")
        self.assertIn("not active", self.b.screen.text())
        self.assertIn("TDrive Special IO", self.b.screen.text().replace("\n", " "))
        self.assertEqual(self.b.io_writes, [])

    def test_multi_io_without_tdrive(self):
        # Multi IO with SwiftLink and the REU (Mask1 $06): "TR" at $DF38, but no TDrive in the set, even with Cfg1's Agent bit
        for desc in ((0x54, 0x52, 0x06, 0, 0, 0), (0x54, 0x52, 0x06, 0, 0x20, 0), (0x54, 0x51, 0x20, 0, 0, 0)):
            self.drive = FakeDrive(make_sd())
            self.b = C64(PRG, self.drive, {56854: 8, 56855: 9}, layout=None, desc=desc)
            self.assertEqual(self.b.run(), "end", desc)
            self.assertIn("not active", self.b.screen.text())
            self.assertEqual(self.b.io_writes, [])

    def test_too_long_to_save(self):
        cfg = "/a.d64, 1, 1\r\n/b.d64, 2, 2\r\n" + "".join("# %s\r\n" % ("x" * 76) for _ in range(25))
        self.start(cfg=cfg)
        self.keys("+")
        self.assertEqual(self.row(20), "List too long to save")
        self.assertEqual(self.config(), cfg.lower())
        self.assertTrue((self.entry(4) or ())[:2] == tuple(["1", "/b.d64"]), self.row(4))     # changed on the screen, as before

    def test_long_file_keeps_its_lines(self):
        lines = ["# comment %d with a \" quote" % i for i in range(60)] + ["/x%02d.d64, %d, %d" % (i, i % 16, i % 21) for i in range(20)]
        cfg = "\n".join(lines) + "\n"
        self.start(cfg=cfg)
        self.assertEqual(self.row(3), "List: SD (20 entries)" + " " * 7 + "Alt: 1 tap")
        self.keys(DOWN, DOWN, "+", "d", "y")
        want = lines[:60] + ["/x%02d.d64, %d, %d" % (i, i % 16, i % 21) for i in (0, 1, 3, 4)] + lines[65:]
        self.assertEqual(self.config().split("\n")[:-1], want)
        self.assertEqual(self.row(20), "Saved")

    def test_never_closes_the_command_channel_while_working(self):
        self.start()
        self.keys(RET, "u", "a", LEFTARROW, "t", "t")
        self.assertEqual(getattr(self.drive, "closed_all", 0), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
