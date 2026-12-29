# TR+ Virtual-Drive KERNAL — Design Concept

Goal: a replacement C64 KERNAL, loaded by the TeensyROM+ (live KERNAL replacement, firmware ≥ 0.8), in which
serial-bus traffic for configurable devices for SD and USB (defaults 8 and 9) never touches the IEC port. Instead it is
served by firmware on the Teensy from `.d64` images (and plain `.prg`/`.p00` files). Other device
numbers still fall through to the real bit-banged IEC code, so real drives keep working.

## 1. Where to intercept

| Level | Hooks | Pros | Cons |
|---|---|---|---|
| High (LOAD/SAVE/OPEN/CLOSE/CHKIN/CHKOUT/BASIN/BSOUT, via RAM vectors `$0314-$0333`) | many | fast bulk LOAD/SAVE | programs that bypass vectors or use `$FFxx` jump-table directly with their own channel logic see a different world; must re-implement ST/file-table handling |
| **Low (serial layer)** — `LISTEN $ED0C`, `TALK $ED09`, `SECOND $EDB9`, `TKSA $EDC7`, `CIOUT $EDDD`, `ACPTR $EE13`, `UNLSN $EDFE`, `UNTLK $EDEF` | 8 | everything above (OPEN, LOAD, SAVE, `$` directory, command channel 15, ST) works unmodified and is protocol-compatible | byte-at-a-time over the mailbox is slower than bulk, so add a fast path (below) |

**Recommendation: low-level intercept + a high-level fast path for LOAD/SAVE** (hook `ILOAD`/`ISAVE` target
routines `$F4A5`/`$F5ED` only when device is 8/9 and secondary address / name allow it).

Each stub: `if DEVICE in {8,9}` → talk to the virtual drive; otherwise `JMP` into the original routine.

## 2. Architecture

```
C64 6502                                   Teensy 4.1 (TR+ firmware)
┌───────────────────────┐   IO1/IO2 regs   ┌──────────────────────────────┐
│ patched KERNAL (ROM)  │ ───────────────► │ mailbox handler (cycle-safe) │
│  LISTEN/TALK/ACPTR…   │ ◄─────────────── │  → virtual IEC device 8 / 9  │
│  fast LOAD/SAVE       │                  │     • D64 reader/writer      │
└───────────────────────┘                  │     • CBM-DOS cmd channel    │
                                           │     • dir→BASIC listing      │
                                           │  SD (dev 8)   USB (dev 9)    │
                                           └──────────────────────────────┘
```

### Mailbox registers (proposal; confirm free space in TR+ IO1/IO2 map)
*The original proposal, kept for the record: do not code against it. The registers as built are described in `tdrive/tdrive_io.h` on the
`tdrive` branch and at the top of `patches/tdrive.s` (base `$DE10`, or `$DF00` under the agent; window `$DF80`).*
- `$DE00` CMD (write): `LISTEN, TALK, SECOND, TKSA, CIOUT, ACPTR, UNLSN, UNTLK, LOAD, SAVE`
- `$DE01` ARG / data-out; `$DE02` data-in; `$DE03` STATUS (busy, EOI, ST bits, device-not-present)
- Handshake: 6502 writes CMD, spins on STATUS.busy clear (Teensy at 600 MHz finishes within µs; the
  bus must never be stalled — handler runs from a polling loop outside the bus ISR, or the 6502 simply waits).
- Bulk: `LOAD` command passes name + SA; Teensy streams the file into C64 RAM using TR+ memory-write
  capability (or 6502 copy loop from a `$DF00` window). Result: load address end in `$AE/$AF`.

### Firmware side (fork of SensoriumEmbedded/TeensyROM)
- `tdrive.cpp`: per-unit state (mounted image path, 16 channels with buffers, error state).
- `d64.cpp`: 35/40-track geometry (zone sector counts 21/19/18/17), BAM, directory walk, file chain
  follow, allocate/free for SAVE, scratch, validate; read-only first.
- CBM-DOS subset: `$`, `$:pattern`, `N:`, `S:`, `I`, `V`, `R:`, `CD:` / `CD:..` to navigate SD folders and
  mount images (SD2IEC-style), status string `00, OK,00,00`.
- Directory generated as a tokenised BASIC program (load address `$0401`) so `LOAD"$",8` + `LIST` works.
- Plain `.prg` in the folder are also loadable by name when no image is mounted.
- Mounting UI: via `CD:` commands and/or TR menu; mounted image persisted per unit.

## 3. KERNAL side
- Base ROM: user's own dump of 901227-03 (do **not** commit Commodore's ROM). Build produces the
  replacement as `stock.bin + patches`, using a ca65 patch file and a small script that overlays
  patch segments at fixed addresses and recomputes nothing (KERNAL has no checksum).
- Space: new code goes in free/reclaimed areas (the original bit-bang routines remain for other devices,
  so reclaim little). Needs a few hundred bytes; candidates: tape-only routines (`$F6xx-$F8xx`) if tape is
  sacrificed, or place code in the TR+-supplied extra KERNAL space if the replacement mechanism permits
  >8K / banked images (to confirm).
- Toolchain here: `ca65`/`ld65` (cl65) and VICE `x64sc` are installed — good enough to assemble and test.

## 4. Test strategy
1. Prototype the virtual drive entirely in VICE first: write the 6502 stubs against a *fake* mailbox
   implemented as VICE's virtual device traps (or just use a small host-side C++ mock + monitor script) to
   validate KERNAL patching/ST semantics. Compare against VICE true-drive behaviour for `LOAD"$",8`,
   `OPEN15,8,15,"I"`, sequential file read/write.
2. Port the D64 module as a host library (unit-tested with real `.d64` fixtures), then drop into firmware.
3. Hardware bring-up on TR+: mailbox ping-pong, then directory, then LOAD, then SAVE.

## 5. Milestones
- M0 Confirm TR+ KERNAL-replacement mechanics (image size, EEPROM save, IO1/IO2 availability, firmware hook
  point) — read the TeensyROM repo docs/source.
- M1 Patch build pipeline + "hello" KERNAL (changed boot banner) loading on TR+.
- M2 Mailbox + dev 8 `LOAD"$",8` returning a canned directory.
- M3 Real read-only D64 (directory, LOAD, sequential read, command channel).
- M4 Write support (SAVE, @save, scratch, N).
- M5 Fast bulk LOAD/SAVE, dev 9 (USB), `CD:`/mount.
- M6 Compatibility pass (loaders that use `$FFxx` vectors, fastloaders will still fail by design — they
  bit-bang the drive).

## 6. Risks / open questions
- Known by design: custom fastloaders/copy protection bypass the KERNAL and won't work.
- Whether the TR+ replacement KERNAL image can be modified by the user without firmware changes, and whether
  the mailbox needs firmware changes (almost certainly yes) → project ships a firmware fork + KERNAL image.
- IO1/IO2 address collisions with other TR+ features (REU, MIDI, etc.).
- Timing: 6502 polling vs Teensy servicing latency; PAL/NTSC irrelevant at mailbox level.
- Legal: distribute patches only, not Commodore ROM bytes.

---

## 7. M0 findings (TeensyROM repo, cloned 2026-10-15 HEAD)

Source: `Source/Teensy/MinimalBoot/Common/IO_Handlers/IOH_KernalReplace.c`, `ISRs.c`, `Menu_Regs.h`, `Common_Defs.h`,
`docs/TR+NewFeatures.md`, `docs/General_Usage.md`.

**How KERNAL replacement works**
- Image is a raw **8192-byte** file (size is checked) picked with `<Shift-K>` in the file browser; the path is stored in EEPROM and read into a malloc'd buffer at PRG launch / "Exit to BASIC".
- Served live by a bus snoop (`KernalCheck`, runs from the Phi2 ISR). On a CPU read of `$E000-$FFFF` it drives the data byte with GAME asserted, and decides ROM-vs-RAM (HIRAM) by pulsing EXROM and sampling ROMH ("Skoe method"). Writes to `$0000/$0001` invalidate the HIRAM state. So the C64's own banking (`$01`) still works and RAM-under-KERNAL is untouched.
- It is its own "Special IO" handler (`IOHndlr_KernalReplace`) with **IO1/IO2/Polling handlers all NULL**. In the default build, KernalReplace therefore *excludes* any other Special IO (REU, TR_BASIC, etc.) because only one `IOHandler[]` is active. The compile flag `Fab04_GlobalKernalReplace` (commented out in `Common_Defs.h`) moves it to a separate hook `fKernRepl` that runs alongside whichever handler is active — **this is what we need**, or a new handler that contains both.

**IO1/IO2 map**
- IO1 (`$DE00-$DEFF`) offsets are defined by `IO1_Registers` for the menu handler (`IOH_TeensyROM`): 1-52 and 64-103 used, `0xFE` swap poll. Each IO handler gets its **own** IO1/IO2 handler functions, so a new handler may define `$DE00/$DF00` freely — no collision as long as it is the active handler (menu regs are not live once a PRG is running).
- IO handlers are called from the ISR → must be tiny; file/SD work must be in `PollingHndlr` (main loop). Therefore the mailbox must be *asynchronous*: 6502 writes command, Teensy ISR latches it, polling handler does the work, 6502 spins on a status register (same pattern as `rwRegStatus` busy and TR_BASIC's `TR_BASContReg/TR_BASStatReg`).
- **Prior art to copy:** `IOH_TR_BASIC.c` (custom BASIC `TLOAD/TSAVE/TDIR` — command reg, status reg `0x55` ready, filename reg, stream data reg, stream-available reg, BASIC error codes). Our mailbox can reuse that exact register shape. Also `rRegStreamData` ("auto-increments when read") gives a fast byte stream with no address setup.

**Capabilities that simplify the design**
- TR+ is a real bus master (`ReadC64Mem/WriteC64Mem`, DMA). LOAD can therefore be done as a **DMA bulk write into C64 RAM** from the Teensy with no 6502 copy loop.
- No existing D64/`.Dxx` handling in firmware (only a hand-off to an external **Meatloaf** device via `Shift-M`). The D64 module is new work. Meatloaf/SD2IEC-style behaviour is a good reference for the CBM-DOS surface.

**Constraints**
- Image must be exactly 8192 bytes → full 8K KERNAL (no more). New code must fit inside the stock layout (e.g. reclaim tape routines).
- Build RAM1 padding in the `tr-plus` firmware is tight (~15 KB measured, per `Known-Issues.md`); D64 buffers should be malloc'd on demand (DMAMEM/PSRAM) and handler code marked `FLASHMEM` where not ISR-reachable.
- Replacement takes effect only on "Exit to BASIC" (F2) or PRG launch — not at cold power-on.
- A mailbox only works while *our* handler is the active IOH; so deliver as a new Special IO "TDrive" that also includes the `KernalCheck` hook (or enable `Fab04_GlobalKernalReplace` and combine).

**Design adjustments**
1. Delivery = firmware fork/PR adding `IOH_TDrive.c` (IO1 mailbox + Polling worker + D64 engine) + an 8K KERNAL image. Not purely a ROM.
2. Extension alternative: `docs/TR_Host_Extensions.md` describes `.TRH` host extensions installable without touching core firmware — worth reading in M0b to see whether it can register an IO handler / KERNAL image (would avoid forking).
3. Mailbox register shape: copy TR_BASIC (cmd, status, filename, stream data auto-increment).

**Next:** M0b read `TR_Host_Extensions.md`/`Extension-Hosts.md`; then M1 (patch pipeline + banner-change KERNAL to prove loading).

## 8. M0b findings — can a `.TRH` host extension do this without forking?

Sources: `docs/TR_Host_Extensions.md`, `docs/Architecture/Extension-Hosts.md`, `Source/Teensy/ExampleHost/ExampleHost.ino`.

**Verdict: technically yes (it owns the whole machine), but it is a poor fit. Recommend a firmware fork/PR for the real thing.**

- A host is **not a plug-in API**. It is a complete third firmware image in a 384 KiB flash slot. The build overlays your sketch onto `MinimalBoot`, so you inherit the PHI2 ISR (`ISRs.c`), `fBusSnoop`, DMA and SD, but you **replace the top-level program**. There is no "register an IO handler / KERNAL hook" call; you would write your own `.ino` and supply `CurrentIOHandler` etc. yourself (`ExampleHost.ino` shows the minimum set of globals).
- The Kernal Replace code (`IOH_KernalReplace.c`) and the full handler list are `#ifndef MinimumBuild`; the host image is built from the minimal tree, so `KernalCheck` would have to be copied/ported into the host, and the IO1 mailbox written from scratch. The ISR hooks (`fBusSnoop`, IO1/IO2 dispatch through `IOHandler[]`) are available.
- **Hard limits for a host image:** `USB_DISABLED` (so **no USB drive → device 9 impossible**, only SD = 8), no PSRAM, 48 KiB shared stack, heap capped at 16 KiB, 64–96 KiB ITCM for code. SdFat/SD work.
- **One extension slot only** — installing ours evicts MPE. Entered by selecting a file type registered via `/VMS/<name>/manifest.vmi` on the SD card; exit is the TR menu button or C64 reset. It would not integrate with the normal "Exit to BASIC"/PRG-launch Kernal flow or the `Shift-K` selection, and the user would have to boot the KERNAL from inside the host.
- The `.TRH` route's benefit is only "install without reflashing core firmware", which the dev-loop cost doesn't justify here.

**Decision:** Build as a **fork of the core TR+ firmware** (full build, USB host available): new Special IO `IOH_TDrive` + `Fab04_GlobalKernalReplace`-style hook (`fKernRepl`) so the replacement KERNAL and the mailbox run simultaneously, aiming to upstream it. Keeps SD=8, USB=9 and the normal Shift-K / Exit-to-BASIC flow.

## 9. M2 status (done): serial-layer hooks + VICE mock

- `patches/tdrive.s` hooks all 8 serial entry points (`JMP` over the first 3 bytes of `$ED09 $ED0C $EDB9 $EDC7 $EDDD $EDEF $EDFE $EE13`). Each stub writes ARG/CMD to the mailbox and waits for `BUSY` to clear; `NOT_MINE` makes it replay the displaced instructions and continue in the stock routine, so devices other than 8/9 still use the real IEC code (tested: device 11 → `?DEVICE NOT PRESENT` from stock code). X/Y are preserved.
- Mailbox registers as built: `+0 CMD` (W, trigger), `+1 ARG` (RW), `+2 DATA` (R), `+3 STAT` (bit7 BUSY, bit6 NOT_MINE), `+4 ST` (R, OR'd into `$90`). Firmware requirement: **ARG must read back** what was written; the Teensy decides ownership (device 8/9 on LISTEN/TALK, then stays "mine" until UNLSN/UNTLK).
- Space: stubs are 165 bytes, placed in reclaimed tape bit-timing code `$F8E2-$FB8D` (no references from outside; **cassette I/O, device 1, stops working** — to be re-verified on hardware).
- `make test` builds a RAM-mailbox image (`MBX=$C800`) and `tools/tdrive_mock.py` plays the Teensy through VICE's binary monitor (store-checkpoint on CMD). Passing: `LOAD"$",8` + `LIST`, `LOAD"TEST",8`, file-not-found, command channel status read/clear, device 9 absent, non-virtual device falls through. 177 mailbox calls in the run.
- Not yet covered: SAVE, sequential write/read via OPEN/PRINT#/INPUT#, STOP-key during LOAD, IRQ/`SEI` interplay on hardware, ISR timing of the real IO1 handler.

## 10. M3 status (done): read-only D64 engine

- `d64/d64.{h,c}`: portable C99, no malloc, sector-read callback (so the same code can sit on SdFat/USB on the Teensy). Provides geometry (35/40 tracks), header + BAM free count (1541 convention, track 18 excluded), directory walk across sectors (skips scratched), CBM wildcards (`?`, `*`), file chain streaming (`d64_file_read`, EOF detection), and a BASIC-listing generator (`d64_build_dir`, load addr `$0401`, optional pattern). Chain/directory loops and out-of-range links return errors instead of hanging.
- Tests (`make test-d64`, 13 cases): fixtures are built on the fly with VICE's `c1541` (35 files incl. 1/10/254/255/1000/60000/100000-byte files, a SEQ file, a scratched entry, a second directory sector), file contents compared byte-for-byte at several read chunk sizes, block counts and blocks-free compared with `c1541 -list`, listing link-chain validated, corruption cases (self-linked sector, directory loop, bad link track), sector geometry.
- Mock (`make test`) now serves a real `.d64` through the library: `$`, `$:T*`, file load, 6000-byte multi-sector `LOAD"BIG",8,1` verified byte-for-byte in C64 RAM, error channel, device 9 absent.
- Caveats: PETSCII names are passed through unconverted (names compare as PETSCII; callers must convert if matching ASCII input). The directory listing's spacing is modelled on a real 1541 but not yet byte-diffed against a physical drive. Write support (BAM allocation, SAVE, scratch) is M4.
- Observation for M5: that 6 KB load took ~6,300 mailbox calls (one per `ACPTR` byte). Fine functionally, but it motivates the planned bulk LOAD fast path.

## 11. M4 status (done): write support + C channel layer

- `d64/d64.c` write layer: BAM allocation (data from track 17 down, then 19 up; interleave 10 for data, 3 for directory; track 18 reserved for the directory), `d64_create / d64_write / d64_close_write` (file shows as an unclosed "splat" until closed, like a real drive), `d64_scratch(_entry)`, `d64_rename`, `d64_format` (full with ID, quick without), directory extension up to the 144-entry limit, and rollback on disk-full (every allocated sector returned, entry removed).
- `d64/tdrive.{h,c}` — the firmware core. Implements the mailbox protocol (`tdrive_mailbox(cmd, arg) -> data, st, not_mine`) for units 8/9: 16 channels, OPEN parsing (`@0:` replace, `0:` prefixes, `,P/S/U` types, `,R/W`), `$` and `$:pattern` directories, sequential read/write, SAVE (channel 1) / LOAD (channel 0), the error channel (status text, cleared on read), and commands `S` (scratch, wildcards, comma lists), `N` (new/quick), `R` (rename), `I/V/U` (accepted, no-ops), anything else → `31`. CLOSE 15 closes all channels. Device 9 absent → `ST=$80`; any other device → not mine.
- **Tests (all passing, `make test`):** `test_d64.py` (13, read), `test_d64_write.py` (15: round trips at 0/1/2/253/254/255/508/509/1000/30000 bytes read back by `c1541`, BAM equality with `c1541 -validate` after every mutation, disk-full rollback, filling the disk to exactly 0 free, directory growth and the 144 limit, format BAM byte-identical to a c1541-formatted disk, read-only disk), `test_tdrive.py` (18: the exact bus sequences KERNAL OPEN/SAVE/LOAD/INPUT# generate), plus the VICE run: LOAD/LIST/`$:pattern`, SAVE of a BASIC program, collision (`63`) and `@0:` replace, sequential `OPEN…,S,W` / `INPUT#` round trip, a 6000-byte multi-sector SAVE from RAM that `c1541` reads back identical, scratch, and BAM equals `c1541 validate` at the end (12,657 mailbox calls).
- Not covered yet: append mode, REL files, `V`alidate/`C`opy commands, write-protect/locked-file toggles from the C64, GEOS, 40-track images beyond reading, STOP-key and IRQ interplay on real hardware, SD/USB file backends for the sector callbacks, and the Teensy IO1 handler itself.
- Performance note carried into M5: still one mailbox transaction per byte; BAM is read-modify-written per allocated sector (fine for the mock; on SD, cache the BAM sector and flush at close).

## 12. M5 status (done on the host, not on hardware): firmware glue + fast LOAD/SAVE

- **Mailbox engine** (`d64/tdrive_io.{h,c}`): IO1 `CMD ARG DATA STAT ST LEN` + a 256-byte IO2 window (128 bytes at `$DF80` since 0.9.0.28, section 32). The ISR-side accessors are O(1); `vio_poll()` does everything else. New commands: `FLOAD_OPEN/BLK`, `FSAVE_OPEN/BLK/CLOSE` built from the byte-level protocol (so there is one source of truth).
- **6502 fast path** (`patches/tdrive.s`): hooks the serial-open `JSR` inside KERNAL `LOAD` (`$F4C8`) and `SAVE` (`$F605`); names go through the window, data moves in ≤255-byte blocks. A 6000-byte LOAD takes 27 transactions instead of ~6000 (whole VICE suite: 12,657 → 244 mailbox calls). VERIFY and non-8/9 devices use the stock code. `vcall` now has a ~1 s time-out so a KERNAL image without an active handler falls back to real IEC instead of hanging (tested in VICE).
- **Mounting** (`tdrive.c` host ops): `CD:image.d64` mounts, `CD:_`/`CD:..` unmounts, `CD:dir` navigates, and with nothing mounted `$` lists the host directory (dirs `DIR`, images `D64`).
- **TeensyROM integration** (`firmware/`): `IOH_TDrive.c` (Special IO with the KERNAL hook, IO1/IO2/polling handlers, SD/USB sector backend with idle write-back) and `teensyrom-tdrive.patch` (`git apply --check` passes on the current checkout; regenerate with `tools/make_tr_patch.sh`). The library is also checked as C++ since the firmware compiles `.c` files inside the `.ino`.
- **Tests:** `make test` = 13 + 15 + 18 + 18 Python/ctypes unit tests, `tests/fw_host` (the glue compiled against host stubs and driven through the ISR entry points with real files, then verified with `c1541`), and the VICE run.
- **Honest limits:** no build against the real Teensy toolchain, nothing on hardware, RAM1 budget unmeasured (see `firmware/README.md`).

## 13. RAM footprint and bring-up plan (done)
- Footprint cut from ~16 KB to **4,584 B** for the whole drive state (`sizeof(vio_t)`, asserted < 5,000 in `tests/test_vio.py`): the 6 KB directory buffer is gone (listings are generated a line at a time, byte-identical to the buffered builder — tested on a 60-entry directory with and without patterns), channel state is a pool of `TD_NSLOT` (default 6) slots shared by LOAD/SAVE/OPEN instead of 16 fixed channels per unit, the error channel lives outside the pool, and `NO CHANNEL` (70) is reported on exhaustion. LOAD (ch 0) and SAVE (ch 1) still work with the other slots full.
- Placement: everything except the four IO register accessors is `VD_COLD` (= `FLASHMEM` in firmware): 132 bytes of hot code measured (arm64 `-Os`, indicative only). State is `DMAMEM` by default (`-DTD_ALLOC_HEAP` for malloc). **Not measured against the real linker.**
- New `docs/BRINGUP.md`: staged plan (baseline firmware → patched build/fit → handler registered → mailbox registers via BASIC `POKE`/`PEEK` → scope the IO1/IO2 timing → stock-KERNAL control → banner proof → real image with `-DTD_TRACE` serial trace → soak), each with pass/stop criteria, a triage table, rollback and a results table. New make targets `build/kernal-stock.bin` and `build/kernal-banner.bin` for the control and proof images.

## 14. Configurable device numbers, stored in EEPROM (done; reworked in 16)
Each unit has a *pinned* number (two EEPROM bytes, `eepAdTDriveDevs`, carved from the reserved area; 0/invalid = automatic) and a current number (`tdrive_t.dev[]`, 0 = not claimed). A pin is set at run time with the real drives' command `OPEN15,8,15,"U0>"+CHR$(n)` (8-30, not the other unit's number, 0 = automatic again), which persists through a `save_devices` host callback — so nobody recompiles or reflashes. An *automatic* unit starts on `TD_DEV0`/`TD_DEV1` (8/9, or the next number not pinned by the other unit) and is moved by the bus scan of section 16. The KERNAL patch contains no device numbers (every hook offers the transaction to the Teensy, which answers "not mine" for real drives), so one image serves every numbering. `U0>` is parsed before the CR/LF strip because devices 10 and 13 are LF and CR. Tests: virtual drives on 10/11 with 8/9 left to the real bus (fast and byte paths), renumber/restore/reject cases, pins versus the other unit's default, a compile-time override check, and the firmware glue against an EEPROM stub (erased flash, persistence across a simulated restart, garbage and duplicate values).

## 15. Coexisting with SwiftLink (done, host-tested only)
The bus ISR calls one `IOHandler[CurrentIOHandler]` only, and the SwiftLink ACIA (`$DE00-$DE03`, Turbo232 `$DE07`) overlapped the mailbox (`$DE00-$DE05`), so the two Special IOs excluded each other, and launching a SwiftLink program from the menu (e.g. CCGMS) replaced the drive. Now the mailbox sits at `$DE10-$DE15` (`MBX = $DE10` in `patches/tdrive.s`, `TD_MboxBase` in the glue), and a third handler, `IOH_TDriveSwift` ("TDrive+SwiftLink"), dispatches IO1 by address (below `$10` to SwiftLink, else the mailbox), IO2 to the drive, the cycle callback to SwiftLink, and runs both init/polling routines. `TDriveSwift_Remap()` substitutes it for plain `IOH_Swiftlink` when the default Special IO is a TDrive one (applied to the Teensy-menu association in `KERNALPreStart()` and `IOHandlerSelectInit()`; the cart-type table is untouched since carts do not use our KERNAL). Open risks: ISR time with the extra branch, SD writes masking the SwiftLink NMI at high baud rates, and the shared SD/USB file systems (SwiftLink's browser downloads). One KERNAL image serves both handlers (the mailbox moved for plain TDrive too). Tests: `tests/fw_host` covers address routing, unmapped ACIA offsets, init/polling and the remap rules.

## 16. Automatic device numbers: the bus scan (done in VICE and on the host, not on hardware)
*Since 0.9.0.35 the TR menu probes the bus before every launch (section 37), so the lazy scan below is only the fallback.*
**Problem.** A unit that claims 8 or 9 hides a physical drive (or SD2IEC, Meatloaf, ...) with the same number: the KERNAL never puts the call on the serial bus. **Rule.** Use the first free numbers from 8 up: SD first, USB second, only for units that are present, unless the user pinned a number with `U0>`.
**Who probes.** Only the 6502 can see the bus. **When.** Not at reset: the Teensy's own IO1 handler owns `$DE00-$DE3F` until the program has been loaded and the TDrive handler takes over (`rsIOHWSelInit`), so a mailbox call during BASIC init would hit the TR's menu registers. The scan is therefore lazy: `TDrive_PreStart()` calls `vio_arm_scan()` (state 1) when some present unit is automatic, and the first LISTEN / TALK / fast-LOAD-open / fast-SAVE-open of the run is answered with the token `STAT = $3C` (SCANREQ) instead of being executed. `vcall` in `patches/tdrive.s` sees it, saves the registers and runs `bus_scan`, then sends the command again.
**The scan** (`bus_scan`, about 100 bytes of the reclaimed tape space): `SCAN` (14) releases the automatic units' numbers and returns how many units need one (0 = skip everything), then for 8, 9, ... `LISTEN` + `SECOND $6F` is sent through the stock KERNAL (the Teensy answers "not mine" for the released numbers); if the KERNAL sets ST bit 7 nobody answers there and `FREE n` (15) hands the number to the next waiting unit; `UNLSN` otherwise. It stops when no unit is waiting (reply 0) or after 30. **Why SECOND:** every drive on the bus pulls DATA low as soon as ATN falls, whatever address follows, so LISTEN alone only fails on a completely empty bus (checked in VICE with true-drive 1541s: LISTEN to an absent number gives ST=0 as soon as any drive is attached, SECOND gives $80). A real drive gets `LISTEN n, SECOND $6F, UNLSN` and nothing in between, which is what `OPEN15,n,15` does anyway. The number being probed lives on the stack (no zero page is free inside a user program); ST, `$A7`, `MBX_ARG`, X and Y are saved and restored.
**Cost.** Nothing at all with no card/stick or both numbers pinned (no request is made); otherwise one failed probe per free number found, so two probes (about 3 jiffies measured in VICE including BASIC overhead, probably much less) plus a few ms per drive that answers. A KERNAL that does not know SCANREQ times out once (about 1 s, `vcall`'s usual limit) on the first call and the defaults stay: the request is made once per run (`scan_state` 1 -> 2 -> 3). An old firmware with this KERNAL never answers `$3C`, so nothing changes.
**User-visible.** `PEEK(56854)` / `PEEK(56855)` ($DE16/$DE17, registers `DEV0`/`DEV1`) give the SD / USB number now (0 = none; since section 37 right from the program's first instruction), `LOAD"$",n` shows it in the header id, and the serial console prints it at start-up. Auto-assigned numbers are never written to EEPROM.
**Known limits.** A device that is not powered yet when the scan runs looks like a gap (it is only probed once per run; a late-starting ESP32 device could end up sharing a number: pin the numbers with `U0>`). Two units never get the same number, and a pinned number is never handed out to the other unit. The first call of the run costs a few ms extra.
**Tests.** `test_vio.py` (SCANREQ is answered once and only to the four transaction starters, nothing is executed meanwhile, released numbers reach the real bus, absent units get no number, pins win over defaults, stray FREE/SCAN are harmless), the firmware glue test (fake KERNAL doing the protocol with fake drives at 8/9: SD 10, USB 11, EEPROM untouched), and VICE twice: no drives (SD keeps 8) and true-drive 1541s at 8 and 10 (SD 9, USB 11, LOAD 8/10 reach the real drives, 12 is `DEVICE NOT PRESENT`).

## 17. D71 and D81 images (done on the host and in VICE)
`d64_t` carries a format (`D64_FMT_D64/D71/D81`) and the engine's geometry and BAM code is table-like instead of 1541-only: `bam_loc()` gives the count byte and bitmap of any track, `dir_track()`, `bam_tracks()`, `next_data_track()`, `chain_limit()` and the header offsets differ per format. **D71** (1571, 70 tracks = two 35-track sides): track 18 header/BAM/directory as a D64 (byte 3 of 18/0 = `$80`), side-2 free counts at 18/0 `$DD-$FF`, side-2 bitmaps in 53/0, track 53 holds no file sectors, allocation 17..1, 19..35, 52..36, 54..70, blank disk 1328 blocks free. **D81** (1581, 80 tracks x 40 sectors): header 40/0 (name `$04`, id `$16`, DOS "3D"), BAM in 40/1 (tracks 1-40) and 40/2 (41-80) at 6 bytes per track from `$10`, directory from 40/3, allocation 39..1, 41..80, blank disk 3160 blocks free. Sub-directories/partitions of the D81 are not supported (the root directory only). The format is chosen from the file size (error-info bytes after the data are ignored) by `d64_open_size()`; `CD:` and `$` recognise `.D64`, `.D71`, `.D81`, and host listings tag them `D64`/`D71`/`D81`. Tests (`test_d71_d81.py`, 28 cases, each run for both formats): files, directory growth to 72 entries, blocks free against `c1541 -list`, write/scratch/rename/disk-full rollback with the BAM identical to `c1541 -validate` after every mutation, format byte-identical to a c1541-formatted image (header, BAM, free count), geometry. One surprise: `c1541` itself refuses to write a 300 KB file to a D71 ("ILLEGAL SYSTEM T OR S"), so fixtures use smaller files.

## 18. Paths in names and `CD` (done on the host and in VICE)
One path syntax for `CD` and for names: `[/]dir/dir/image.d64[/file]`. A leading `/` starts at the card root, `..` (or `_`, the left arrow) goes up (from a mounted image it only unmounts), a component with an image suffix is mounted and ends the walk, any other component is a folder, and a component with `*` or `?` is not entered but is the pattern (`path_walk()` in `tdrive.c`, one host `chdir`/`mount` call per component). The consequences, all by the same rule: `CD:/GAMES/DEMO.D64` and `CD0:...`; `LOAD"$/GAMES/DEMO.D64",8` mounts and lists the image; `LOAD"$GAMES/",8` lists a folder; `LOAD"$/GAMES/DEMO.D64/S*",8` lists matching files of the image; `LOAD"GAMES/DEMO.D64/START",8,1` and `SAVE"/X.D64/NEW",8` work through the path; `LOAD"DEMO.D64",8` with nothing mounted mounts it and returns its directory (the SD2IEC convention). With an image mounted a bare name is always a file inside the image (`CD:_` leaves it; since 0.9.0.27 a `/` inside a name is literal there, and only a leading `/`, a component with an image suffix or `..` makes it a path). **Listings only list:** a directory listing by path (`$/GAMES/G.D64`, `$GAMES/`, `LOAD"G.D64"`) restores the folder and image selected before when its channel closes (`host.push` before the walk, `host.pop` on close; `restore_ch` per unit; the glue keeps the `/.tdrive` sidecar untouched meanwhile). `$==path` (also `$:==`, `$0:==`; a single `=` is the CBM listing modifier `$=T`, `$=P` and stays a pattern) does the walk for good, like `CD`, and lists. A *file* loaded through a path (`LOAD"GAMES/G.D64/START"`) also keeps the selection, because the program usually goes on to load more from the same image (`pop` with `out == NULL` drops the snapshot). Without the push/pop callbacks (old hosts) paths select for good. A path with nothing after the image shows the directory, so the "file" a LOAD of an image returns is its directory listing. Names can be up to 63 characters (the command buffer); the 16-character limit applies to the file name after the walk. `CD` also now accepts several components in one command. `UI`/`UJ`/`U9` answer `73,TRTDRIVE V1.0,00,00` and close all channels (works with nothing mounted), `UI+`/`UI-` are accepted, block commands (`U1` ...) give `31` instead of silently succeeding.

## 19. Alternative considered: RAM vectors + an Ultimax-banked handler (not built)
The TR+ author suggested avoiding a KERNAL replacement: point the KERNAL's RAM vectors (`$0314-$0333`) at a small stub in IO1/IO2 space, which banks in an Ultimax image holding the real handler, then banks out and returns, leaving no trace. It would run on the original TR as well as the TR+, which cannot serve a KERNAL replacement. We did not take this route, because it would cover less and cost more.

**What it would do**
* Cover the file-level API that goes through the vectors: `OPEN CLOSE CHKIN CKOUT CHRIN CHROUT GETIN CLALL LOAD SAVE`. That is enough for BASIC and for programs that use the standard KERNAL file calls.
* Need no ROM patch, so it also works on the original TR.

**What it wouldn't do**
* **Direct serial calls.** `LISTEN TALK SECOND TKSA CIOUT ACPTR UNLSN UNTLK` are plain `JMP`s into ROM, not vectored. Disk utilities, copiers and custom loaders that call them directly would bypass the hook. Our patch hooks at this level, so everything above it works unchanged. A vector hook has to reimplement or wrap the whole file layer (logical-file tables, current-device state, `STATUS`, `CLALL`) and forward real devices to the original routines.
* **The bus scan.** Automatic device numbers (16) probe with `LISTEN` + `SECOND`, a serial-level operation.
* **Persistence.** `RESTOR` (RUN/STOP-RESTORE), a reset, or a program installing its own LOAD/SAVE vectors removes the hook, so something would have to re-install the vectors. A patched ROM survives all of these.
* **Fast LOAD/SAVE.** Ultimax mode shows RAM only at `$0000-$0FFF` (plus ROML `$8000` and ROMH `$E000`), so a banked-in handler cannot write a loaded file to `$0801` or anywhere else above `$0FFF`. The block-copy loop would have to run in normal mode from the 512 bytes of IO code, which is what the `$DF00` window already does, so the Ultimax image adds little.
* **Interrupts.** While Ultimax is banked in, the IRQ/NMI/reset vectors come from ROMH, so the stub must disable interrupts or the image must carry its own trampolines.

**Possible follow-up (not started):** a reduced "plain TR" mode for the vectored calls only, reusing the `d64/` engine and mailbox registers unchanged, with only a new 6502 side. Whether it is viable depends on whether the original TR can re-apply the vectors after a reset or RESTORE without patching ROM.

## 20. Changing the disk from outside while a program runs (remote control; done on the host, builds with the real toolchain, not on hardware)
The C64 side has no way to ask for a different disk without BASIC, and an on-screen menu would have to save and restore the VIC state, so the choice is made over the TeensyROM's remote-control port (TCP 2112, also the USB serial port) instead.

**Commands** (`SerUSBIO.ino`, tokens in `Common_Defs.h`; both sit in the "allowed while busy" switch of `ProcessCommand()`, because every other command answers `Busy!` while an IO handler other than the TR menu runs):
* `TDriveGetToken 0x64E3`: `Drive(1)` (USB = 0, SD = 1, as the file commands). Reply `AckToken` + one JSON line `{"unit","storage","device","fixed","mounted","writable","path","cwd"}`, or `FailToken` + a text line.
* `TDriveSetToken 0x64E4`: `Drive(1)`, then a null-terminated image path on that card (`/dir/IMAGE.D64`; empty = unmount). Reply as for get (the state after the change).
* With the TDrive (or TDrive+SwiftLink) handler active they work on the live drive. With the TR menu showing (0.9.0.12) they work on the card instead, see below. File names come back lower-cased (names go through PETSCII), folder names as they were given; FAT does not care.

**Quiet point.** The set command runs in the main loop between polls, so it never splits a mailbox command. It then waits (calling `PollingHndlr_TDrive()` itself, so the C64 keeps being answered) until `TD_Quiet()`: 40 ms without a mailbox command and no open bus transaction or fast LOAD/SAVE, or 1 s without any mailbox activity at all (whatever was open has been abandoned). After 3 s without a quiet moment it gives up with "C64 is busy with the drive". A missing or non-image path is rejected *before* anything is touched, so a typo leaves the current disk mounted; a mount that fails after the check puts the previous image back.

**What the swap does.** It is `CD:` for the unit: `tdrive_close_unit()` closes every channel on the unit while the old image is still open (an open write file is closed properly there; until 0.9.0.69 the channels were closed after the new image was opened, so such a file's last block, BAM and directory entry went into the new image), then the mount and `tdrive_attach()`, which resets the status channel to `00, OK`. The channel pool lives on the Teensy, so nothing has to be cleaned up on the 6502; a program that keeps a file open across a swap gets errors on it, as with a real drive. The new mount is written to the `/.tdrive` sidecar like any other.

**Browsing (0.9.0.9).** `GetDirectory` / `GetDirNDJSON` (what `trls` sends) are also let through while TDrive runs, so a client can find an image to mount. They are held back until `TDrive_RemoteQuiet()` (the same wait as the swap) says the drive is quiet; if the C64 keeps the drive busy for 3 s the client gets `FailToken` + "C64 is busy with the drive". The listing itself is upstream's `GetDirectoryCommand()` and runs to the end without polling the mailbox, so a C64 command arriving mid-listing waits for it: keep pages small (`trls` pages by 200) and watch for time-outs on hardware. Every other file command still answers `Busy!`.

**With the TR menu showing (0.9.0.12; host-tested only).** Nothing is mounted then (the handler only runs while a program does), and the commands used to answer "TDrive is not running". What a unit will mount at the next start is its `/.tdrive` sidecar (section 14: written on every mount, read in `TDrive_PreStart()` unless the launch comes from a disk image opened in the menu), so get and set work on that file: `TDrive_RemoteIdleStatus()` reports the remembered image (JSON as above plus `"running":false`; `device` is the fixed number from EEPROM or 0 = automatic; `mounted` is false when the file or image is gone) and `TDrive_RemoteIdleSet()` checks the image like the live set (62 / 74 / 33) and rewrites or removes the sidecar. No mailbox, no quiet wait, no handler state. The USB unit waits for the stick as the other remote commands do (`USBFileSystemWait()`).

**Paths (0.9.0.12).** The TR menu hands USB paths over as `//NAME.D64`; `TD_MountPath()` and the sidecar reader collapse repeated slashes, and `TD_PathFor()` no longer doubles the slash after a root `cwd`, so `trvdrive` shows `/NAME.D64` for both units.

**Not done:** a firmware-to-6502 "disk changed" flag or generation counter (nothing on the C64 side needs it yet), the other file commands while a program runs (still refused as busy), and the freezer integration (the Alt button is section 22). Client: `trvdrive` in the `teensyrom-rcp` tools.

## 21. Direct sector access: buffer channels, U1/U2, B-P, B-A, B-F (0.9.0.16; done on the host and in VICE, not on hardware)

Programs that read or write raw sectors (disk editors, copiers, save routines of some games) use buffer channels. On a real drive `OPEN n,8,n,"#"` takes a 256-byte buffer, and commands on channel 15 move whole sectors in and out of it. All of it is plain serial-bus traffic, so it is handled in `tdrive.c` like the other DOS commands, with no 6502-side change.

| Command | Here |
|---|---|
| `OPEN n,d,n,"#"` | channel mode 5. The buffer shares the union with the file/directory state of a slot (`u.b`: pointer + 256 bytes), so a slot costs no more RAM. Zero-filled on open. A `#2` style request for a particular buffer number is accepted and ignored. Takes a slot from the same pool of `TD_NSLOT` as files (error 70 when none is left). |
| `U1:ch d t s`, `UA:` | read track/sector into the buffer of channel `ch`, buffer pointer to 0. The drive number is ignored; the numbers can be separated by any non-digit (`,` space `:`). |
| `U2:ch d t s`, `UB:` | write the buffer to the sector. |
| `B-R`, `B-W` | **same as `U1` / `U2`.** The real `B-R` treats the first byte of the buffer as an end-of-data count; no emulator of note does, and programs that care use `U1`. |
| `B-P:ch,pos` | buffer pointer (low 8 bits). |
| `B-A:d t s` / `B-F:d t s` | mark a sector used / free in the BAM (works on D64, D71 and D81 BAM layouts, through the same `bam_load`/`bam_store` as file writes). `B-A` on a used sector answers `65,NO BLOCK,t,s` with the next free sector (0,0 when the disk is full) and changes nothing. |

Reading a buffer channel returns bytes from the pointer to 255 and flags EOI on byte 255. Writing (PRINT#, bytes after `LISTEN`/`SECOND $6n`) stores at the pointer and silently drops what does not fit. Errors: `70` no such buffer channel (or channel is not a buffer), `66,ILLEGAL TRACK OR SECTOR,t,s` for a sector outside the image geometry (D64 35/40 tracks, D71 70, D81 80), `30` too few numbers, `21`/`25` transfer failures, `26` write to a read-only image, `31` for any other `B-x`. Commands need a mounted image (`74` otherwise, as for the other DOS commands).

The library side is `d64_block_read/write/alloc/free` in `d64.c`: raw sector transfers go straight to the image callbacks, so a `U2` to a file's sector is not seen by a file channel that has already buffered it, as on a real drive.

**Not emulated:** memory commands (`M-R`/`M-W`/`M-E`, used to detect the drive type and to upload drive code), user jumps `U3`-`U8`, `B-E`, error bytes in `.d64` images (no 21-29 errors from the image), GCR-level access. Fast loaders and copy protection that rely on drive code cannot work.

## 22. Switching disks with the Alt button (0.9.0.17; done on the host and as a 6502 routine under py65, not on hardware)
An alternative to `trvdrive` that needs no computer: the TR+'s Alt button cycles through a list of images kept by the user.

**Lists.** One file per drive, `/tdrive-config.txt` in the root of the SD card (unit 0) and of the USB stick (unit 1). One image per line, `path, colour, flashes`: the path starts with `/` and is on that drive (no `sd:` / `usb:` prefix), colour is 0-15 (C64 border colour, default 1), flashes 0-20 (default 1; 0 = silent). `#` lines, blank lines and lines that do not start with `/` are skipped; the two numbers are taken from the right, so a path may contain a comma. There is no JSON parser in the firmware, hence a line format. Read at every press (the file is small: 2 KB, 32 entries), so editing it on a PC needs no restart.

**Taps.** One tap acts on the SD list, two taps within 1 s on the USB list; a single tap therefore acts 1 s after the press, a double tap at once. The tap counter is fed by `SpecialBtn_TDrive()` (called from `loop()`), the work is done from `PollingHndlr_TDrive()`.

**Choosing.** The entry after the mounted image (compared case-insensitively with the entry paths), wrapping; with nothing mounted, or a mounted image that is not in the list, the first entry. Entries whose image has vanished (or is not a disk image) are skipped; the mount itself is `TDrive_RemoteSet()`, so it waits for the quiet point (section 20), closes the unit's channels and rewrites the `/.tdrive` sidecar. If the C64 never lets go of the drive, or nothing in the list is usable, the current disk stays.

**Feedback.** (Until 0.9.0.63; since 0.9.0.64 the Teensy writes `$D020` itself by DMA under every handler, section 58.) The Teensy cannot write `$D020`, so the KERNAL does it: a new mailbox register `BORDER` (`$DE18`, `VIO_BORDER`) holds a request (`$80` idle, `$C0|c` set the border to c, `$B0` remember the border colour, `$D0` put it back; exact values only, `$DE` is what a late answer returns). `irq_border` (`patches/tdrive.s`, 37 bytes in the reclaimed tape space) replaces the `JSR $FFEA` (UDTIM) in the IRQ routine at `$EA31` (the operand at `$EA32` is retargeted; `tools/build.py` refuses a ROM without that `JSR`), reads the register twice, acts on it and ends in UDTIM (`$F69B`). The colour is remembered in `$9C`, a tape-only zero page byte. The sequencer on the Teensy (`TD_FlashPoll()`) sends SAVE, waits 100 ms, then per flash SET (250 ms) and RESTORE (750 ms; 100 ms after the last one) and ends with `$80`. A new press during a running sequence first restores the colour, then starts the new one. The error flash (no card or stick, no or bad list, nothing usable, drive busy) is red, 100 ms on / 100 ms off, ten times (2 s).
Limits: nothing flashes under a program that masks the KERNAL IRQ or replaces its handler without chaining to `$EA31`, or if the program owns `$D020` itself (the switch still happens); a program using `$9C` loses it for the length of a flash. Before the mailbox is live (BASIC init, TR menu handler) the routine reads whatever the menu's register 24 returns, which only matters if that is exactly `$B0`, `$D0` or `$C0-$CF` twice in a row.

**Wiring.** The Alt button's action is a TR setting (`rwRegPwrUpDefaults2`, bits 5:3: AutoLaunch, Pause, TR menu, Reboot, None; `SetUpMainMenuROM()` points `fSpecialBtnChange` at the matching function whenever the menu is entered). `InitHndlr_TDrive()` takes the button over only when the setting is **None**, so a chosen action is never overridden; the menu setting is the opt-in. (A sixth "TDrive" entry would need the 6502 menu changed.) Takes effect for any program launched with the TDrive handler (also TDrive+SwiftLink).

## 23. TDrive Config.prg and the host text channels (0.9.0.18; firmware and channels done on the host, the program run in a 6502 simulator; works on hardware since 0.9.0.35, owner 2026-10-30)
**Why a channel.** A C64 program can list the card (`$/path/`) and mount (`CD:`), but cannot read or write a plain host file such as `/tdrive-config.txt`, and the mounted-image path is not shown by any listing. Two new channel names fill the gap, handled in `tdrive.c` (`open_hostfile()`, channel modes 6 / 7) and implemented by four optional host hooks (`hf_open` / `hf_read` / `hf_write` / `hf_close`, `IOH_TDrive.c: TD_Hf*`):
* `OPEN n,d,n,"!CONFIG"` reads and `"!CONFIG,W"` rewrites the unit's `/tdrive-config.txt` (section 22; a write replaces the file, a read of a missing file gives status 62).
* `OPEN n,d,n,"!STATE"` (read only; `,W` gives 26) returns three lines: the mounted image's path (empty when none), the folder, and (since 0.9.0.40) the TR menu's seven colour references as hex digits (`IO1[rwRegColorRefStart..+6]`, which the Teensy keeps after the menu hands over to the TDrive handler: background, border, banner, time, option, sources, name; `044A7ED` with the menu's defaults).
Text crosses as PETSCII with CR line ends; the glue converts to ASCII with LF (a CRLF file reads with single CRs). The channels move 64-byte chunks (`TD_HFBUF`); a read flags EOI on the very last byte (the next chunk is fetched one byte early). The host keeps one such file open at a time: opening another closes the first. File names go through the same upper/lower mapping as paths (section 14), so a list saved by the program has lower-case paths (FAT does not care).

**The program.** `util/tdconfig.s` is machine code (first written in BASIC V2, rewritten because reading the list and the browser listings byte by byte through `GET#` and BASIC strings was slow): `tools/make_util.py` assembles it like TDCOPY, `make util` writes `build/util/TDrive Config.prg`, loads at `$0801` with a `SYS` stub, buffers are BSS at `$2000-$4FFF` (`$2200-$51FF` since 0.9.0.74). Run it from the TR menu with the TDrive handler. It reads the device numbers from `$DE16/$DE17` (under the agent `$DF06/$DF07`, section 63), which the TR menu's bus probe (37) settled before the launch (until 0.9.0.35 it made one bus access first so the lazy scan of 16 had run); with neither present it says so and ends. A 40-column screen: two lines showing what each drive has mounted, the current list (SD or USB) with the mounted entry marked `*`, each entry with its colour (a reverse block in that colour, plus the number) and flash count; keys: cursor up/down, RETURN mounts the entry (`CD:path`), `B` browses the card for any image and mounts it, `U` unmounts, `A` adds (browser, then colour and flashes), `E` edits (path, `?` browses for it, colour, flashes), `D` deletes (asks), `+` / `-` move an entry down / up, `T` switches between the SD and USB lists, `R` re-reads everything (the Alt button may have switched the disk), `Q` goes back to the TR menu (37). Every change to a list is written at once. Comments and other lines of the file are kept in place; only lines starting with `/` are entries. At most 32 entries and 2000 bytes (what the firmware reads). The line editor (path, colour, flashes) takes any key from 32 to 94; the left arrow cancels. The screen is in the lower-case character set (`CHR$(14)`, and `CHR$(8)` so Shift+C= cannot switch it back): paths show as they are on the card, the messages in mixed case. The `PS` macro swaps the case of the letters in its strings at assembly time (`'a'-'z'` to `$41-$5A`, `'A'-'Z'` to `$C1-$DA`); the strings for the drive (`CMDS`, the types table) are left as they are, and the types are shown in capitals by `fchu`.
**Colours (0.9.0.40).** The program takes the TR menu's theme from the third `!STATE` line (all seven digits or none; a firmware without the line leaves the menu's defaults in `THEME`) and draws as the menu does: border and background from it, a reverse banner across row 0 (its 40th column is stored straight into screen and colour RAM, since printing it would link rows 0 and 1), keys in reverse in the option colour followed by their meaning in the sources colour (`KEY` / `KEYS` macros), labels in the sources colour, paths and names in the name colour, the cursor marks in the option colour, messages and the Alt gesture in the time colour. Screen strings select a colour with the bytes 3-7 (`C_BAN`..`C_NAME`, colour reference + 1), which `fch` turns into a store to `$0286` instead of printing; an entry's own colour block is set the same way, so the colour codes table went.
**Inside.** The file is kept as text (`TXT`, 4 KB, lines ending in CR, at most 119 lines of 255 characters) with an index of its lines; the entries point into it. A change (one line replaced, removed, swapped with another, or added) rebuilds the text into a second buffer, copies it back, re-indexes and re-parses, then writes the whole file; over 2000 bytes it is kept on the screen but not written (`LIST TOO LONG TO SAVE`). All output goes through one routine that writes fixed-width fields (the BASIC `left$(x$+sp$,39)` padding) and clears the screen editor's quote mode after each character, so a `"` in a path cannot turn the colour codes after it into characters.
**Browser.** Lists `$/folder/` (a listing by path leaves the mounted image alone) and parses the BASIC listing: only folders and `.D64/.D71/.D81` are shown (the host listing hides dot files; since 0.9.0.47 long names appear by their alias, section 44).
**Things this had to respect.** Closing channel 15 closes every channel of the unit (as on a real drive), so the program keeps one command channel open per drive (logical files 15 and 14) for the whole run and only closes them at the end. `FOR` always runs its body once (all loops that can be empty are guarded). Variables are distinct in their first two characters, and the tokenised program was checked for keywords hiding in names.
**Tests.** `tests/test_tdconfig.py` runs the assembled PRG in py65; `tests/c64_sim.py` answers its KERNAL calls (OPEN/CHKIN/CHRIN/CHROUT/GETIN/PLOT/LISTEN/SECOND...: a screen with cursor addressing and scrolling detection, scripted keys, CHRIN answering CR while ST is not 0, writes reaching the drive at UNLISTEN) against a model of the drive that follows `tdrive.c`; the screen model knows both character sets, and a write of `VIO_MENU` to `$DE10` ends the run ("menu"). That checks the program's logic, screen layout and keystrokes, **not** the real KERNAL's screen editor or timing; `make test` runs it (skipped without py65). The channel code itself is tested in `tests/test_vio.py` (`test_host_text_files`) and `tests/fw_host` (real files, PETSCII/ASCII, chunking).

## 24. Copy: `C:new=old[,old2...]` (0.9.0.19; done on the host, not in VICE or on hardware)

`OPEN 15,8,15,"C:NEW=OLD"` copies a file on the mounted image; `"C:NEW=A,B,C"` joins up to 8 files into one, byte after byte (two PRGs joined keep the second load address in the data, as on a real drive). Drive prefixes (`C0:NEW=0:OLD`) are accepted and ignored, and each source is a pattern (its first match). The new file gets the type of the first source; locked flags are not copied.

`d64_copy()` in `d64.c` checks every source before anything is written (`62` and no new file if one is missing; `63` if the new name is taken), creates the new file and streams the sources through a 64-byte buffer. A disk full (`72`) or a broken source chain removes the partial copy, so a failed `C` leaves the disk as it was. The second lookup of each source skips the new file's own entry, which could otherwise match a source pattern (it can take a freed directory slot ahead of the source). Errors: `34` no `=` or an empty name, `33` a wildcard in the new name or more than 8 sources, `31` for the dual-drive forms (`C1=0`, whole-disk duplicate), `64` for a REL source among several (a single REL source is copied record for record, see 25).

**Not done:** copying between the two units (`TDCOPY` does that, through the C64) or from the host file system.

## 25. REL files (0.9.0.20; done on the host, not in VICE or on hardware)

Relative files hold fixed-length records (1-254 bytes) over an ordinary data chain, with side sectors that index the data blocks so a record can be reached without walking the chain.

| On the C64 | Here |
|---|---|
| `OPEN 2,8,2,"NAME,L,"+CHR$(len)` | creates the file (one data block of empty records + side sector 0; on a D81 also the super side sector), or opens it if it exists. The length byte is taken raw, so `CHR$(44)` (",") or `CHR$(82)` ("R") are lengths, not syntax. A length that differs from the file's: `50`. `,L` on a file of another type: `64`. Without a length and no such file: `62`. Length 255: `33`. |
| `OPEN 2,8,2,"NAME"` | an existing REL file opens as REL whatever mode is asked for. |
| `PRINT#15,"P"CHR$(96+ch)CHR$(lo)CHR$(hi)CHR$(pos)` | record `lo+256*hi` and byte `pos`, both from 1 (0 means 1); `hi` and `pos` may be left out. Handled before the command's CR/LF are stripped, since the bytes are binary (13 is a record number like any other); bytes after the fifth are ignored. A record past the end answers `50,RECORD NOT PRESENT` (a write then makes it); `pos` past the record length: `51`. |
| `PRINT#2,...` | one LISTEN session = one record: bytes go in from the position, the rest of the record is zero-filled at `UNLSN`, then the next record is current. More bytes than the record holds: `51,OVERFLOW IN RECORD`, the excess is dropped. Writing past the end grows the file to that record, the records in between empty (`$FF` + zeros), and the last block is filled with whole empty records, as DOS does. |
| `INPUT#2` / `GET#2` | a read sends the record from the position up to its last non-zero byte (at least one byte, so an empty record reads as `CHR$(255)`), with EOI on the last, and moves to the next record. Reading past the last record: `50`, and the read times out. |
| `C:NEW=OLD` | a REL source is copied block for block (same record length, same records). Joining a REL file with others: `64`. |
| `S:NAME` | frees the data blocks and the side-sector chain (on a D81 starting at the super side sector). |

**Layout** (`d64_rel_*` in `d64.c`): directory entry type `$84`, bytes 21/22 the first side sector (D81: the super side sector), byte 23 the record length, the block count includes the side sectors (and the super side sector). A side sector holds a link, its number in its group (0-5), the record length, the t/s of all 6 side sectors of its group, and 120 data-block pointers; the last one's byte 1 is the index of its last used byte. D64 and D71 files have one group (720 data blocks, then `52,FILE TOO LARGE`). A D81 file has a super side sector (link to the first side sector, `$FE`, then up to 126 group pointers) and its side sectors are linked across groups. `tests/test_rel.py` walks every file the way a drive would (pointers equal the data chain, group lists, block count, record fill) and `c1541 -validate` must leave the BAM unchanged (it re-allocates side sectors, checked by hand).

**Memory:** a REL channel caches one data block (`td_rel_t` fits in the existing channel union, so `vio_t` does not grow). A record that spans two blocks is read and written through that one buffer; sequential blocks follow the chain link, others are found through the side sectors (two sector reads; three on a D81).

**Not done:** the same REL file open on two channels at once does not share the cached block (the second channel can see stale data until the first writes it back, at the end of each record); a `LOAD` of a REL file sends its first record only. Not checked against a REL file written by a real drive.

## 26. Append: `OPEN n,d,n,"NAME,A"` (0.9.0.21; done on the host, not in VICE or on hardware)

`,A` (with or without a type, `"LOG,S,A"`, `"0:LOG,A"`) reopens an existing file for writing at its end: `d64_append()` walks the chain to the last sector, loads it into the write buffer with the cursor after its last byte, and marks the directory entry unclosed (the splat a real drive shows while the file is open); `CLOSE` closes it with the new block count. Missing file: `62`; a REL file: `64`.

The write structure remembers the old last sector, its last-byte index, the old type byte and block count. On a disk full (`72`) during the append, `abort_write()` frees only the sectors added since, restores the old last sector's link and length and the directory entry, so the file is exactly what it was (BAM and directory byte-identical; tested with 3 sectors and with none left). A new file is still removed on a disk full, as before.

## 27. Validate: `V` (0.9.0.22; done on the host, not in VICE or on hardware)

`V` (`V0`) used to be accepted and ignored. `d64_validate()` now rebuilds the BAM the way DOS does: every sector free (D71 track 53 stays all used, as `N` formats it), then the header (D81: and the two BAM sectors), the directory chain, the data chain of every closed file and the side-sector chain of every REL file (on a D81 from the super side sector) are marked used. An unclosed ("splat") entry is deleted without following its chain, so a file left open by a crash stops holding blocks. Sectors marked used by `B-A` but not in any file become free again. The BAM sectors are held in memory (two buffers: D64 18/0; D71 18/0 + 53/0; D81 40/1 + 40/2) and written once at the end; the directory sectors are rewritten only where an entry was deleted. A broken chain is followed as long as its links are legal (at most a disk's worth of sectors). Tracks 36-40 of a 40-track image are not in the standard BAM and are left alone. Read-only image: `26`.

Tested against `c1541 -validate` on D64, D71 and D81 holding a PRG, a SEQ, a REL file (with a second side sector), a scratched entry and a splat, after scrambling the BAM bytes: the BAM sectors come out byte-identical.

## 28. Lock and write protect from the C64: `L:name`, `W-1` / `W-0` (0.9.0.23; done on the host, not in VICE or on hardware)

Commodore DOS has no command for either (on a 1541 the lock flag needs a disk editor, write protect a notch tab). The CMD drives' syntax is the one software knows, so it is used here:

- `L[n]:pattern` toggles the lock flag (bit 6 of the type byte, `<` in the listing) of every closed file matching the pattern (`d64_lock`). `S` already skips locked files. No match: `62`; no name: `34`.
- `W-1` sets `d64_t.ro`, and every write path (`wr()` and the early checks in create / scratch / rename / format / copy / validate / block alloc / lock) then answers `26,WRITE PROTECT ON` as on a read-only image; reading is unaffected. `W-0` clears it, unless the image itself is read-only (`26`). It is not stored anywhere: `d64_open` clears it, so mounting an image (the same one again included) starts unprotected.

## 29. New images: `N:NAME.D64,ID` with nothing mounted (0.9.0.24; host and glue tests, not on hardware)

The agreed design from CLAUDE.md "next steps": with no image mounted, `N:` names a new image file instead of a disk. `N[0]:[path/]NAME.D64[,ID]` (or `.D71` / `.D81`) walks the folders of the path (a leading `/` = the card's root, as in `CD:`), asks the host to create the file, mounts it and writes a blank disk: header and disk name `NAME` (the file name without the suffix, at most 16 characters), ID (`00` when none is given), BAM and the first directory sector. With an image mounted, `N:` formats it as before, even with a `.D64` in the name.

- Host callback `td_host_t.create(ctx, unit, name, size, &disk)`: 174,848 / 349,696 / 819,200 bytes, all zero, in the current folder, then mounted like `mount()` (so the `/.tdrive` sidecar remembers it). An existing file (or folder) of that name: `63`, nothing touched. The glue (`TD_Create`) probes with `exists()` first (FILE_WRITE would create or append), writes 4 KB zero blocks from a heap buffer, removes the file again if a write fails (`72`), and answers `26` if the card refuses the open.
- `d64_format_blank()` is `d64_format()` without the pass that zeroes every sector: the file is already zero, and writing it twice would double the time. The whole command still has to finish inside the KERNAL's mailbox wait (`vcall`, ~65,536 polls, about 1.6 s): a D64 is about what a full `N:` writes (verified on hardware), a D81 is 800 KB, which on a slow USB stick may not make it. **If it does not**, the KERNAL gives up on that one transaction (treats it as "not mine") but the Teensy finishes the job; the status channel then reports the result. On hardware a D81 on a slow (10+ year old) USB stick took about 0.8 s, half the wait (owner, 2026-11-01).
- Errors: `33` no image suffix, a wildcard, an empty or over-long disk name, an ID that is not 2 characters, a path through an image; folder errors as in `CD:`.

Tested in `tests/test_vio.py` (all three formats, `c1541 -validate` leaves each new image unchanged, writable at once, folders, default ID, never replacing) and in the glue host test (`N:MADE.D81` on the stub SD card, read back by `c1541`; a folder path).

## 30. Plain files on the card (0.9.0.25; host and glue tests, not on hardware)

With nothing mounted, the host listing already showed every file of the folder as `PRG`; now a read opens it. `LOAD"GAME.PRG",8` (and `OPEN 2,8,2,"GAME.PRG"`) reads the file itself: the exact name, else `NAME.PRG` when the name has no dot, and a pattern (`"GA*"`) takes the first file in the folder listing that is not a folder or an image. `"DIR/GAME.PRG"` and `"/DIR/GAME.PRG"` walk the folders first (a path through an image keeps meaning a file inside the image); the folder stays selected afterwards, as for a file loaded through an image path.

- Host callbacks `plain_open` (0 / `62`; size out), `plain_read`, `plain_close` (named apart from the `hf_*` hooks of the `!CONFIG` / `!STATE` text channels); the glue keeps one `File` per unit (`TD_PlainOpen` opens with `FILE_READ`, so nothing is created, and refuses folders). Channel mode 9 (`td_plain_t`, fits the channel union) fetches 256 bytes at a time and flags EOI from the file size. One plain file per unit at a time (a second: `70`). Reading only: `SAVE` / `,W` with nothing mounted still answer `74`.
- A pattern is resolved through the host listing callbacks, which share the glue's directory handle with a host listing channel: a `LOAD"PAT*"` while a host directory listing is open on the same unit would end that listing. The KERNAL reads a listing to the end before anything else, so this only matters for programs that interleave the two.

## 31. Folders on the card: `MD:NAME`, `RD:NAME` (0.9.0.26; host and glue tests, not on hardware)

CMD syntax, with nothing mounted: `MD[n]:NAME` makes a folder in the current one (`63` if the name is taken by a file or folder), `RD[n]:NAME` removes a folder if it is empty (`62` no such folder, or a file; `63` not empty, nothing removed). Names may not hold `/ * ? : = , "` or be `.`, `..`, `_` (`33`); no name: `34`. Host callbacks `mkdir` / `rmdir`; the glue checks with `exists()` / a directory open first, since the SD and USB `mkdir`/`rmdir` only say yes or no (a refusal there answers `26`). With an image mounted both answer `31`: on a D81 they would make and remove partitions (1581 sub-directories), which are not supported.

## 32. TDrive+Swift+REU: the drive, SwiftLink and an REU together (0.9.0.28; host tests, VICE, works on a real C64)

A fourth Special IO, `IOH_TDriveSwiftREU` ("TDrive+Swift+REU", `firmware/IOH_TDriveSwiftREU.c`), runs the virtual drive, the SwiftLink / Turbo232 modem and the TeensyROM REU (`IOH_REU.c`, unchanged) at once. Three things were in the way.

- **IO2.** The window used all of `$DF00-$DFFF`, and the REU answers there too (11 registers at `$DF00-$DF0A`, repeated every 32 bytes). The window is now **128 bytes at `$DF80`** (`VIO_WIN`, `VIO_WIN_OFS` in `d64/tdrive_io.h`) for every TDrive handler, so one KERNAL image serves all of them; the combined handler gives `$DF00-$DF7F` to the REU (4 of its 8 register mirrors, enough for software that writes `$DF00-$DF0A`), the plain handlers leave it unanswered. No layout gives the drive 254 contiguous bytes next to the REU, so the cost is the same for any choice: fast LOAD / SAVE move a block in two mailbox calls instead of one. A name of 128 characters or more no longer fits the window: the KERNAL then opens the file through the byte-level path (`open_named` in `patches/tdrive.s` answers "not mine" and the stock code sends the name with `CIOUT`). The engine clamps `LEN` to the window, so an old KERNAL image cannot make it read past it. **KERNAL images built before this change no longer match the firmware: rebuild and re-copy `kernal-tr.bin`.** The shared name copy saved 11 bytes of the reclaimed tape space (666 of 683 used).
- **RAM.** SwiftLink's receive queues take about 355 KB of RAM2, and the REU wants up to 512 KB. But the REU fills its banks from the RAM1 image (`RAM_Image`, 128 KB) first, which nothing uses after a PRG launch (no cartridge), and only then from RAM2, rounding the total down to a power of two. With SwiftLink's queues allocated first, the REU ends up at **128 KB** (a 1700), its status register says so (bit 4 clear), and software that requires 512 KB will refuse it. Below 128 KB `InitHndlr_REU` disables the REU and its registers read as open bus; the drive and SwiftLink keep working. Init order: SwiftLink, REU, TDrive. The firmware build reports about 488 KB of RAM2 free for `malloc` before any handler starts.
- **The bus-snoop hook.** `fBusSnoop` is one pointer. `KernalCheck` sits on it to serve the replacement KERNAL, and an REU command that waits for a write to `$FF00` replaces it with `REU_FF00_W_Check`, which sets it to `NULL` when the transfer starts. Either would stop the KERNAL being served. `IO2Hndlr_TDriveSwiftREU` compares the hook before and after each REU register access: armed, it installs `TDREU_Snoop`, which watches for the `$FF00` write and otherwise calls the displaced snoop (`KernalCheck`), then puts it back after the trigger; cleared (an immediate command, or a new command while armed), it puts the displaced snoop back at once. In the normal case (no `$FF00` wait) nothing changes per cycle; while armed, KernalCheck runs behind one more call.

Also: `TD_IsHandler()` (`IOH_TDrive.c`) lists the TDrive Special IOs for the places that treat them alike (PreStart, remote control, listings while a program runs). `TDriveSwift_Remap()` gives the combined handler to menu programs paired with SwiftLink **or** the REU when it is the default Special IO; with TDrive or TDrive+SwiftLink as the default, REU programs keep the plain 512 KB REU. The alt button: `InitHndlr_REU` points it at "save REU to file", and TDrive takes it for disk switching only when the alt-button setting is "None" (as before). The new enum entry sits after `IOH_TDriveSwift`, so the numbers of the handlers after it (`IOH_Debug`, ...) move by one: an EEPROM default of Debug becomes a different handler.

Tested: `tests/fw_host` (IO2 split both ways, the window at `$DF80`, init and poll order, the alt-button choice, the snoop hand-back through immediate, armed, re-armed and cancelled REU commands, the remap), `tests/test_vio.py` (block sizes, clamping, wrap), the VICE runs (`make test`: every fast LOAD / SAVE now goes in 128-byte blocks; a 127-character name takes the fast open, a 130-character one the byte-level path), and the TR+ firmware build (arduino-cli, teensy:avr 1.61.0). On a real C64 the owner reports it works (2026-10-23). The checks listed for that run: `BUSTEST` (now 128-byte window passes), an REU program (REU-Checker reports 128 KB) while a disk image is mounted, an REU program that uses the `$FF00` trigger, CCGMS over TCP alongside, and the RAM2 free count on the serial console after the three inits.

## 33. Default device 8 for LOAD / SAVE / VERIFY (KERNAL only; VICE, not on hardware)

With the tape code reclaimed, the stock default device 1 for `LOAD"NAME"` only hangs at "PRESS PLAY ON TAPE". The SX-64 KERNAL (no tape port) changes that default to 8, and so do we, the same way: BASIC's LOAD/SAVE/VERIFY parameter routine at `$E1D4` (in the KERNAL chip) does `LDX #$01` at `$E1D9` before `SETLFS`, and `P_E1DA` in `patches/tdrive.s` turns the operand into 8; `tools/build.py` refuses a ROM without that `LDX`. `OPEN` still defaults to device 1 (its own routine at `$E219`), as on the SX-64. The default is the number 8, not "the SD drive": with a real drive at 8 and the SD drive automatically at 9, `LOAD"NAME"` goes to the real drive. No firmware change (no REV bump); rebuild and re-copy `kernal-tr.bin`.

Tested: the `basic` VICE run (`LOAD"SAVEME"`, `VERIFY"SAVEME"`, `SAVE"@0:SAVEME"` with no number, then read back with `,8`).

## 34. TDrive+REU: the drive and a full-size REU (0.9.0.31; host tests and firmware build, not on hardware)

A fifth Special IO, `IOH_TDriveREU` ("TDrive+REU", `firmware/IOH_TDriveREU.c`), runs the virtual drive and the TeensyROM REU (`IOH_REU.c`, unchanged) without SwiftLink. IO1 `$DE10-$DE18` is the mailbox (`$DE00-$DE0F` unanswered, as in the plain TDrive handler), IO2 is split as in section 32 (`$DF00-$DF7F` REU registers, `$DF80-$DFFF` window), and there is no per-cycle callback. Init: REU, then TDrive (the REU sets the alt button to "save REU" and clears `PendingfBusSnoop`; TDrive re-stages `KernalCheck` and takes the button when the setting is "None").

- **Size.** Without SwiftLink's ~355 KB of receive queues the REU's `AllocRAMBanks` takes the 128 KB RAM1 image and 48 banks (384 KB) from the RAM2 heap, which has about 488 KB free before a handler starts: the full **512 KB** that upstream's REU allows (`MAX_REU_BANKS` = 64; status bit 4 set, a 1764/1750-class REU). The TDrive state (`vio_t`, the config buffers) is static `DMAMEM`, already out of that free count, so the drive costs the REU nothing. Bigger than 512 KB would need upstream's `MAX_REU_BANKS` and its PSRAM/SD back ends, and RAM2 does not have it anyway.
- **Shared code.** The IO2 split and the `fBusSnoop` hand-back (`TDREU_Snoop`, `tdReuBase`) moved from `IOH_TDriveSwiftREU.c` into `IOH_TDriveREU.c` as `IO2Hndlr_TDriveREU`; TDrive+Swift+REU now uses that handler (same code, renamed). `IOHandlers.h` includes `IOH_TDriveREU.c` right before `IOH_TDriveSwiftREU.c`.
- **Remap.** `TDriveSwift_Remap()` now gives menu programs paired with the REU the TDrive+REU handler whenever the default Special IO is any TDrive one, TDrive+Swift+REU included (before: TDrive+Swift+REU with its 128 KB REU when that was the default, the plain REU without the drive otherwise; the reason, "the combined one is smaller", is gone). SwiftLink programs are unchanged: TDrive+Swift+REU when that is the default, TDrive+SwiftLink otherwise. `TD_IsHandler()` lists the new handler.
- **List order.** The enum and table entry sits after `IOH_TDriveSwiftREU` (under `Fab04_REU`), so the stored index of the four existing TDrive entries stays, but Kernal Replace and Debug move down by one again: a stored default of Kernal Replace now selects TDrive+REU. (Since 0.9.0.71 every TDrive entry comes after upstream's last one, GeoRAM, and upstream's keep their stock indices.)

Tested: `tests/fw_host` (wiring, IO1 split, init and poll order, the alt-button choice, the `$FF00` snoop hand-back through the shared handler, the remap for every default), the full `make test`, `git apply --check` on pristine upstream `5728ddc9`, and the TR+ firmware build. Not run on hardware: check that REU-Checker reports 512 KB with TDrive+REU while an image is mounted, an REU program with the `$FF00` trigger, and the RAM2 free count on the serial console after init.

## 35. Bad sectors from the image's error table (0.9.0.32; unit and glue host tests, not in VICE or on hardware)

Disk copiers and VICE store a copy-protected disk's read errors as one byte per sector after the data: 683 bytes after a 35-track `.d64` (175,531 bytes), 768 after a 40-track one (197,376), 1,366 after a `.d71` (351,062), 3,200 after a `.d81` (822,400). The files were already accepted, but the table was ignored. Now `d64_t.errtab` points at it, and `rd()` (every sector read the engine makes) checks the sector's byte after fetching the data:

| byte | 0, 1 | 2 | 3 | 4 | 5 | 6 | 9 | 11 | 15 | 7, 8, 10, other |
|---|---|---|---|---|---|---|---|---|---|---|
| DOS error | none | 20 | 21 | 22 | 23 | 24 | 27 | 29 `DISK ID MISMATCH` | 74 `DRIVE NOT READY` | none (25 / 26 / 28 are write errors) |

A read error returns `D64_E_BADSEC` and stores the first one in `d64_t.bad` / `bad_t` / `bad_s`. The sector's data is still in the buffer, as in VICE (on a 1541 that is true for `23`, not for errors where the sector never arrives; a protection that checks the buffer contents after `20`-`22` would see the image's bytes). Most engine paths collapse errors to `-1`, so the drive layer (`read_err()` in `tdrive.c`, also reached from `err_from()` for `D64_E_IO` / `D64_E_BADSEC`) puts the stored code and sector on the error channel and clears it, else it reports what it did before (`21` for `U1` and REL reads, `74` otherwise). Each `LISTEN` / `TALK` to the unit clears a stored bad sector that some earlier step read and did not report (the clean-up reads of a failed write, a host-side read), so it cannot turn up on an unrelated operation.

What a bad sector does:
- `U1` / `B-R`: the status channel says e.g. `23,READ ERROR,17,00`; the buffer holds the image's data.
- A file read (`GET#`, byte-level `LOAD`): bytes up to the bad sector, then a time-out (`ST` bit 1); the status channel names the sector. A bad first sector sends nothing, so `LOAD` says `FILE NOT FOUND` as on a 1541. The fast `LOAD` ends the load at the bad sector with `ST` = `$42` (EOI + time-out; the KERNAL ends the load normally, and a program can check `ST`).
- The directory or the BAM: the listing stops at the bad directory sector; `OPEN` / `SAVE` / `S:` etc. fail with the sector's error, nothing is written.

Not emulated: write errors (a write to a bad sector succeeds and the sector still reads as bad, while on a 1541 rewriting a sector with `23` repairs it; `N:` does not clear the table either), `29` from an ID that differs from the header's (only the table's `11`), and anything that depends on timing, GCR or the drive's memory (no `M-R`/`M-E`).

**Firmware:** at mount, `TD_LoadErrTab()` (`firmware/IOH_TDrive.c`) reads the table (one 683-3,200 byte read) and keeps a `malloc` copy (RAM2 heap) only if a byte in it is a read error, so the usual all-`01` table costs nothing and a bad sector costs no extra card access; unmount frees it. No memory: the image mounts without the table. The memory backend (`d64_open_mem`, tests and the VICE mock) points `errtab` into the image.

Tested: `tests/test_tdrive.py` `BadSectorTests` (table offsets for every size, the byte-to-code map, `U1` status and data, a `LOAD` that stops at a bad third sector, a bad first sector, a bad directory sector, a bad BAM failing a `SAVE` with the image unchanged, no stale error, a D81), `tests/test_vio.py` (fast `LOAD` ends with `ST` = `$42` and the bus is clean afterwards), and `tests/fw_host` (an SD image with a bad sector keeps its table and reports `23,READ ERROR,17,00`; an all-OK table is dropped; unmount frees it).
## 36. CMD path syntax (0.9.0.33; unit tests, not in VICE or on hardware)
CMD drives (and sd2iec, which copies them) write a path in front of the name: `[n][path]:name`, the path `//` for the root, `/a/b/` relative, ending in `/` before the colon, `[n]` a partition number. Our own syntax (section 18) puts the path in the name: `/a/b/name`, a leading `/` = root. The two meet only at a single leading `/`, which CMD reads as "here" and we read as the root, and only CMD has the colon form. The rule: **a path before a colon is CMD; anything after the colon, and a name without a colon, is ours**. So `CD:/GAMES` and `LOAD"$/GAMES/G.D64"` keep their meaning (documented and used on hardware), and the CMD forms work as on a CMD HD.
- `cmd_path()` in `tdrive.c` rewrites `[n]/path/:rest` into our syntax by dropping the first `/` (`//a/` -> `/a/`, `/a/` -> `a/`; `/` alone -> nothing) and appending the rest (adding a `/` when the path did not end in one, `N//SUB:X.D64`). The colon must come before any `,` (OPEN modifiers stay after the name). Callers: `parse_open` (names; a non-empty CMD path is always a path, also with an image mounted, where a bare `a/b` would be a file name), `open_dir` (`$//GAMES/:*`, `$0/SUB/:A*`; still only lists, restored on close), `N` with nothing mounted.
- `CD` without a colon reads CMD: `CD/FOO` and `CD/FOO/BAR` relative, `CD//FOO` root, `CD/` the current folder (before: the root). `CD_`, `CD:_`, `CD:..`, `CD:/` unchanged.
- `MD`/`RD` take a CMD path (`MD//GAMES/:NEW`, or `MD/GAMES/NEW` with the name after the last `/`): the folder is walked between host `push` and `pop`, so the current folder stays; a path into an image or ending on a pattern is `33`.
- Not done: paths in `C:`, `R:`, `S:` (CMD allows them), `CP`/`G-P`/`$=P` (no partitions here: two units are two devices), wildcards inside a `CD` path component (sd2iec takes the first match), the 1581 `/` partition command (needs D81 partitions in the engine), CMD-style subdirectories inside `.DNP` images (a separate change).

Tested: `tests/test_vio.py` (`test_cmd_*`: every CD form, names relative and from the root, inside a mounted image, SAVE through a CMD path, listings by CMD path restoring the selection, MD/RD with and without the colon, refusals, `N` with a path).

## 37. The TR menu probes the bus before the launch, and the way back to it (0.9.0.35; host tests, the probe routine in VICE with true-drive 1541s; works on hardware, owner 2026-10-30)
**Why.** With the lazy scan (16) `$DE16/$DE17` hold the defaults until the program's first disk access, so a program that reads them first (TDCOPY, TDrive Config, anything written against our registers) had to make one bus access of its own. Only the 6502 can see which numbers real drives hold, and the mailbox is not live before the program runs; but the TR menu's own code runs right before every launch and can probe.
**Where.** Every PRG start from the menu goes through `XferCopyRun` in `MainMenu.asm` (remote launches, hot keys, auto-launch and "Exit to BASIC", which is a PRG item, included). Its first step is `rCtlKERNALPreStartWAIT`: the Teensy runs `KERNALPreStart()` while the C64 waits, which for a TDrive Special IO hooks the replacement KERNAL (`InitHndlr_KERNALReplace_PreStart`) and then runs `TDrive_PreStart()` (units attached, images mounted). The replacement KERNAL is served from the moment PreStart hooks it, so the probe has to hold it back.
**Protocol (no new menu registers or codes).** The menu clears `rwRegScratch` before PreStart. When some present unit has an automatic number, `TDrive_PreStart()` ends with `TD_ProbeBegin()`: `vio_probe_begin()` releases the automatic numbers (as `SCAN`, and marks the scan done so no SCANREQ follows), the count of waiting units goes to `rwRegScratch`, and `fBusSnoop` is saved and cleared, so the C64's own KERNAL is back while the probe runs (the replacement's serial hooks would talk to a mailbox that is not live in the menu). The menu then runs `TDriveProbe` (`firmware/tdrive_probe.asm`, inserted by `tools/make_tr_patch.sh`): for 8 to 30, `LISTEN` + `SECOND $6F` (+ `UNLSN` when a drive is there) through `$FFB1/$FF93/$FFAE`, as `bus_scan` does; each number nobody answers goes to `rwRegScratch` with another `rCtlKERNALPreStartWAIT`. The patched `KERNALPreStart()` first calls `TDrive_ProbeStep()`: while a probe runs, a nonzero `rwRegScratch` is a step (`vio_probe_free()`, as `FREE`), answered with the count still waiting; `$FF` (the menu ran out of numbers) ends it too. At 0 `TD_ProbeFinish()` puts `fBusSnoop` back (HIRAM state unknown, as PreStart leaves it). The menu reads the answer and stops at 0.
**Safe by construction.** A TeensyROM without TDrive never writes `rwRegScratch` in PreStart, so the same menu image skips the probe there. A launch whose first PreStart finds a probe still marked as running (a reset in the middle of one) drops it and starts afresh (`rwRegScratch` = 0 is never a step). If the handler starts with the probe unfinished (not with this menu), `InitHndlr_TDrive()` restores the numbers, re-arms the lazy scan and leaves the hook to `InitHndlr_KernalReplace()`. Both numbers pinned, or no card and no stick: no probe at all. The lazy scan stays for KERNAL images on other launch paths.
**Cost.** The same probes as the lazy scan, now during the "running..." dots before the launch instead of on the first disk access: a few ms per drive that answers, one PreStart round trip per free number found (two, usually).
**Back to the menu.** Mailbox command `VIO_MENU` (16): `vio_poll()` answers OK and sets `menu_req`; `PollingHndlr_TDrive()` takes it (`vio_take_menu()`), writes back any unsaved image (`TD_Flush`) and sets `BtnPressed`, so `loop()` does what the menu button does (`SetUpMainMenuROM()`, reset into the menu). TDrive Config sends it on `Q` with interrupts off, after closing its files; with no answer within about a second (or no reset within about 4 s) it returns to BASIC as before. Other programs can do the same: `POKE 56848,16` (`$DE10`).
**Tests.** `tests/test_vio.py` (`vio_probe_begin/free`: numbers, pins, absent units, no SCANREQ afterwards; `VIO_MENU` answered and reported once); `tests/fw_host` (PreStart asks for the probe and unhooks the KERNAL, each step, the end marker, the KERNAL hook restored, a new launch after an unfinished probe, no probe with pins; `VIO_MENU` sets `BtnPressed`; the lazy-scan tests run the fallback path); `tests/menuprobe_vice.py` (`make test-menuprobe`): the routine itself, assembled with ACME into a harness that does what `XferCopyRun` does, in VICE with the stock KERNAL and true-drive 1541s at 8 and 10, the Teensy side played over the real drive model: offers 9 and 11 (SD 9, USB 11), a pin, no probe when not asked (also the stale-`rwRegScratch` case), and every number up to 30 then `$FF`. The whole round trip through the real menu and Teensy is only possible on hardware: works there (owner, 2026-10-30).

## 38. The drive numbers in the power-on banner (0.9.0.36; py65, firmware glue and VICE, not on hardware)

The second banner line becomes ` 64K RAM  38911 FREE  TDRIVE SD 8 USB 9`: one leading space and 38 characters, like the stock ` 64K RAM SYSTEM  38911 BASIC BYTES FREE` (top line stock). The drive field is always 10 wide: `SD 8` / `SD10` / `NOSD`, a space, `USB 9` / `USB11` / `NOUSB`. BASIC's start-up message routine INITMS (`$E422`) lives in the KERNAL chip: it prints the banner string at `$E473` (`JSR STROUT` at `$E42D`), the free bytes (`$BDCD`, no leading space), then ` BASIC BYTES FREE` + CR (`$E460`, from `$E43D`) and ends in `JMP $A644` (NEW). `patches/tdbanner.s` ends the banner string after the top line and its two CRs (a 0 at `$E49A`), points the `JSR` at `td_head` (the banner string, then ` 64K RAM  ` or the stock ` 64K RAM SYSTEM  `) and makes `$E43D` jump to `td_banner` (the stock ending, or ` FREE  TDRIVE ` and the field, the CR, then NEW). `tools/build.py` refuses a ROM whose INITMS code differs.

**Where the numbers come from.** The banner is printed before the TDrive handler owns IO1 (section 16: the TR's menu handler answers there until the program is loaded), so the mailbox cannot be asked. The numbers travel in the image instead: `TDrive_PreStart()` runs after `InitHndlr_KERNALReplace_PreStart()` has loaded the image into `KernalFast`, while the C64 still waits in the menu, and `TD_BannerUnits()` writes the two bytes after the tag `TDUNITS:` (not printed; the firmware searches the 8 KB for it, so the address and the wording are free to change): per unit, SD then USB, `$FE` absent (or no number), `8-30` the number, `$FF` automatic and not settled yet. PreStart writes the pinned numbers and `$FF` for automatic units; when the TR menu's bus probe (section 37) ends, `TD_ProbeFinish()` writes the numbers it gave (`$FE` for a unit it found none for), so on that path the banner only prints. The bytes as built, `0 0`, mean "not written": the file on the card is never changed (the published SHA-256 holds), and the plain Kernal Replace handler and older firmware leave them so, which prints the stock line (absent is `$FE`, not 0, to tell the two apart). An image without the tag is left alone.

**Automatic units without the menu probe** (a launch path that does not run it, a menu without it, a probe cut short by a reset). The bytes still say `$FF`, and the scan's rule is simple, so the KERNAL applies it itself at power-on: for each automatic unit in order the first number from 8 up that is not fixed by a unit and where nobody answers `LISTEN n` + `SECOND $6F` on the real bus (`UNLSN` when somebody does). The probes go through the stock routines without the mailbox hooks: `iec_listen`, `iec_second`, `iec_unlsn` are the hooks' "not mine" tails in `tdrive.s`, now global labels (same bytes). Same bus, same rule, same answer as the menu probe or the later scan, unless a device is switched on or off in between (or was still booting at power-on, the same limit the scan has). Nothing is probed for fixed or absent units; a unit that finds every number taken shows as `NOSD` / `NOUSB`.

**Space.** 296 bytes at `$FB97` in tape-only routines (`$FB97-$FCD0`, up to 314 bytes; called only from the tape code at `$F8A1-$F8D6` and from tape code `tdrive.s` already reclaimed; `$FB8E-$FB96` and `$FCD1-$FCE1` stay, serial SAVE uses them; the build asserts the end). Zero page `$FB-$FE` (no program runs yet). Cost: a couple of probes at power-on, a few ms.

**Tests.** `tests/test_banner.py` (py65 on a synthetic image, INITMS run from `$E429` with BASIC's STROUT / LINPRT and CHROUT trapped and a fake serial bus): the stock line when nothing was written, automatic on an empty and a populated bus, fixed numbers skipped without a probe, absent units, every number taken, one- and two-digit numbers, always 38 characters, LISTEN + SECOND `$6F` (+ UNLSN) per probe, ST left at 0. `tests/fw_host`: the bytes for automatic, absent (`$FE`), neither present, fixed and mixed units, before and after the menu probe (the probed numbers; `$FE` when the menu ran out of numbers), an image without the tag, a tag at the very end. VICE (`make test`): `basic` shows `SD 8 NOUSB` (empty bus), `scan` shows `SD 9 USB11` with true-drive 1541s at 8 and 10, which the scan of the first `LOAD` then confirms. (The VICE mock writes `$FF`, so these runs exercise the KERNAL's own probe; the menu-probe path is the firmware writing plain numbers, covered by `tests/fw_host` and `test_banner.py`'s fixed-number cases.) Not on hardware: look at the banner after a launch with and without a real drive on the bus, with a fixed number, and with no card or stick.
## 39. Deleting image files on the card: `S:NAME.D64` (0.9.0.39; unit, glue host and VICE tests, not on hardware)

With nothing mounted, `S[n]:NAME.D64[,NAME2.D81...]` deletes image files (`.D64` / `.D71` / `.D81`) in the current folder; a name may carry a path (`S:GAMES/OLD.D64`, `S:/OLD.D64`) or a CMD path in front (`S//GAMES/:OLD.D64`, applied to the whole list as `cmd_path` rewrites it), and the selected folder stays as it was (host push / pop, as for `MD`/`RD`). The answer is the 1541's: `01,FILES SCRATCHED,nn,00`, with a name that is not there counted 0. Refused: a wildcard (`33`; deleting whole disks by pattern is too easy to get wrong), any other name (`64`; plain files on the card stay read-only from the C64, section 30), no name (`34`), a path that runs into an image (`33`). With an image mounted `S:` scratches files inside it, as before.

Host callback `scratch` (`62` no such file, `26` refused). The glue (`TD_Scratch`) opens the file `FILE_READ` first (a `FILE_WRITE` open would create a missing one), then `FILE_WRITE`: SdFat refuses that for a file with the FAT read-only attribute, so such an image stays (`26`), and `remove()` would refuse it too. Only one unit can have a given image mounted (SD and USB are separate cards), and `S:` runs only with nothing mounted on its own unit, so a mounted image is never deleted. A `/.tdrive` sidecar naming a deleted image just starts unmounted next time.

`L:` for card images (toggling the read-only attribute) was considered and dropped: SdFat 2.1.2, the version Teensyduino 1.61 bundles, can read the attribute (`isReadOnly()`) but has no call to set it; its directory-entry cache is private. Set the attribute on a computer.

**Tests.** `tests/test_vio.py` (a list with a missing name, folder paths, CMD paths, the cwd kept, 26/33/34/64, mounted = inside the image); `tests/fw_host` (`TD_Scratch` on the stub card, a file made read-only with `chmod` stays); TDSUITE `8` deletes its own images and folders in the `basic` VICE run.


## 40. TDCOPY: whole disks, sector by sector (utility only; py65 against `tdrive.c`, VICE with a true-drive 1541; not on hardware)
**Why.** Programs that upload their own drive code (fast loaders, most commercial games of the time) cannot run from the card (section 21: no `M-W`/`M-E`/`B-E`; the cartridge port has no serial-bus lines, so even an emulated 1541 on the Teensy could not answer the C64's `$DD00` loader code). With a real 1541 on the bus they run from a floppy, so the missing piece was getting a `.d64` onto a floppy (and a floppy into a `.d64`) from the C64 alone.

**How.** `TDCOPY`'s `D` menu entry copies the 683 sectors of a 35-track disk between any two units with the block commands both a 1541 and the tdrive already understand: `OPEN 2,src,2,"#"` and `OPEN 3,dst,3,"#"`, then per sector `U1:2,0,t,s` on the source, 256 `CHRIN`s, `B-P:3,0`, 256 `CHROUT`s, `U2:3,0,t,s` on the destination, each answer from the error channel read. No firmware or KERNAL change. Before the copy: a tdrive source may mount an image (`CD:path`); track 18 sector 0 of the source is read first and must have `A` / `$00` at bytes 2-3 (a 1541 BAM; a D71 has `$80`, a D81 keeps its header on track 40), else the program asks; a tdrive destination gets a new image (`CD:←` to unmount, then `N:NAME.D64`, section 29; `.D64` added when missing; an existing file answers `63` and nothing is written) or the mounted image is written over after a `Y`; a real destination may be formatted first with `N:` and the source's disk name and ID (characters `N:` cannot carry become `-`, or `0` in the ID), so the sector headers carry the ID the BAM names. After the last sector the destination gets `I`, so a 1541 drops the BAM it holds in memory.

**Errors.** A read error on the source (`20`-`29`, also an image's error table, section 35) is counted and the sector written as the drive gave it (a 1541 keeps the data of a `23`; the tdrive always has the image's bytes). The new image has no error table. A write error (`26` write protect, `74`, ...), a transfer that does not deliver 256 bytes (a bus error, or EOI before the last byte), or RUN/STOP ends the copy with the sector named on row 1.

**Screen.** The TR menu's colours (the third `!STATE` line, as in TDrive Config 0.9.0.40; the menu's defaults without a tdrive), a reverse banner, keys in reverse in the option colour; the whole program keeps the upper-case character set. The copy shows a map: rows 2-3 the track numbers 1-35 (columns 4-38), rows 4-24 the sectors 0-20; `.` waiting, `+` (option colour) the sector in work, a ball (name colour) done, a reversed digit (time colour) a read error's last digit. Row 1: units, track, sector, errors; at the end "DONE, n READ ERRORS" and "PRESS A KEY" in the banner. Written straight into screen and colour RAM (row address table), the status row through `PLOT` and padded to 39 columns (the 40th would link rows).

**Program changes around it.** A start menu (`F` files, `D` disk, `Q` back to BASIC with the colours found at the start); RETURN at the file selection goes back to the menu. `probe` clears `ST` first (it collects bits: the end of a `!STATE` read made the next probe report "nothing on unit"). The line editor got a text mode for paths (any printable key but `"`, 60 characters). The code grew past `$1FFF`, so the tables moved to `$2800-$3FFF` (`tools/make_util.py`: `bss=`).

**Speed.** Per sector a real 1541 moves 256 data bytes plus a command (~12 bytes) and an error-channel answer (~20 bytes) through the KERNAL's byte-level serial routines, at roughly the speed of a stock `LOAD` (a few hundred bytes a second), plus the drive's own seek and rotation: expect about a second a sector, 10-15 minutes a disk, on hardware (not measured yet). VICE says nothing useful about it: the mock stops the emulator for every mailbox byte, so the one full-disk run made while building this (SD image onto the true-drive 1541, with format) took 573 s in warp for that one direction (byte-identical, 683 sectors), almost all of it in monitor round trips; the test copies tracks 17-19 (59 sectors) each way, about a minute a direction and two of the `make test` total. A drive-side fast transfer (our own code uploaded to the real 1541 with `M-W`/`M-E`, which a real drive does run) is the next step if it is too slow. `tfirst` / `tlast` (bytes in the PRG, 1 and 35) set the tracks copied; the VICE test patches them.

**Tested.** `tests/test_tdcopy.py` (`make test-tdcopy`): the program in py65 (`tests/c64_sim.py`) against `tdrive.c` on both units (8 plays the real drive): image to "floppy" with format (byte-identical, the map), floppy to a new image and the `63` refusal, writing over the mounted image (and `N` to cancel), an image with two bad sectors (counted, shown, data copied), write protect (`W-1`: stops at 1/0), nothing mounted (`74`), a D71 refused, cancel, file mode, the theme from `!STATE` and the colours restored on `Q`. `tools/tdrive_mock.py scan`: tracks 17-19 (59 sectors: track 18, and a speed-zone change on each side) of the SD's mounted image onto the true-drive 1541 at 8 after a format (name and ID checked), then the floppy into a new image on the USB unit, byte-identical; this is what proves the real 1541's side (`U1` and the 256 bytes it sends from a buffer, `B-P` + `U2`, `N:` with the source's ID).
## 41. The firmware patches the C64's own KERNAL; `SYS64738` returns to the TR menu (0.9.0.43; host tests and VICE, works on a real C64)

**Why.** Until now the TDrive Special IOs served the `<Shift-K>` file, which the user had to build on a PC (`make build/kernal-tr.bin`) from a ROM dump they had to find. Agreed with the TR maintainer: the TDrive Special IOs should not depend on that setting at all, so the plain Kernal Replace Special IO can keep any other image there, and a user who owns a C64 already owns the ROM.

**Where the image comes from** (`TD_KernalImage` in `firmware/IOH_TDrive.c`, called in `KERNALPreStart()` through a new hook in `IOH_KernalReplace.c`, `KernalImageSource`, which `KERNALPreStart()` sets for the TDrive Special IOs and clears for Kernal Replace; the `<Shift-K>` file branch is unchanged, only braced):
1. `/TDrive/kernal.bin` on the SD card, 8192 bytes, served as it is (a `kernal-tr.bin` built on a PC from any base ROM: the way out for a ROM the firmware does not know). Wrong size: ignored.
2. Otherwise the C64's own KERNAL, read by DMA (`PerformDMA`, 8 pieces of 1 KB, about 8 ms) while the C64 waits in the menu: `fBusSnoop` is NULL there (`SetUpMainMenuROM()`), HIRAM is set and the menu cartridge does not map `$E000`, so the read sees the chip. Its CRC-32 must be on `TD_KnownKernals`; then `TD_KernalPatchApply` lays `TD_KernalPatch` over it and that is served.
3. Anything else (a read that fails, a ROM not on the list: JiffyDOS, other languages, a 4064, an already patched image) serves nothing: the C64 runs its own KERNAL, the drives stay silent, the serial console says why and names `/TDrive/kernal.bin`.

**The table.** `tools/build.py --table` writes `td_kpatch.h`: the `P_XXXX` segments as runs (address hi/lo, length hi/lo, bytes; zero length ends), 1038 bytes of our own code and strings, no Commodore bytes. `tools/make_tr_patch.sh` puts it next to the library in the TeensyROM patch. The firmware checks that every run stays inside `$E000-$FFFF` before writing any. The image is the same as `tools/build.py`'s for the same ROM (`tests/fw_host` compares them byte for byte with the 901227-03 ROM).

**Which ROMs.** The patch calls into the stock routines, so a ROM is only patched when it is known to match where it matters; the build's asserts (`$EA31`, `$E1D9`, INITMS) hold for all five. Compared with 901227-03 the others differ only outside every patched range (checked byte by byte; that the stock routines our code calls behave the same is what the VICE runs below check): 901227-02 (screen clear and colour RAM, `$E4AC-$E599`, `$EA07`, RS-232), 251104-04 SX-64 (banner, colours, single bytes in OPEN / LOAD / SAVE away from the hooks), and the C128's C64-mode KERNALs 325179-01 and 325182-01 (keyboard scan, `$E4B7-$E4D2`, `$FEC2`). 901227-01, the 4064, the Japanese and Scandinavian ROMs are not on the list (not checked; `/TDrive/kernal.bin` covers them). Each listed ROM runs the mock's `variant` scenario in VICE (`make test-variants`: banner, directory, SAVE / LOAD, the reset hook), which also checks that the list in the firmware and the files tested agree.

**`SYS64738` back to the menu.** `P_FCE2` turns the cold start's `LDX #$FF / SEI` into `JMP rst_hook`. The hook runs on every reset, also the one the TR does when it launches a program, while the menu's own IO1 handler still answers (section 16), and on machines without TDrive. So it writes nothing until two new read-only mailbox registers, `ID0` / `ID1` at `$DE19` / `$DE1A`, read `$D6 $64` (the first read twice, as everywhere): under the menu handler those addresses are a SID's init address (0 without a SID; no tune starts in I/O space), unanswered they float to `$DE`. Then `VIO_MENU` through `vcall` (section 37: the Teensy answers, writes back what is unsaved and resets into the menu) and `BCC *` until that reset. No answer within vcall's ~1 s, or "not mine": the stock cold start from `$FCE5`. The hook (33 bytes) lives in the cassette IRQ set-up `$F875-$F8CF`, reached only by a tape transfer with PLAY pressed, which already ran into the reclaimed tape code (section 9); `$F8D0`, the STOP check of "PRESS PLAY ON TAPE", stays. So any program that ends with `SYS64738` or `JMP ($FFFC)` lands in the menu instead of a fresh BASIC: start BASIC from the menu for that. No setting to turn it off; one can be added if a program needs the old behaviour.

**Tests.** `tests/test_reset_hook.py` (py65, `make test-reset`): the request with the IDs, no write with the menu's SID values, an empty bus, a disagreeing or wrong read, no answer and "not mine" (stock cold start, stack set). `tests/test_vio.py`: the ID registers, read-only. `tests/fw_host`: the IDs through the bus handler, the CRC-32, `/TDrive/kernal.bin` first (wrong size ignored), the DMA read patched == `kernal-tr.bin` (`make test-fw` passes `STOCK`), an unknown, a one-byte-changed and an already patched ROM refused, a failed read. VICE: `basic` ends with `SYS64738` (one `VIO_MENU`, no banner) and a reset without the IDs (stock start, the drive still answers); `variant` on each listed ROM. On a real C64 (owner, 2026-11-02): the DMA read of the real chip, the launch reset under the menu handler and `SYS64738` work; `SYS64738` on a C128 not checked.

## 42. SHIFT+RUN/STOP: `LOAD"*",8,1` and `RUN` (0.9.0.44; VICE on the five ROMs, works on a real C64)

**Why.** Stock SHIFT+RUN/STOP puts `LOAD` CR `RUN` CR in the keyboard buffer: a tape load, and the tape code is gone (section 9). The SX-64 KERNAL types `LOAD":*",8` CR `RUN` CR. We want `,1` too, so a machine-code program lands at its own address (a BASIC program at `$0801` loads there either way).

**The buffer.** `LOAD"*",8,1` CR `RUN` CR is 16 keys; the buffer `$0277-$0280` holds 10 (`XMAX`). The SX-64 just writes its 15 (`LDX #$0F` at `$E5EE`, table at `$F0D8`), running over `$0281-$0285` (`MEMSTR`, `MEMSIZ`, `TIMOUT`: not used while BASIC runs); a 16th key would land on `$0286`, the text colour. Abbreviating (`lO`, `rU`) would fit but shows graphics characters on the screen. So the editor is told the first keys directly: the key loop at `$E5CD` gets a key from the buffer and, for any key that is not RETURN, echoes it through `JSR $E716` (at `$E5CA`) before waiting for the next; `shift_run` does the same for `LOAD"*` (6 keys; `$E716` keeps X and Y, quote mode toggles as when typed) and puts `",8,1` CR `RUN` CR (9 keys) in the buffer, then goes back to `$E5CD`. At the CR the editor reads the line from the screen as usual; `RUN` CR stays in the buffer through the load and runs after `READY.`, as stock.

**Where.** `P_E5EE` replaces `LDX #$09 / SEI` (SX-64: `LDX #$0F`) of the stock buffer fill with `JMP shift_run`; the rest of the stock fill and the `LOAD`/`RUN` table at `$ECE7` are left unreached. `shift_run` and its 16-byte text (46 bytes) sit after `rst_hook` in the cassette IRQ set-up `$F875-$F8CF` (79 of 91 bytes used; the assert names both). `tools/build.py` refuses a ROM without `LDX #n / SEI / STX $C6` at `$E5EE`; all five ROMs on `TD_KnownKernals` have it (only the count differs on the SX-64).

**Tests.** The mock's `variant` (each of the five ROMs) and `basic` scenarios put `$83` in the keyboard buffer on a cleared screen and check for `LOAD"*",8,1`, `SEARCHING FOR *`, `RUN` and `HI` (the first file on the mock disk is `10 PRINT"HI"`), and that `$0286` is unchanged. Not on hardware.

## 43. Drive activity LED (0.9.0.46; firmware glue host test, works on a real C64)

**Credit.** The code and the idea are ziggystar12's (the creator of Mean Hamster Engine), from his own TDrive build; this is his routine under our names.

**What.** The TR's LED (pin 34, the one `SetLEDOn` / `SetLEDOff` drive) blinks while the drive is busy. The first access of a burst reads the LED's current state (on while a program runs; a pause or some cartridges turn it off) and remembers it; from then on the LED is the opposite of that state for 75 ms, that state for 75 ms, and so on, until 180 ms pass with no access, when it gets the remembered state back.

**Where.** `PollingHndlr_TDrive` (main loop, so every combined TDrive Special IO gets it): `TD_LedPoll()` on every pass, idle or not, and `TD_LedAccess()` after each mailbox command `vio_poll()` serviced, unless its answer is `VIO_NOTMINE` (a command for another device, which the KERNAL then sends to the real bus). One `vio_poll()` is one command (a LISTEN, a byte, a 128-byte fast-LOAD block), so a long single operation (`N:` of a D81, about 0.8 s) holds one LED state through it. Nothing in the bus ISR: the hot path is unchanged. When the handler ends (back to the menu) the menu set-up turns the LED on as before.

**Tests.** `tests/fw_host` (pin 34 stubbed): a command for device 20 (not ours) leaves the LED alone; one for device 8 flips it at once, then the trace is on at 75 ms, off at 150 ms, on (the old state) at 180 ms; starting from off it does the same the other way round. Works on a real C64 (owner, 2026-11-03).

## 44. Aliases for long host names (0.9.0.47; host and glue tests, works on a real C64)

The host listing used to skip any card file or folder whose name had more than 16 characters, so a folder of `The-Pumpkins-Breadbin-of-Horror-side1.D64` images looked empty. Such names now appear under a 16-character alias, and every place that takes a name takes the alias.

- **The alias** (`td_alias()` in `tdrive.c`, portable and unit-tested): a name is used as it is when it has at most 16 characters, all of them ones a C64 can type and the DOS does not parse (`$20-$7A` without `` ` `` and `* ? , = : "`). Otherwise each such character becomes `^` (the up arrow: the unshifted `↑` key, `$5E` on both sides; `~` is not usable, PETSCII has no tilde and `$7E` shows as π, which the keyboard sends as `$DE`), and a name over 16 characters keeps its start and its last word, joined by `^`: the extension (`.` and 1-3 characters) stays, the last word after ` `, `-`, `_` or `.` is kept when it has 1-5 characters (else the last 3 characters), and the start fills the rest. `The-Pumpkins-Breadbin-of-Horror-side1.D64` → `THE-PU^SIDE1.D64`, `Long Folder With A Long Name` → `LONG FOLDER^NAME`, `a,b.prg` → `A^B.PRG`. Multi-disk sets usually differ at the end of the name, which is why the end is kept. An alias depends only on its own name, never on the other files in the folder or their order, so an alias written into a BASIC program stays valid when files are added.
- **Collisions are not numbered.** If another entry of the folder shows the same name (a second long name with the same alias, or a real name equal to it), the alias is dropped: not listed, not found. A real name always wins. The fix is renaming one of the files on a computer. (Numbering, `~1`/`~2` or hash digits, was rejected: numbers depend on the other files and would change under a program that uses them.)
- **Listing** (`TD_DirOpen` / `TD_DirNext` in the glue): `TD_DirOpen` makes a first pass over the folder and marks the hash (FNV-1a, 10 bits) of every shown name in a seen and a duplicate bitmap (`tdSeen` / `tdDup`, 128 bytes each per unit, RAM2). An alias whose bit is in the duplicate map is checked exactly (`TD_CountShown`, one more folder scan) and dropped if a twin exists, so the extra cost is one folder read per listing plus a scan per likely twin. Names of `TD_CwdLen` (96) characters or more are still hidden: `imgName` must hold any image name it mounts.
- **Resolution** (`TD_Resolve`): mount, `CD:`, plain-file reads, `MD:`, `RD:`, `N:` and `S:` (image files) turn a C64 name into a host path. The exact name is tried first; only when it does not exist and the name holds a `^` does the glue scan the folder for the one entry whose alias it is. Every alias holds a `^`, so names without one never cost a scan. Paths need nothing extra: `path_walk()` calls `chdir` / `mount` once per component, so `LOAD"$/LONG FOLDER^NAME/THE-PU^SIDE2.D64",8` works. `MD:` / `N:` on a name that is an alias of an existing entry answer `63`. Patterns (`LOAD"THE*"`) go through the listing callbacks and so match aliases.
- **The host spelling is kept.** `imgName` (and `snapImg`) now hold the host name of the mounted image instead of its PETSCII spelling, and new helpers (`TD_HostPath`, `TD_MountHost`) mount and rebuild paths from it. So the `/.tdrive` sidecar, `!STATE`, `trvdrive` get, the push/pop of a listing by path and the alt-button list all see the real path. A side effect: remote get and the sidecar now show the case of the path as it was given (a mount from the menu or `trvdrive` set keeps `/GAME.D64`; it used to come back as `/game.d64`).

Tested: `tests/test_tdrive.py` (`Alias`: the examples, the characters, a random sweep for length and the `^`) and `tests/fw_host` (a stub folder with a long folder name, the two Breadbin sides, a comma name, two names with the same alias, an alias equal to a real name: listing, `CD:` by alias, mount, sidecar, a listing by alias path that restores the selection, `LOAD` through an alias path, a pattern, `MD:` on an alias, `S:` by alias). Works on a real C64 (owner, 2026-11-05). Not measured there: the listing time of a large folder on a USB stick, now that it reads the folder twice.

## 45. A TDrive KERNAL in the machine itself: the mailbox gate (0.9.0.48; py65, fw_host and VICE; works on a MEGA65)

Asked for a MEGA65 (Boris Schneider-Johne), whose C64 core can replace the KERNAL as a file the way it does for JiffyDOS; an EPROM in the KERNAL socket of a real C64 is the same case. Until now the patched KERNAL only ran while a TDrive Special IO served it, so its mailbox calls always met a live mailbox (only the cold start, `rst_hook`, ran under other handlers, and it checks the ID registers first). A KERNAL that is always there also runs with no TR, with another Special IO and under the TR menu's own handler, which the menu's launch-time bus probe (section 37) drives through the C64's own KERNAL. There every hook used to write the mailbox and wait out vcall's ~1 s time-out per call (a real 1541 unusable), a floating `$DE13` could read like an answer token, and under the menu's handler `$DE11` (ARG) and `$DE15` (LEN) are EEPROM-backed settings (`rwRegMIDISettings`, `rwRegTimezone`) that a write stores.

- **KERNAL** (`patches/tdrive.s`): `td_here` reads ID0 (`$DE19`, `$D6` while a TDrive handler answers) up to 4 times; `vcall` asks it before it writes anything and gives "not mine" at once otherwise, so the call goes to the real bus. 4 tries, not 1: with the handler there, a late (bit-mixed) answer would otherwise hand a transaction to the real bus half-way. With no handler the 4 misses cost about 50 cycles. Only ID0 is read (the tape space is nearly full; under the menu `$DE19` is a SID's init address high byte, never `$D6`; a floating bus that happens to read `$D6` only gets the old time-out). The hooks no longer write `MBX_ARG` themselves: they leave the argument in `$A7` and `vcall` writes it after the check (which also saved 22 bytes); `open_named` asks `td_here` before it fills the window and LEN. The bus scan's resend keeps the argument in `$A7` only. Tape space `$F8E2-$FB8D`: 667 of 683 bytes.
- **Firmware** (`TD_KernalImage`): an unknown CRC used to mean "drives off". Now, if the DMA image holds every run of `TD_KernalPatch` byte for byte (`TD_KernalPatchPresent`), the C64's own KERNAL is this build's TDrive KERNAL: nothing is served (no Kernal Replace over the machine's own replacement), the mailbox answers it and the menu's bus probe runs as usual (safe through the gate). A KERNAL with the banner tag `TDUNITS:` but other bytes is another revision's TDrive KERNAL: nothing served, and no menu probe (an older one has no gate), so the KERNAL's own first-access scan sets the numbers. Unknown ROMs, failed DMA reads (a host that cannot DMA) and other revisions all skip the menu probe now (`tdNoMenuProbe`, consumed by the next `TDrive_PreStart`); a served image probes as before.
- Not changed: the banner of a resident KERNAL shows the stock second line (the firmware cannot write `TDUNITS:` into a ROM); tape stays broken; `SYS64738` returns to the TR menu only while a TDrive Special IO runs.

Tested: `tests/test_vcall_gate.py` (py65, `make test-gate`: LISTEN with the handler, with "not mine", with no handler and under the menu's registers, `STAT` reading like each token: no IO write at all and the real bus within 300 cycles; 1-3 late ID reads still reach the mailbox, 4 do not; the fast-LOAD open writes neither window nor LEN without the handler), `tests/test_reset_hook.py` (now sees the ARG write before VIO_MENU), `tests/fw_host` (this build's KERNAL resident: nothing served, probe asked; another build's or an unknown ROM: no probe), VICE `basic` (with the ID cleared, `LOAD"X",8` gives `DEVICE NOT PRESENT` with no mailbox command and CMD/ARG/LEN untouched; the reset checks now restore the ID afterwards). Works on a MEGA65 (Boris Schneider-Johne, reported 2026-11-08). Not run: an EPROM in a real C64.

## 46. The banner's drive numbers for a TDrive KERNAL in the machine itself (0.9.0.49; py65 and host tests, not on hardware)

With a resident TDrive KERNAL (section 45; Boris Schneider-Johne's MEGA65) the banner showed the stock second line: its unit bytes `TDUNITS:` are `0 0` as built and the firmware cannot write into that KERNAL (section 38).

- **When the banner is printed.** Every launch from the TR menu, F2 (a small PRG from the Teensy menu) included, goes through `XferCopyRun` in `MainMenu.asm`: `rCtlKERNALPreStartWAIT` (PreStart, then our probe, section 37), and then the menu calls the KERNAL's init routines itself (IOINIT, a RAMTAS without the RAM test, RESTOR, CINT, BASIC's vector and RAM set-up) and INITMS at `$E422`, the banner, in place: no reset. The PRG is streamed afterwards and only the `rCtlRunningPRG` handshake swaps in the TDrive handler. So the banner runs under the menu's own IO1 handler, which answers a plain read with `IO1[n]`.
- **The registers.** Menu IO1 offsets 60-63 (`$DE3C-$DE3F`) lie inside `IO1Size` (104) between `rwRegPwrUpDefaults3` (52) and `StartSIDRegs` (64), and nothing reads or writes them (upstream appends new registers after 52, so the top of the gap is the safest). `TD_BannerRegs` writes there what `TD_BannerUnits` writes into a served image: tag `$D6 $64`, then SD and USB (`$FE` absent, the number, `$FF` automatic not settled). `TDrive_PreStart` writes them, `TD_ProbeFinish` again with the probed numbers; `TDrive_ProbeStep`, first in every `KERNALPreStart` whatever the Special IO, clears them on an ordinary PreStart, so a launch with another Special IO never shows a stale TDRIVE field.
- **The KERNAL** (`td_head` in `patches/tdbanner.s`): the two bytes now live in zero page `RES` (`$FC/$FD`, the per-unit results, which are filled from them anyway): the image's, or, when those are `0 0` and `$DE3C/$DE3D` read `$D6 $64`, the registers'; else the stock line. Everything after is as before (a fixed or settled number printed, `$FF` probed on the real bus, `$FE` `NO..`). With no TR or another cartridge those addresses float or hold something else, and a wrong tag gives the stock line. Space: the stock line now prints ` ` and the ROM's own `64K RAM SYSTEM  ` at `$E49B`, which the cut at `$E49A` left in place (17 bytes of copy gone; the five whitelisted ROMs have it there, and `tools/build.py` now checks it, along with INITMS, whose check had looked for a segment `E444` the banner never had and so never ran). Banner area 312 of 314 bytes.
- Considered first: the menu stamping the numbers into RAM that survives the start-up (`$07E8`, past the screen CINT clears). Not needed: the registers carry them with no menu change. (A MEGA65 clears RAM on a reset, Boris found; a launch is no reset, but the registers do not depend on that.)

Tested: `tests/test_banner.py` (py65: the registers with automatic, settled, absent, cleared and wrong-tag values; the image's bytes win over them), `tests/fw_host` (the registers after the probe, cleared by an ordinary PreStart step, `$FF` before the probe ends, the probed numbers after). The VICE runs serve the image with the bytes written, so they cover the image path on the real ROMs. Not on hardware: a MEGA65 or EPROM banner after a launch (and the served banner on a C64, unchanged in what it prints).

## 47. TDrive Config: folder listings in blocks (0.9.0.50; py65, not on hardware)

Boris found TDrive Config's browser very slow on a card with many files, while CBM FileBrowser (which loads listings with `LOAD`) was fast. The browser read each `$/path/` listing with `OPEN` and `CHRIN`: one mailbox round trip per byte, every byte of every entry, also the many it then skips (it keeps folders and `.D64`/`.D71`/`.D81`, at most 100). The KERNAL's fast `LOAD` (section 5) moves 128 bytes per round trip through the IO2 window.

- **`fopen`** copies the name from `CMD` into the window (read back), sets LEN and ARG (the unit's device), sends `FLOAD_OPEN` (9) through `mcall` (STAT polled for `$5A`; `$A5`, `$3C` or about a second without an answer = not answered; ST and DATA read twice until two reads agree, as the KERNAL does). DATA 0: open, the window holds the two load address bytes. Anything else: the drive refused, and `rdel` reads why from the unit's command channel (`62` for a folder that is gone), shown as before as "Cannot list: ...".
- **`fget`** hands out the window's bytes (each read twice) and sends `FLOAD_BLK` (10) when they are used up; STATUS gets `$40` with the last byte of the block that came with EOI and `$42` after it, as `CHRIN` from a serial file leaves it, so the listing parser is unchanged except that it calls `rdb` (`fget` after a fast open, else `CHRIN`). The firmware closes the channel itself at EOI (`fload_blk`); the parser reads to the end anyway.
- **Fallback:** a name of 128 bytes or more, or a fast open that is not answered, takes the old `OPEN 1,dv,0` + `CHRIN` path. The firmware side is the one `LOAD"$/path/"` has used since section 18 (TDSUITE, VICE and hardware), so only the program changed: the PRG is now 6052 bytes and ends at `$1FA3`, under its BSS at `$2000`.

Tested: `tests/c64_sim.py` answers `FLOAD_OPEN` / `FLOAD_BLK` from the drive model like `fload_open` / `fload_blk` (`fast=False` answers "not mine"); `tests/test_tdconfig.py`: the browser uses blocks and leaves no channel open, the fallback gives the same screens, a folder of 400 PRGs and 150 images in about one block per 128 bytes with the same screens either way, a folder gone between the listing and RETURN shows "Cannot list: file not found" on both paths. Not on hardware: the speed itself (expect roughly the speed of `LOAD"$/path/"`).

## 48. DMATEST: can a DMA LOAD write C64 RAM while the KERNAL is served? (test program; py65, passes on a C128 in C64 mode)

**Question.** A LOAD could skip the 128-byte window and the 6502 copy loop (about 24 cycles a byte, ~0.75 s for 30 KB): the Teensy
writes the file into RAM by DMA (`PerformDMA(DMA_WRITE, ...)`, one byte a cycle, ~30 ms) while the 6502 waits on STAT, as c64cast's
`WriteC64Mem` already does. The worry was Kernal Replace's `/GAME`: in Ultimax mode writes to `$1000-$7FFF` are lost and writes to
`$E000+` go to the cartridge. The source says it cannot happen: the phi2 ISR (`ISRs.c`) runs `DMATransferISR()` and returns before
`fBusSnoop` while `DMA_State == DMA_S_TransferExecuting`, `KernalCheck` asserts `/GAME` only for CPU *reads* of `$E000-$FFFF` and
releases it in the same cycle, and `DMAControl.c` skips cycles with BA low (badlines, sprites). DMATEST checks it on the board.

**Program** (`tests/asm/dmatest.s`, `DMATEST` on the test disk, no mailbox use). It waits in a `GETIN` loop (so DMA starts while the CPU
runs the served KERNAL and its IRQ code); the host (`tools/dmatest.py`, `trlib.py` from teensyrom-rcp) writes a pattern
(`((lo EOR seed) + hi * $3B) AND $FF`) into `$2000-$3FFF`, `$A000-$BFFF`, `$C000-$CFFF`, `$E000-$FEFF` (28.4 KB a round, in 4 KB
`WriteC64Mem` commands), then seed and round at `$03F0/$03F1`. The program checks every byte (under ROM with `$01 = $34`, IRQs off one
page at a time; the RAM NMI vector points at an `RTI`), three guard pages it filled itself (`$1F00`, `$4000`, `$9F00`: a write outside
its range, as on some NTSC C128s), and a sum of `$E000-$FFFF` as the CPU reads it (the served KERNAL unchanged), then acknowledges at
`$03F2`. Counts per area, the first wrong address with the byte read and expected, rounds dropped because the host wrote again during a
check (`OVERRUN`), and whether the TDrive ID (`$DE19/$DE1A`) answers. Counters at `$0340-$0388` (`--sync` reads them back).

**Use.** On the C64 `LOAD"DMATEST",8` and `RUN` under a TDrive Special IO (and, to compare, under plain Kernal Replace or none), then
`tools/dmatest.py -H <tr-ip> --rounds 50` (TCP rather than USB: a USB reply runs with interrupts off). Clean: all counts `0000`.
`--selftest` writes one wrong byte at `$E123` per round (`E000-FEFF` must count one per round); `--sync` paces by DMA-reading the
acknowledgement instead of a fixed `--delay` (2 s; a check takes about 1.2 s); `--chunk` sets the bytes per command. The script prints
the write time per round, a first figure for the transport-bound speed.

**Tests.** `tests/test_dmatest.py` (py65, `make test-dmatest`): `$01` banking of the BASIC and KERNAL ROMs modelled, clean rounds, a lost
write under the KERNAL (address, byte read and expected), a lost write in low RAM, a stray write into a guard, an overrun dropped, no ID,
a key quits.

**On a C128 in C64 mode (owner, 2026-11-08, new TR+, a TDrive Special IO, over TCP; every DMATEST run so far, none on a C64 yet):** 50 + 50 rounds clean, and 100 `--selftest` rounds with `--chunk 1024`
counting exactly one wrong byte per round (`0064`) and nothing else. So DMA writes reach RAM in `$2000-$3FFF` and under BASIC and the KERNAL
while our KERNAL is served, and the test catches a wrong byte on the board. One run stopped after 28 rounds on the Mac side:
`write $3000: Timeout! Error receiving data!`, the TR timing out while it still *received* a 4 KB `WriteC64Mem` payload, before any DMA.
Suspected cause: with a Kernal Replace / TDrive handler running, `kernal-fnet-poll.patch` masks the PIT and runs `fnet_poll()` only from
`loop()`, and a remote command's receive wait (`SerialAvailabeTimeout`) runs inside `loop()` without polling (`EthernetClient::available()`
only peeks the socket). A payload that fits one TCP segment (`--chunk 1024`) has not failed.

**Fix (0.9.0.51, in `kernal-fnet-poll.patch` and on the PR #85 branch, pushed 2026-11-08):** `CmdInputPoll()` in `SerUSBIO.ino` calls
`FnetLoopPollService()` in the three places a remote command waits for input (`SerialAvailabeTimeout`, `DiscardCmdInput`,
`ReceiveSpanBytes`). The stock firmware never had the problem: its PIT ISR polls during those waits. Firmware builds; fw_host passes;
**not on hardware**: check with a long 4 KB run (`tools/dmatest.py --rounds 300`, no `--chunk`) and no time-out.

**Later runs (owner, 2026-11-08, the same C128; host Mac -> WiFi -> Pi -> Ethernet -> TR):** 0.9.0.51
still timed out once after 27 rounds. `dmatest.py` then got `--nodelay` (`TCP_NODELAY`) and timed each command apart (send / reply,
`--slow`): with Nagle off the Mac hands a command over at once (`send 0 ms`) and the TR's reply took 0.5-3 s now and then, so the time is
spent between the Mac's socket and the TR's answer, not in the DMA. FNET acknowledges data only on its 200 ms timer (`fnet_tcp.c`), the
TR's receive ring has 4 buffers, and the TR gives up after 500 ms without a byte (`SerialTimoutMillis`); a lost frame costs a TCP
retransmission (~200 ms, then doubling), and two in a row exceed the 500 ms. 300 rounds from the Mac with `--nodelay` passed (slowest round
7.1 s); from the Pi on the wired side (`dmatest.py` run on the Pi) 300 rounds passed, 8.5 MB at 82 KB/s, slowest round 441 ms (typical ~340 ms). Conclusion: the time-outs were WiFi loss on the host's path, not
DMA, not the C128, and not shown to be the missing poll (0.9.0.51 is still right: without it a wait could not receive at all). For clients
over WiFi: retry a `WriteC64Mem` that timed out (the same bytes to the same place again do no harm; a trlib change in teensyrom-rcp).

## 49. DMA LOAD (0.9.0.52; host, glue and VICE tests; first hardware timing on a C128)

**Why.** The window LOAD (section 9, 32) moves 128 bytes per mailbox round trip and copies each byte with two reads (bus margin), about
24 cycles a byte. DMATEST (48) showed the TR+ can write C64 RAM by DMA while our KERNAL is served, under BASIC and the KERNAL too, so a
LOAD can skip the window: the Teensy reads the next part of the file and writes it into RAM itself while the 6502 waits on STAT.

**Protocol.** One new command, `VIO_FLOAD_DMA` (17), sent by the KERNAL's LOAD loop in place of `VIO_FLOAD_BLK` with ARG/LEN = the address
the next byte goes to (`$AE/$AF`). The Teensy answers either:
- as `VIO_FLOAD_BLK` (DATA = 1-128 bytes in the window, which the KERNAL copies as before), or
- with DATA = 0: it read up to `dma_max` bytes (`TD_DmaPart`, 2 KB) and wrote them by DMA, then wrote the new end address into `$AE/$AF`
  (`VIO_DMA_PTR`), also by DMA. The KERNAL's loop already treats DATA = 0 as "nothing to copy" and goes on from `$AE/$AF`, so the 6502
  side costs 9 bytes (`lda $AE / sta $A7 / lda $AF / sta MBX_LEN` and the command number; `P_F8E2` 676 of 683 bytes).
ST is as for `VIO_FLOAD_BLK` (`$40` last part, `$42` a read error ended it). A failed DMA write (`PerformDMA` / `CloseDMA` false) closes the
channel and answers NOTMINE: the KERNAL reports DEVICE NOT PRESENT instead of loading stale bytes, as for a failed window block.

**Where DMA is used** (`vio_dma_ok`): only where a CPU store would reach the same RAM. Not `$0000-$01FF` (the CPU port at `$00/$01` is not RAM
to a DMA write; zero page and the stack the KERNAL is running on change under it) and not `$D000-$DFFF` (I/O or the character ROM depending
on `$01`; our own `$DE/$DF` registers). There the window path stores the bytes with the CPU, exactly as before. A DMA part stops at `$D000`
and at `$FFFF`; the next request then gets the window. A load that wraps past `$FFFF` goes on at `$0000` with the window, as the stock loop.
Under BASIC and the KERNAL a DMA write lands in RAM, as the CPU's store does.

**Firmware.** `vio_t` gets `dma_write`, `dma_ctx`, `dma_buf`, `dma_max` (`vio_set_dma`; `vio_init` clears them, so no host = no DMA = the
window path: host tests, the scan and variant VICE runs). The glue (`IOH_TDrive.c`) sets `TD_DmaWrite` (`PerformDMA(DMA_WRITE, ...)` and
`CloseDMA()`) and a 2 KB `DMAMEM` buffer (`tdDmaBuf`, RAM2 outside the heap the REU sizes itself from). The read of a part is the window
path's byte loop (`fload_read`, shared with `fload_blk`).

**Build flag.** The DMA is compiled in only with `Fab04_TDriveDMALoad` (`Common_Defs.h`, next to `Fab04_TDrive`; needs
`Fab04_FullDMACapable`), which `tools/make_tr_patch.sh` defines for our builds. Without it the glue sets no DMA hook and the drive answers
every `VIO_FLOAD_DMA` with a window block, so the same KERNAL works with either firmware. The flag stays out of the upstream TeensyROM PRs
(Travis, 2026-11-08: no DMA in the first TDrive firmware upstream). The KERNAL's request is a build option as well, `TD_DMA_LOAD`
(`patches/tdrive.s`, default 1; 0 = the plain `VIO_FLOAD_BLK` loop, byte-identical to the 0.9.0.51 `kernal-tr.bin`). Upstream's KERNAL is the
firmware's own patch table (40), so it leaves the request out too (owner, 2026-11-08: not until DMA is wanted there).
`TD_DMA_LOAD=0 tools/make_tr_patch.sh <tree>` does both: no `Fab04_TDriveDMALoad`, the table built with `TD_DMA_LOAD=0`, written to
`build/teensyrom-tdrive-nodma.patch` (`firmware/` left alone); it differs from ours only in the define and the table. The engine keeps
command 17 (portable code, unused there). Tests: `tests/fw_host/run.py` builds and runs the glue both ways (`TD_TEST_NO_DMA`); `make test`
builds `kernal-tr-nodma.bin` / `kernal-td-nodma.bin`, and the VICE `scan` run uses the latter.

**Costs and limits.**
- The CPU is halted for each part, about 2.5 ms per 2 KB (badlines skipped): IRQs and NMIs wait that long. A SwiftLink receiving at high
  speed during a LOAD may drop characters; nothing else runs during a KERNAL LOAD anyway. `TD_DmaPart` is the knob.
- VERIFY and SAVE were unchanged in 0.9.0.52; section 51 (0.9.0.57) does them by DMA reads.
- KERNAL and firmware must match: an older firmware answers command 17 NOTMINE, so every LOAD fails with DEVICE NOT PRESENT. The firmware
  patches the C64's own KERNAL from its own table (40), so only a `/TDrive/kernal.bin` or a TDrive KERNAL in a ROM from another revision can
  meet an older firmware. TDrive Config's block listing (47) still uses `VIO_FLOAD_BLK`.

**Tests.** `tests/test_vio.py`: every file size loads the same bytes as the window LOAD, DMA never below `$0200` or in `$D000-$DFFF` and never
more than 2 KB, loads at `$0100`, `$8000`, `$CF80`, `$FFF0` (window, DMA, wrap), a failed DMA answers not mine and closes the channel, no DMA
host = the window. `tests/fw_host`: the glue's `PerformDMA` writes into a fake 64 KB, a 5000-byte file at `$0801` in three parts, across I/O
from `$CE00`, from `$0100`, a failed DMA. VICE `basic` (`tools/tdrive_mock.py`): DMA on, each DMA write done as a monitor write while the CPU is
stopped at the CMD checkpoint; the whole run (BASIC test programs, TDSUITE, the soak, the fault injection) passes and BIG (6000 bytes)
comes in three DMA parts. `scan` and `variant` keep the window path with the new KERNAL.

**On hardware (owner, 2026-11-08, C128 in C64 mode):** a 189-block program (about 48 KB), `TI$="000000":LOAD"FILE",8,1` then `?TI`:
0.9.0.51 85 jiffies every time (~1.42 s, ~34 KB/s), 0.9.0.52 13-14 jiffies (~0.23 s). The count includes the messages (`SEARCHING FOR`, `LOADING`, `READY.`),
any screen scroll (~20-25 ms each) and the file open, perhaps 1-3 jiffies, plus +-1 jiffy of rounding: DMA LOAD is about 6-8x faster, ~200-250 KB/s.
The LOAD loop runs with interrupts on and a DMA part halts the CPU for ~2 ms, so the jiffy clock counts true. A 1-block file timed the same way gives the fixed part.

**On hardware, the build then numbered 0.9.0.57-DMA (now 0.9.0.59: DMA LOAD, without section 51; owner, 2026-11-10, C128 in C64 mode):** `TDSUITE` "run all" passes on SD and USB.
`LOADTEST` on the test disk (`LDA000` to `$A000-$BFEF` under BASIC, `LDD000` from `$C7F0` through `$DBFF` across `$D000`; every byte, the guards,
the RAM under I/O and the end address checked) passes: `LDA000` in 2 jiffies, `LDD000` in 6 (its 3 KB of I/O go by the window). The very first run, launched
from the TR menu, failed both loads with error 4 (FILE NOT FOUND, from the drive; a failed DMA would give 5); every later run passed, and after a power cycle
it did not come back. Cause unknown: suspect what was mounted at that first launch rather than DMA LOAD; watch for it.
**Still to check:** the C64 as well as the C128, and TDrive+SwiftLink with CCGMS (the NMI hold).

## 50. The REU's full size back: no TDrive data in RAM2 (0.9.0.53) and the auto-mount under it (0.9.0.60)

REU-Checker showed 256 KB where a 512 KB REU was expected. `REUTEST` (`tests/asm/reutest.s`, on the test disk) measures the REU itself:
the status register's chip bit, a tag at the start of each 64 KB bank written from bank 7 down and read back from bank 0 up (an REU
of N banks wraps, so bank N reads bank 0's tag), then a different pattern in every 8 KB chunk of the size found, fetched back and
compared byte by byte. VICE with 128, 256 and 512 KB REUs and with none gives the right answers. On hardware (owner, 2026-11-09, 0.9.0.51):

- TDrive+Swift+REU: 128 KB, chip bit clear, every byte right. REU-Checker from the TR menu had not run under it: a menu program
  paired with the REU gets TDrive+REU whenever the default is a TDrive Special IO (`TDriveSwift_Remap`, section 34).
- TDrive+REU **and the plain "512KB REU"**: 256 KB. The serial console: `Resizing from 63 banks to 32 banks`. Stock 0.9 and a recent
  upstream build: 512 KB.

The cause was ours. `AllocRAMBanks` takes the 128 KB RAM1 image (16 banks) and then 8 KB `malloc`s from the RAM2 heap, and rounds
down to a power of two. On the Teensy 4.1 that heap is what RAM2 has left after its static `DMAMEM` data, and the drive kept about
9.4 KB there in every build, whichever Special IO runs: `vioStore` (`vio_t`, 4568 bytes), `tdDmaBuf` (2 KB, DMA LOAD), `tdCfgBuf` (2 KB)
and `tdCfg` (256), `tdSeen`/`tdDup` (512). Stock leaves room for exactly the 48 banks the REU needs; ours left 47. Section 32's and
34's "takes nothing from the malloc heap" was wrong for the same reason.

All five are plain `static` now (DTCM; the TR's DMA is the CPU driving the bus, so `tdDmaBuf` needs no DMA-capable RAM). RAM1 has room
(66 KB free for locals before, about 9.4 KB less now). Rule from here: **no `DMAMEM` statics in TDrive code.** RAM2 needs go through
`malloc` at the time they are needed (as the bad-sector table does), or into DTCM.

**0.9.0.53 on hardware (owner, 2026-11-09):** the plain "512KB REU" 512 KB, TDrive+Swift+REU 128 KB, the plain TDrive KERNAL no REU
(as meant), but **TDrive+REU still 256 KB**, now `Resizing from 62 banks`: two banks short, not one. The TDrive launch path has heap
users the plain REU does not. One is upstream's Kernal Replace start-up: `InitHndlr_KERNALReplace_PreStart()` `malloc`s an 8 KB
`KernalBin` (`MIDIRxBuf`) and keeps it for the run. Our `kernalreplace-fixes.patch` serves the KERNAL from the DTCM copy
`KernalFast`, and TDrive never reads `KernalBin` again, so **0.9.0.54** frees it right after the copy when the image came from
`KernalImageSource` (the TDrive handlers; `make_tr_patch.sh`). The plain Kernal Replace keeps it: its `InitHndlr` tests it for "loaded".
The other ~8 KB is not found yet (open `File`s for the mounted image and the probe are only ~100 bytes each). 0.9.0.54 prints
`TDrive: RAM2 free before the REU: <bytes>` from the TDrive+REU and TDrive+Swift+REU inits (`RAM2BytesFree()`, SerUSBIO.ino): 48 banks
need 48 x 8200 = 393600 bytes or so (8192 plus `malloc`'s header each), and that line says how far short a launch is.

**0.9.0.54 on hardware (owner, 2026-11-09):** after F2 (BASIC) and right after boot, TDrive+REU gets 512 KB (`RAM2 free before the
REU: 393216` / `405504`). Launching `REUTEST.PRG` from the SD card in the TR menu: `327680`, `Resizing from 63 banks`, 256 KB.
`RAM2BytesFree()` is `_heap_end - __brkval`, the room above the heap top, blind to freed holes below it. The 64 KB difference is the
menu's directory listing (`DriveDirMenu`: `MaxMenuItems` 4000 x 16 bytes, plus a `malloc` per name), which stays allocated while a
program runs. `AllocRAMBanks()` frees it first, but by then TDrive's PreStart has opened the mounted image and the probe's files
(`new`'d `File` objects, from the heap) *above* it. So the 64 KB became a hole under live allocations: 7 banks fit in it (7 x 8200 =
57400, the rest wasted), the remaining banks come from the top, and the total lands one bank short. F2 and the boot start have no
listing (or no SD one), so no hole. **0.9.0.55** frees the listing in `KERNALPreStart()` (after it has read the selected item's
handler, before Kernal Replace's and TDrive's PreStart allocate) when the handler is TDrive+REU or TDrive+Swift+REU; the REU frees it
a moment later anyway. The drive's `File`s then land in the freed space at the bottom, and the top stays one block.
**0.9.0.55 on hardware (owner, 2026-11-09):** TDrive+REU gives 512 KB with `REUTEST.PRG` launched from the SD browser.

**The 0.9.0.54 free broke every menu launch with a TDrive handler (fixed in 0.9.0.56).** TDrive Config from the TR menu switched to
lower case and hung (owner, 0.9.0.55). Upstream's `InitHndlr_KernalReplace()`, which the TDrive inits call once the PRG transfer is done,
re-hooks `KernalCheck` only when `KernalBin != NULL` (its test for "a KERNAL was loaded", so a CRT that inherits Kernal Replace as its
Special IO is not hooked). With `KernalBin` freed after the copy it returned early: the program ran on the C64's own KERNAL, its screen
output worked and its disk calls went to the real bus. `REUTEST` never touches the drive, so the REU runs did not show it. 0.9.0.56 sets
`KernalFastOnly` when it frees the buffer (cleared at the start of every PreStart), and the re-hook takes `KernalBin != NULL ||
KernalFastOnly` as loaded (`make_tr_patch.sh`; the plain Kernal Replace is unchanged). Lesson: before freeing a buffer, grep for tests
of its pointer that mean something else. **0.9.0.56 on hardware (owner, 2026-11-09):** TDrive Config launches from the TR menu again.

**0.9.0.60: the auto-mount under the REU Special IOs.** Freeing the listing first (0.9.0.55) goes through upstream's `FreeDriveDirMenu()`, whose
`RedirectEmptyDriveDirMenu()` sets the menu back to `rmtTeensy` and, through `MenuChange()`, `DriveDirPath` to `/`. `TDrive_PreStart()` reads both to
mount the image a program was launched from (the 0.9.0.2 auto-mount), so under TDrive+REU and TDrive+Swift+REU it saw "not from an image" and
mounted the `/.tdrive` one (owner: `LOADTEST` from inside `tdtest.d64` failed FILE NOT FOUND on its first run, on the build then numbered 0.9.0.57, now 0.9.0.59). `KERNALPreStart()` now calls
`TDrive_NoteLaunch()` for every replacement-KERNAL TDrive Special IO (the agent's launch frees nothing first) before anything else there; it copies the menu source and `DriveDirPath`, and the PreStart that
follows uses that copy once. `tests/fw_host` runs every PreStart through it and has a launch with the free in between (fails without the fix).
Works on hardware (owner, 2026-11-10, C128 in C64 mode, on the build then numbered 0.9.0.58, without 0.9.0.57's DMA SAVE and 0.9.0.58's agent).

## 51. DMA SAVE and VERIFY (0.9.0.57; host, glue and VICE tests; not on hardware)

**Why.** With DMA LOAD (49) a LOAD runs at ~200 KB/s, but SAVE still copies every byte into the 128-byte window (read back once,
~24 cycles a byte) and VERIFY still goes the stock byte-level way (one mailbox round trip per byte). The TR+ can read C64 RAM by DMA as
well, so the Teensy can take a SAVE's bytes straight out of RAM and compare a VERIFY's file with RAM itself.

**KERNAL space.** The reclaimed tape space had 7 bytes left (`P_F8E2`, 676 of 683). The two requests cost 9; 7 came back from the
error exits: `fl_hook`'s DEVICE NOT PRESENT branches to `fl_fail` (`JMP $F707`) instead of its own `JMP`, and `fs_hook` tests the open's
result with one `TAX` and shares its `@ff` (`JMP $F707`) for the open's DEVICE NOT PRESENT. Now 678 of 683. These changes are made only with
`TD_DMA_LOAD` (which now switches all three DMA requests), so `kernal-tr-nodma.bin` stays byte-identical to the 0.9.0.51 image.

**SAVE: `VIO_FSAVE_DMA` (18).** At the top of the SAVE loop (after the 2-byte header block) the KERNAL sends command 18 with no
arguments: `LDA #18 / JSR vcall / BEQ loop` (7 bytes). The Teensy reads the KERNAL's `$AC-$AF` (current pointer, end) by DMA, then up to
`dma_max` (2 KB) bytes from `$AC`, sets `$AC/$AD` to the new pointer by DMA and appends the bytes to the open file. It answers:
- DATA = 0: a part was saved; the KERNAL asks again at once.
- DATA = 1: nothing done (no DMA reads in this build, nothing left, the address is not one a DMA read may take, or a DMA read failed).
  The KERNAL goes on with its window block as before, then asks again; at the end its own `end - current = 0` test sends the close.
- NOTMINE (an older firmware that does not know 18): `vcall` returns `A = $A7`, the device number (never 0), so the window block is sent too.
  So a new KERNAL saves with any firmware, DMA or not.
- NOTMINE from this firmware only when the pointer write failed after the bytes were read: the Teensy cannot tell whether `$AC/$AD`
  moved, so it closes the file (what came before stays in it, as after a save cut short) and answers NOTMINE to this and to the next
  `VIO_FSAVE_BLK` / `VIO_FSAVE_CLOSE`: the window block that follows fails and the KERNAL reports DEVICE NOT PRESENT. (If the pointer did reach
  the end in spite of the failure, the KERNAL's close is answered NOTMINE and ignored: the SAVE looks done but the file is short. A
  pointer write that fails is not known to happen.)
The pointer is written before the bytes go to the file so that a failed write never leaves bytes the KERNAL will send again.

**VERIFY: `VIO_FVERIFY_OPEN` (19).** `fl_hook` used to send VERIFY (`$93` not 0) to the stock path at once. Now it opens with command 19
instead of `VIO_FLOAD_OPEN` (2 more bytes). The Teensy takes it only when it can compare the whole file by DMA:
- it needs the DMA read hook (else NOTMINE: the KERNAL's stock VERIFY, as before, so an older firmware or a build without DMA keeps
  verifying the old way);
- it reads the original secondary address (`$A4`, where `fl_hook` keeps it) and the caller's address (`$C3/$C4`) by DMA, opens the file,
  reads it through once for its length and opens it again; the start is the file's own address or, with secondary address 0, `$C3/$C4`;
- the whole range must lie in `$0200-$CFFF` (`vio_dma_rd_ok`), else NOTMINE and the stock VERIFY.
Then it answers as `VIO_FLOAD_OPEN` (not found / no device are reported as for a LOAD) and the KERNAL runs its LOAD loop unchanged: every
`VIO_FLOAD_DMA` is now a compare. The Teensy reads the next part of the file (up to 2 KB), reads the same range of RAM by DMA (256 bytes at a
time), ORs `$10` into ST on any difference (vcall ORs ST into `$90`, so BASIC prints `?VERIFY ERROR` as with the stock loop, which also goes
on to the end), writes the new end into `$AE/$AF` and answers DATA = 0: the KERNAL never gets a window block it would store. A failed DMA
mid-way answers NOTMINE and closes the channel (DEVICE NOT PRESENT rather than a result that was not checked). The file is read twice, which
costs Teensy time only (inside `vcall`'s ~1.6 s wait for any file a C64 can hold).

**Where DMA reads are used** (`vio_dma_rd_ok`, `$0200-$CFFF`): only where a DMA read sees what the KERNAL's own `LDA ($AC),Y` sees. Not
`$0000-$01FF` (the CPU port at `$00/$01`; zero page and the stack change under the KERNAL), not `$D000-$DFFF` (an I/O read has side effects;
our own IO1/IO2 registers do not answer during a DMA), and not `$E000-$FFFF` (with the KERNAL running HIRAM is set, so the CPU sees the
served KERNAL there and a DMA read sees the machine's own ROM chip). Under BASIC (`$A000-$BFFF`) both see what `$01` maps. A SAVE part
stops at `$D000` and the window takes over from there; a VERIFY touching any of those ranges is the stock VERIFY. The zero-page reads
(`$A4`, `$AC-$AF`, `$C3/$C4`) and the pointer writes are a handful of bytes per part.

**Firmware.** `vio_set_dma` takes a read hook as well; the glue's `TD_DmaRead` is `PerformDMA(DMA_READ, ...)` + `CloseDMA()`, set only with
`Fab04_TDriveDMALoad`, like the write (the name stays; it now covers all three). Without the flag: SAVE by window blocks, VERIFY the stock
way, with the same KERNAL. `TD_DMA_LOAD=0` leaves both requests out of the KERNAL.

**Risk on hardware.** The DMA reads are new on a running program. CLAUDE.md records that remote memory reads by DMA (`ReadC64MemToken`,
`trmon`) crashed or corrupted some programs, cause not found; here the CPU only waits in `vcall`'s loop in the KERNAL during the reads, as it
does for the DMA LOAD's writes, which work on hardware. Check this first on a real machine.

**Tests.** `tests/test_vio.py`: DMA SAVE of 0-40000 bytes is the same file as a window SAVE, all bytes by DMA, reads only in
`$0200-$CFFF`, writes only to `$AC/$AD`; SAVE from `$0100`, across `$D000`, from `$E000` (window there); no read hook / no DMA = the window
SAVE; a failed read falls back to the window; a failed pointer write abandons the save once (NOTMINE to the block and the close), the drive
works after it; a refused open needs no DMA. VERIFY: equal and one byte different (`$10`), secondary address 0 at `$C3/$C4`, ranges outside
`$0200-$CFFF` (and right up to `$CFFF`) refused to the stock VERIFY with the channel closed, no read hook refused, not found / no device,
a failed read at open (stock VERIFY), a failed pointer write mid-way (an error), a LOAD after a VERIFY stores again. `tests/fw_host`: the
glue's `PerformDMA` reads from the fake 64 KB (refused at `$D000` and up), a 5000-byte SAVE in three parts, across `$D000`, failing reads,
a failing pointer write, VERIFY equal / different / at `$C3/$C4` / refused ranges / not found / failing write; without
`Fab04_TDriveDMALoad` every `VIO_FSAVE_DMA` answers 1 and `VIO_FVERIFY_OPEN` NOTMINE. VICE `basic` (DMA reads as monitor reads while the CPU
is stopped): the BASIC `VERIFY` of `SAVEME` goes through command 19 with DMA parts only, its corrupted copy gives `?VERIFY  ERROR`, the
6000-byte `SAVE"BIG2"` from `$2000` comes in three DMA reads and loads back intact, `VERIFY"BIG2",8,1` passes and fails with the last
byte changed; the rest of the run (TDSUITE, the BASIC test programs, `VERIFY` without a device number) passes with the new paths. `variant`
(the five ROMs, no DMA host): `SAVE` by window blocks after DATA 1, and `VERIFY` refused at command 19 and done the stock byte-level way.

**On hardware, to check:** a SAVE of a large program and a `VERIFY` of it (and of a changed copy) on a C64 and a C128 in C64 mode; a SAVE
from under BASIC (`$A000-$BFFF` with `$01` set to RAM, by a machine-code SAVE); timing against 0.9.0.52 (`TI` before and after); TDSUITE
"run all"; TDrive+SwiftLink with a terminal open.

## 52. The plain TeensyROM: vector hooks instead of a KERNAL (VICE only; not on hardware)

*Decided 2026-11-06: layout (b), the agent (section 53). `vector/tdvec.s`, the RAM-resident hooks described below, was retired with its `vector`/`vecscan` mock scenarios. The agent covers the RAM fallback too, because nothing in it depends on its address. What follows is the analysis that led there.*

The plain TeensyROM (Fab 0.2/0.3, `--target tr`) builds without `Fab04_Features`. It has no Kernal Replace and no full DMA, so it can neither serve a patched KERNAL nor read the C64's ROM to patch it. It also lacks the Special button (alt-button disk switching) and the REU Special IOs. Everything this project does on the Teensy side (`d64/`, `tdrive.c`, `tdrive_io.c`, most of the glue) needs none of those. What has to change is how the C64 reaches the mailbox.
**Hooks.** `vector/tdvec.s` points the KERNAL's RAM vectors at its own handlers: `IOPEN` `$031A`, `ICLOSE`, `ICHKIN`, `ICKOUT`, `ICLRCH`, `IBASIN`, `IBSOUT`, `IGETIN`, `ICLALL`, `ILOAD` `$0330`, `ISAVE` `$0332`, plus `IMAIN` `$0302` (below). `IGETIN` is needed because stock GETIN goes to BASIN's serial code without passing through `$0324`. A handler leaves device numbers 0-3 alone. For 4 and up it sends the Teensy the commands the KERNAL patch's hooks send: LISTEN/TALK/SECOND/TKSA/CIOUT/ACPTR/UNLSN/UNTLK and the fast LOAD/SAVE commands. So `tdrive_io.c` sees the same traffic and needs no change. On "not mine" the handler jumps through the vector value it found at install (`old`, the `JMP (old+n)` exits). That keeps real drives, JiffyDOS and wedges installed earlier working, and the stock KERNAL stays as it is, tape included. `vcall` and `bus_scan` are shared with the KERNAL patch (`patches/mailbox.inc`, `patches/vcall.inc`; the patched images are byte-identical after the move). In this build, the scan's `$FFB1`/`$FF93`/`$FFAE` calls are the unhooked real-bus routines.
- **OPEN.** The stock OPEN touches the bus only for a serial device with a name and a secondary address. For those, the handler first sends LISTEN to the Teensy: it doubles as the ownership question and triggers the lazy bus scan when one is due. If the device is ours, the handler calls the previous OPEN with the name length set to 0, so the stock code fills the file table and sends nothing. Then SECOND, the name and UNLISTEN go to the Teensy. A table error (FILE OPEN, TOO MANY FILES) still ends the Teensy's LISTEN.
- **CLOSE.** The CLOSE goes to the Teensy, then the entry's secondary address gets bit 7, so the previous CLOSE only removes the table entry.
- **CHKIN / CHKOUT.** The handler looks the file up as stock `$F30F`/`$F31F` do, then sends TALK+TKSA or LISTEN+SECOND. With no secondary address it sends TALK or LISTEN alone, as stock does.
- **CLRCHN / CLALL.** UNLISTEN/UNTALK go to the Teensy, and the defaults go back to screen and keyboard, so the previous routine sends nothing on the real bus for our devices.
- **CHRIN / GETIN.** One ACPTR per byte when ST is 0. With ST set, the stock code returns CR without bus traffic. Bytes to and from a real drive therefore cost one extra mailbox question each, as they do through the KERNAL patch's hooks.
- **CHROUT.** One CIOUT per byte. A comes back as the byte sent (the `PRINT` regression from the KERNAL patch).
- **LOAD.** The fast path covers LOAD and **VERIFY** (compare instead of store; a difference sets ST bit 4 and the load goes on, as at stock `$F4FE`). The KERNAL patch can leave VERIFY to its byte-level hooks; here nothing would catch it. "SEARCHING FOR" is printed once the Teensy has said "mine".
- **SAVE.** As `fs_hook`.
- **Names too long for the window (128+ characters).** The handler asks with LISTEN/UNLISTEN; for our device it reports FILE NOT FOUND. There is no byte-level LOAD/SAVE in this build. OPEN sends names byte by byte, so a long name works there.
**Install and keeping the hooks.** `SYS` to the block's first byte installs it (`SYS49152` for the VICE build). A vector that already points at us keeps its saved value, so a second `SYS` is harmless; without that check, the handlers would save themselves as "old" and loop. RESTOR (`$FF8A`: RUN/STOP+RESTORE, many programs' start-up, a reset) puts the ROM vectors back, but leaves `$0300-$0313` alone. `v_main` on `IMAIN` (BASIC's direct-mode loop) checks at each `READY.`: if `ILOAD` again holds exactly the value it replaced, it hooks again. Any other value (a wedge installed after us) is left alone. A reset also runs INITV (`$E453`), which resets `IMAIN`, so after `SYS64738` the drives stay off until the `SYS`. The plan for the TR menu is to install from `PRGLoadStartReloc` right after the handler swap (`rRegIOHSwapPoll`) and before `JMP $A7AE`, unless the launched PRG loaded over `$0300-$0333`, where it would overwrite an autostart vector. The Teensy knows the load range. The launch path does not reset the C64: `XferCopyRun` runs RESTOR itself, then streams the PRG.
**What does not reach the drives.**
- Anything that calls the serial routines directly: `$FFB1` LISTEN, `$FFB4` TALK, `$FF93`, `$FF96`, `$FFA5`, `$FFA8`, `$FFAB`, `$FFAE`. That includes DOS wedges and some directory readers, and our own TDCOPY and TDrive Config, which probe units with `LISTEN`+`SECOND` (they would need to probe with an OPEN of channel 15).
- Code that calls the stock routines behind the vectors directly (`$F333`, `$F4A5`, ...).
- Programs that call RESTOR and then never return to `READY.`.
- Programs that install their own vectors without chaining.
Fast loaders were never served (no drive CPU).
**What the KERNAL build has that this one cannot:**
- the drive numbers in the banner (38)
- SHIFT+RUN/STOP (42)
- `SYS64738` back to the TR menu (41)
- the border flash (22; the Special button is TR+ only anyway; since 0.9.0.63 by DMA under the agent too, sections 57-58)
- device 8 for a bare `LOAD` (33). This would be possible in `v_load` (`FA` = 1 → 8), but it would take the tape away.
**Size and placement (open).** The block is 1,124 bytes. On hardware it has two possible homes:
- **(a) Served by the Teensy from the IO pages.** `$DE20-$DEFF` and `$DF00-$DF7F` are free with no REU, about 350 bytes. The plain TR already serves executable IO2 bytes for Epyx FastLoad. This would cost no C64 RAM, but 1.1 KB would need a bank register (a write switches the served page; execution continues in the new bank). Every opcode fetch would be an IO read, and the read-twice cure of the bus timing margin (see CLAUDE.md, "Bus timing margin") cannot protect an opcode: one late answer is a crash. A soak test (a checksummed loop running from IO2 for hours, on PAL, NTSC and a C128) has to come first. The block writes into itself (`old`), so the served page must keep writes, which the Teensy can do. VICE's GeoRAM (a 256-byte RAM window at `$DE00`, banked by `$DFFE/$DFFF`) can model "code in a banked IO page" for the mock.
- **(b) A RAM copy,** e.g. under a lowered top of BASIC as DOS wedges do it, or at `$C000` as in the VICE build. This costs 1.1 KB and collides with programs that use that RAM.

**IO-page layouts, sized (2026-11-05).** VICE's GeoRAM is a faithful enough model of Teensy-served code. A spike confirmed:
- Code runs from its `$DE00` page.
- A `STA $DFFE` in the middle of a routine carries on at the next address in the new page.
- Writes stay with their own page.
- The binary monitor can switch pages (with side effects) for inspection.
- The image loads from a file (`-georam -georamsize 512 -georamimage`, `+georamimagerw`).

Sizes in bytes, from the listing:

| Routine | Bytes |
|---|---|
| install hook + tables | 102 |
| `vcall` | 101 |
| `bus_scan` | 73 |
| the byte-level primitives | 61 |
| OPEN | 97 |
| CLOSE | 51 |
| CHKIN/CHKOUT | 105 |
| CLRCHN/CLALL | 43 |
| CHRIN/GETIN/CHROUT | 61 |
| LOAD | 162 |
| SAVE | 150 |
| name helpers | 53 |
| IMAIN | 22 |
| `find` | 14 |
| `old` table and entry jump | 27 |

What decides the layout is re-entrancy. LOAD, SAVE, OPEN and CHKIN/CHKOUT call ROM routines that come back in through our own vectors while the handler is still running: "SEARCHING"/"LOADING"/"SAVING" go through CHROUT, and the error exits (`$F715`) go through CLRCHN. So CHROUT, CLRCHN and everything they use (`vcall`, the primitives) must be reachable without a bank switch.

Two layouts fit that rule:
- **(a1) Resident + overlays.** A fixed part in IO1 holds `old`, the entry gates, `vcall`, the primitives, CHRIN/GETIN/CHROUT, CLRCHN/CLALL and IMAIN. The big handlers are 128-byte overlays in IO2 `$DF00-$DF7F` behind a bank register:
  - one overlay each for hook, OPEN, CLOSE, CHKIN/CHKOUT and `bus_scan`
  - two each for LOAD and SAVE
  
  A nested call only ever reaches the resident part, so no bank has to be saved and restored; `old` is read through `JMP (old+n)` from any overlay. The resident part comes to about 300 bytes (about 270 if CHRIN/GETIN merge, the primitives become one `prim` with the command in Y, and `vcall`'s scan branch moves to its overlay), against 224 in `$DE20-$DEFF`. It fits only if the mailbox registers move to the end of IO1 (240 bytes; possible because this build's KERNAL side and firmware are built together) or the data window shrinks to 64 bytes. VICE model: the resident part in RAM (standing in for IO1), the overlays in the GeoRAM page at `$DE00` capped at 128 bytes (standing in for IO2).
- **(b) A small agent with the logic on the Teensy.** About 250 bytes of 6502 code, unbanked:
  - 12 entry stubs
  - a send/wait loop
  - a few operations the Teensy sends back: return with A/X/Y/C, chain to the old vector, store a run of bytes from the window into RAM, copy RAM into the window, compare (for VERIFY), call a ROM routine and report back
  
  OPEN/CLOSE/CHKIN/... and the file table become C on the Teensy (host-testable), on top of `tdrive_mailbox` and the fast LOAD/SAVE code. The agent keeps nothing in the IO page across a call, so a nested entry during a ROM call is just a second request that the Teensy answers while the first waits. The cost is a new mailbox protocol layer, and a call that needs RAM contents (OPEN's name) takes one more round trip. VICE model: the agent in the GeoRAM page at `$DE00`.

**Firmware.** Not started.
- TDrive's handlers are gated on `Fab04_TDrive`, and `IOH_TDrive.c` calls `PerformDMA` and touches `KDS_State` / `KernalCheckArm` without guards.
- A plain-TR gate would compile TDrive and TDrive+SwiftLink without `TD_KernalImage`, the `KernalCheck` re-hook, the menu probe (the lazy scan is enough), the alt button and the REU variants.
- The plain TR's RAM budget must be measured from a `--target tr` build.
**Testing (VICE).**
- `make build/tdvec-vice.prg` links the block at `$C000` with the mock's mailbox at `$C800`.
- `make test-vector` (part of `make test`) runs `tools/tdrive_mock.py STOCK vector|vecscan build/tdvec-vice.prg` on the **stock** KERNAL: the PRG is written to RAM, then `SYS49152`.
- `vector` (no real drives):
  - nothing reaches the mailbox before the `SYS`; a second `SYS` is harmless
  - the scan, directory, LOAD (fast, BIG intact), VERIFY OK and VERIFY ERROR
  - 127/130-character names, the CHROUT regression, SAVE (fast), replace, 63, `@0:`, a SEQ round trip
  - `SEQTEST`, `DOSTEST`, `BLKTEST`, `RELTEST`, `DOS2TEST`, `CDTEST`
  - RUN/STOP+RESTORE (a jump to the NMI routine's `$FE66`) heals through `IMAIN`; a reset (`$FCE2`) needs the `SYS` again
  - a dead mailbox falls back to the stock code
- `vecscan` (true-drive 1541s at 8 and 10, ours at 9 and 11):
  - both error channels in one BASIC line (the real 1541's `CBM DOS V2.6 1541` through the chained stock code, then `73 TRTDRIVE`)
  - `FILE NOT FOUND` from the real drives, 5000 bytes from the real 1541 through the chained stock LOAD, the USB unit
  - byte-by-byte BASIC copies real → ours → real → ours, byte-exact (CHKIN/CHKOUT alternating between a real drive and ours)
- TDSUITE is not run here: its default-device and `SYS64738` checks are KERNAL-build features.
**Hardware, when a board is available:** the IO-execution soak test first, then the placement decision, the firmware gate and the menu install.

## 53. The agent: a 246-byte 6502 routine, the vector logic in C (VICE only; not on hardware)

The design is option (b) of section 52: the KERNAL's vectors point into `vector/tdagent.s`, which the Teensy serves from IO1 and which only carries messages. Everything else is `d64/tdrive_vec.c` on the Teensy, on top of the byte-level drive (`tdrive_mailbox`):
- OPEN through SAVE
- the file table
- "not ours" and the chain to the vector it replaced
- the lazy bus scan
- the KERNAL messages

The TR+ build is untouched: its KERNAL patch and the fast LOAD/SAVE commands stay as they are, and `tdrive_vec.c` only adds commands 20 and 21 (17-19 are DMA LOAD, SAVE and VERIFY, sections 49 and 51).

**Protocol.**
- **The frame.** A vector call writes it into the window: Y, X, A, P, the low byte of the entry's return address (the `JSR` it came through), and ST, open files, DFLTN and DFLTO. Then `CMD` = `VV_C_VEC`. The agent waits on the STAT token with no time-out: while its code is visible, the handler that serves it is running, and RUN/STOP+RESTORE gets out of a hang.
- **The answer** is a script in the window. Op codes are decoded by shifting:
  - `GO`: load Y, P, A, X and `JMP (WIN+126)`. This is a return (to an `RTS` in the agent), a chain to the old vector, or a KERNAL error exit (`$F6FB`+3(n−1)).
  - `POKE lo hi n data`: the data goes last byte first.
  - `PEEK lo hi n`: copies memory into the window, then `VV_C_CONT`.
  - `CONT`.
- **A ROM call** is a POKE of the routine into the operand of `ctramp`'s `JSR`, then a GO to `ctramp`. Its second `JSR` sends the result back as a frame from an entry of its own.
- **No zero page or RAM is used.** POKE, PEEK and ctramp patch their own operands, so the served page must keep the 6502's writes (GeoRAM does; the Teensy will have to).
- **Size.** 246 bytes, linked at `$DE08`, which leaves `$DE00-$DE07` to SwiftLink. That means the mailbox registers have to leave IO1 on hardware (to IO2 `$DF00-$DF7F`, free without an REU). The window stays at `$DF80`.

**Fast paths.** CHROUT, CHRIN and GETIN with DFLTO/DFLTN below 4 (screen, keyboard, tape, RS-232) jump straight through the old vectors held in the agent (`old_bsout` etc., which INSTALL writes). Printing and typing never wait for the Teensy. GETIN on a device of 4 or above uses the BASIN entry; stock runs the same serial code for both.

**Entries.** INSTALL (the `SYS` address, `$DE14` = 56852 in the VICE build), OPEN, CLOSE, CHKIN, CKOUT, CLRCHN, BASIN, BSOUT, CLALL, LOAD, SAVE, IMAIN. The numbers and offsets are in `d64/tdrive_vec.h` and asserted in the source.

**Engine.**
- **Protothreads.** Each call gets a context. A handler that needs memory or a ROM routine yields (`PEEK`, `CALL`, `CONT` macros; resume points from `__COUNTER__`) and goes on at the next frame. The handlers are an `if` chain: a `switch` would capture the resume `case` labels.
- **Nested calls.** A call that arrives while a context waits for a ROM routine's result (for example the CLRCHN of a KERNAL error exit) runs on a context above it.
- **Leftover contexts.** A context waiting for anything else is left over from RUN/STOP+RESTORE and is dropped when the next call arrives. A frame nobody waits for gets a return with C set and A = 5.
- **What the handlers do:**
  - **OPEN** calls the old OPEN with the name length set to 0 (the stock code fills the table), then sends LISTEN/SECOND, the name in PEEKed pieces, and UNLISTEN.
  - **CLOSE** sends the close, then sets bit 7 of the entry's SA so the stock CLOSE only drops it.
  - **CHKIN/CHKOUT** sets `$B8-$BA` and `$99`/`$9A`.
  - **LOAD** calls "SEARCHING FOR", opens byte by byte, calls "LOADING"/"VERIFYING", then streams 118-byte POKEs. VERIFY PEEKs the same pieces and compares them in C. At the end it sets `$AE/$AF` and ST, and returns X/Y.
  - **SAVE** calls "SAVING" and streams PEEKs.
  - **Bus scan.** The first OPEN/LOAD/SAVE of a run with an automatic unit runs the scan as ROM calls to the real `$FFB1`/`$FF93`/`$FFAE`.
  - **IMAIN** re-hooks after a RESTOR, as `v_main` did (section 52).
- **Names of any length work.** They are PEEKed in pieces; the 128-byte window limit of section 52 is gone.

**Tests.**
- `tests/test_vvec.py` (in `make test-d64`): a Python stand-in for the agent runs the engine's scripts against a 64 KB image. It covers INSTALL and its idempotence, the fast-path vectors, a wedge kept as the old vector, chaining with the registers intact, the IMAIN re-hook (and leaving a later wedge alone), a CLRCHN arriving during "SEARCHING FOR" followed by FILE NOT FOUND, a SAVE/LOAD/VERIFY round trip, and leftover contexts.
- `make test-agent` (part of `make test`): `tools/tdrive_mock.py` scenarios `agent` and `agentscan` on the stock KERNAL. The agent sits in GeoRAM's first page (the stand-in for the served IO1 page) and the mock calls `vvec_poll`. They run the checks section 52 described, minus the dead-mailbox case. A 6000-byte LOAD takes 59 round trips; a small SAVE takes 7.

**Not done yet.**
- **Firmware:** the plain-TR gate (section 52), the served page in the IO1 handler (it must keep the 6502's writes), the registers moved to IO2, and the menu installing the agent at launch.
- **Hardware:**
  - the IO-execution soak test (section 52);
  - the per-call latency, which decides whether BASIC loops doing GET#/PRINT# to a disk file feel slower than on the TR+ (each byte is one round trip there as well);
  - the STOP key, which LOAD and SAVE do not check (the KERNAL patch's fast paths do not either).

## 54. The agent in the firmware: "TDrive" on the plain TeensyROM, "TDrive Agent" on the TR+ (0.9.0.58; host tests and both firmware builds; not on hardware)

**Gates** (`Common_Defs.h`, set by the patch):
- `TDrive_Agent`: both boards.
- `TDrive_Any`: anything both kinds of TDrive share. That covers the remote get/set commands, the listing bypass while a program runs, the EEPROM device numbers, the handler remap and TDrive Config in the TR menu's Utilities.
- `Fab04_TDrive`: as before, the KERNAL handlers on the TR+ only.

`firmware/IOH_TDrive.c` stays the one glue file. Its KERNAL parts (the image, the DMA read, the menu probe, the banner bytes, `InitHndlr_TDrive`, `IO1Hndlr_TDrive`) are under `Fab04_TDrive`. The polling core is `TD_PollCommon(did)`, and `tdDrivePoll` is the running handler's drive poll, which the remote control's quiet wait calls. `TD_IsKernalHandler` names the handlers that load a KERNAL; `TD_IsHandler` adds the agent.

**`firmware/IOH_TDriveAgent.c`:**
- **IO1:** a 256-byte RAM1 page holding `TD_Agent` at `$DE08` (`td_agent.h`, from `tools/build_agent.py`). It keeps the 6502's writes, which are the agent's self-patched operands, and is refreshed from flash at every init. `$DE00-$DE07` are unanswered.
- **IO2:** the mailbox registers at `$DF00-$DF0A`, with ID `$D6 $64` at `$DF09/$DF0A`, and the window at `$DF80`.
- **Polling:** `vvec_poll`.
- **`TDrive_AgentPreStart()`**, called first in `KERNALPreStart()` (outside its Kernal Replace block, so it runs on the plain TR too), runs the drive's PreStart (`TDrive_PreStart(true)`: SD/USB, auto-mount, remembered mounts) and returns before any KERNAL is loaded. It skips the menu probe, so `rwRegScratch` stays 0 and the menu doesn't probe; the engine's lazy scan runs instead.
- **The list.** On the TR+ the agent comes after the four KERNAL handlers and before Kernal Replace, so a stored default index of Kernal Replace or Debug from 0.9.0.47 or earlier now selects the next entry down. (Since 0.9.0.71 all five TDrive entries come after GeoRAM, upstream's last, with the agent last.) The menu shows its name in the Special IO list: "TDrive Agent" on the TR+, "TDrive" on the plain TR. With the agent as the default, TDrive Config runs with it, and REU or SwiftLink programs keep their own handlers, because there are no combined agent handlers yet.

**Launch.** The menu's PRG loader (`PRGLoadStartReloc.s`, in the tape buffer, shared by both boards) waits for the handler swap. Then, if `$DF09/$DF0A` read `$D6 $64` and `$DE14` holds a `JSR` (the INSTALL entry), it calls `$DE14` with A = `VV_LAUNCH` (`$A5`). For a launch INSTALL the engine first compares the vectors with the ROM's own RESTOR and INITV tables (`$FD30`, `$E447`). If the program changed any of them (an autostart PRG loaded over them), it leaves them alone and returns C set. After a reset, `SYS 56852` hooks again.

**Patch generation.** `make_tr_patch.sh` now also edits `PRGLoadStartReloc.s` and copies `tdrive_vec.c/.h`, `IOH_TDriveAgent.c` and the generated `td_agent.h`. The owner's TeensyROM checkout has local edits (the teensyrom-snoop `0.9-sn3` build: `Common_Defs.h`, `ISRs.c`, `SerUSBIO.ino`, `Teensy.ino`, `TeensyROM.h`, `WriteSnoop.*`, `snoop/`). So 0.9.0.58's patch was made from a copy of that checkout with those four files replaced by the pristine blobs (matched by git blob hash in the other local checkouts). Before regenerating, that tree reproduced 0.9.0.47's committed patch byte for byte. At the rebase onto bleeding-edge (0.9.0.52: DMA LOAD, the mailbox gate) the same tree reproduced 0.9.0.52's committed patch byte for byte first; the branch's numbers moved with it: REV 48 to 53, sections 45-47 to 50-52, the agent's commands 17/18 to 18/19 (17 is `VIO_FLOAD_DMA`). The firmware was built in a copy of it with the snoop files removed.

**Fit.** Both targets built as 0.9.0.48, before the rebases onto 0.9.0.52, 0.9.0.56 and 0.9.0.57 (not measured again since; CI builds the rebased tree). The RAM2 column predates section 50: no TDrive data is `DMAMEM` any more (the agent's `vvecStore` included), so those bytes are now RAM1 variables. Main image, against stock 0.9 built from the same tree and toolchain:

| Board | RAM1 free for locals | RAM1 variables | RAM1 code | RAM2 | Flash code |
|---|---|---|---|---|---|
| Plain TR | 122,748 → 116,924 (−5,824) | +5,824 | +1,360 (padding 6,328 → 4,968) | +8,448 | +51,480 |
| TR+ (all TDrive handlers, agent included) | 79,868 → 65,820 (−14,048) | — | +1,744 (padding 26,824 → 25,080) | +8,448 | +53,960 |

On the plain TR, RAM1 variables include the served page (256 bytes), the registers and window, and the glue's units.

**Tests.**
- `tests/fw_host`: the TR+ configuration checks the agent's name, wiring, `TD_IsHandler` / `TD_IsKernalHandler` and the remap with the agent as the default. `tests/fw_host/plain.cpp` builds the glue and the agent with `-DPLAIN_TR` (no `Fab04_*`) and drives it through IO1/IO2: the served bytes, open bus at `$DE00-$DE07` and `$DF0B-$DF7F`, kept writes and their reset at init, the ID, DEV0, and an INSTALL frame answered with a PEEK of `$0302`.
- `tests/test_vvec.py`: the launch-install rule.

**Not checked:**
- the menu's loader change in VICE (the TR menu does not run there);
- anything on hardware: the IO execution timing (section 52), the latency, the launch install;
- the RAM-budget numbers against stock.

The NativeEthernet late-ISR fix (the `loop()` poll, PR #85) is TR+ only: on a plain TR with Ethernet initialized, late phi2 interrupts could hit the agent's opcode fetches.

## 55. The shared disk image engine (0.9.0.61; host tests and the TR+ firmware build; not on hardware)

The engine in `d64/` went into the TeensyROM fork as `Source/Teensy/DiskImage` (from `b74ce37`), where GEOS's installer and boot-file reader,
the TR block device and the menu's D64/D71/D81 browser and loader use it. It grew there: placement macros (`VD_COLD`, `D64_FLASH`) in
`d64.h` with `DiskImage.h` setting them for the firmware and including `d64.c` once for the unity build; `d64_open_exact`; the pre-write checks
`d64_blocks_allocatable`, `d64_dir_check`, `d64_dir_room`; `d64_alloc_next`; and three behaviour changes. TDrive's patch still carried its own
older copy in `tdrive/`, so a tree with both had two definitions of every engine function in the one translation unit.

Now the fork's `kernalreplace-fixes` branch (`7b3c3294`: upstream `d1a7ab79`, the five `shared-disk-*` commits, then
`kernalreplace-fixes.patch` as a commit) is the base (`firmware/UPSTREAM` holds the commit and the fork's URL; `build_firmware.sh` reads both).
- `d64/d64.c`, `d64.h` and `DiskImage.h` here are byte-identical copies of the tree's, for the ctypes tests, the VICE mock and `fw_host`.
  `make_tr_patch.sh` stops unless all three match the tree. A change to the engine is made in TeensyROM and copied back.
- `IOH_TDrive.c` includes `../../../DiskImage/DiskImage.h` in place of `../tdrive/d64.c`; the patch's `tdrive.h` includes
  `../../../DiskImage/d64.h` (rewritten by `make_tr_patch.sh`; in this repository it stays `"d64.h"`). `tests/fw_host/run.py` lays out the same
  tree (`Source/Teensy/MinimalBoot/Common/{IO_Handlers,tdrive}` and `Source/Teensy/DiskImage`) and makes the same rewrite.
- `make_tr_patch.sh` applies `kernalreplace-fixes.patch` only when the tree does not already have it (`git apply --reverse --check`).

What the drive inherits:
- `@:` (`d64_create` with replace) no longer scratches the old file first: it stays until the new one closes (`d64_wfile_t.rep`), as on a
  1541. Both need room at once, so a nearly full disk gives `72` where scratching first would have fitted, and the old file is left as it was.
  A locked old file is `26` at the open.
- The allocator, having run past the last track from a file's current track, searches from the first data track once more before `72`.
- A failed `d64_close_write` removes the file (an append: puts it back).
- `d64_build_dir` returns `int`: the length, `D64_E_BUF` or the read error (TDrive builds its own listings and does not call it;
  `tools/d64py.py` returns `b""` for an error). The new codes `D64_E_BUF` / `D64_E_BAM` map to `74` in `err_from` (only the pre-write checks
  return `D64_E_BAM`, and TDrive does not call them yet).

**Writes reach the card through `DiskImage/WriteBack.h`**, the policy the TR block device uses. The unit's own copy of it (`dirty`,
`lastWriteMs`, `TD_FlushIdleMs` = 250 ms) is gone. The mounted image is an SdFat `FsFile` opened on the unit's `FsVolume`
(`stcVDUnit.vol`: `SD.sdfs`, or `firstPartition.mscfs` for the USB stick; both public, and the same volumes the `FS` objects use): SD.h's
`File::flush()` returns nothing, so a failed sync used to count as done. Now:
- `TD_WriteSector` calls `ImageWriteBackWrote`; the poll syncs when `ImageWriteBackDue` and the mailbox has also been quiet that long (as before:
  SD access can mask interrupts, so not in the middle of a LOAD).
- `TD_Flush` passes `img.sync()` to `ImageWriteBackSynced`: a failure stays dirty, is retried after the next idle period and is reported once
  on the serial console.
- `TD_CloseImage` (unmount, and `InitHndlr` for an image a previous run left open) closes, which syncs, reports a failed close and forgets
  the state. Before, an unmounted or abandoned `File` stayed open until the next mount's assignment closed it.
- The mount opens with `O_RDWR`, else `O_RDONLY`: no `O_CREAT`, so (as with the old `FILE_READ` probe first) nothing is created.
Everything else on the card (listings, plain files, the sidecar, `hf` files) stays on SD.h's `File`. `tests/fw_host/stub.h` has an `FsFile`
whose `sync()` fails on `g_sync_fail`.

Nothing else in the base commits duplicates the patch: the GEOS, block device and menu commits touch no file the patch edits, and the
Kernal Replace commit is `kernalreplace-fixes.patch` itself. `MenuDisk.h` is the menu's read-only view (it also opens short D64s down
to 171520 bytes); TDrive keeps `d64_open_size` and its 174848-byte minimum.

Tested: the unit tests (`make test-d64`), `tests/fw_host` (both DMA builds, with the stock ROM), `make test`, the regenerated patch
applied to a `git archive` of `kernalreplace-fixes` and to a fresh fetch of `firmware/UPSTREAM`, and the TR+ build from it
(`TeensyROM+_0.9.0.61_full.hex`; main image RAM1 free for locals 54940). Against the TeensyROM `tdrive` branch the patched tree differs
only in the two engine files gone, the includes, and the write-back.

## 56. The agent on a C128 in 128 mode (0.9.0.62; host tests and VICE `x128`; not on hardware)

**Why the agent.** In 128 mode the MMU ignores GAME and EXROM: a cartridge never replaces the C128's own KERNAL, so none of the
KERNAL handlers (the patched C64 KERNAL, sections 41 and 49) can work there. Upstream's 128-mode launch (TeensyROM #96, `C128Prg.ino`) also
turned up the hazard that a KERNAL handler armed in 128 mode drives C64 KERNAL bytes against the C128's ROM; upstream's #98 drops Kernal
Replace for such a launch. The agent (sections 52-54) needs nothing from the cartridge port but IO1/IO2, which sit at `$DE00/$DF00` in
128 mode as well, so the C128 version is the agent with a second set of KERNAL addresses in the engine. **The agent's bytes are the
same** (`td_agent.h` is unchanged); only `d64/tdrive_vec.c` and the launch path changed.

**The KERNAL profile** (`vv_kernal[]` in `tdrive_vec.c`), read from the ROMs (VICE's data folder: KERNAL 318020-05, BASIC 7.0
318018-04 / 318019-04; 315078-03, 318034-01 and 325172-01 differ from -05 only in `$FC80-$FE8B`, which the profile does not touch; the
1985 318020-03 is not checked):

| | C64 (901227-03) | C128, 128 mode |
|---|---|---|
| vectors `$031A-$0333`, zero page `$90 $98 $99 $9A $AE-$C4` | | the same |
| file tables LAT / FAT / SAT | `$0259` / `$0263` / `$026D` | `$0362` / `$036C` / `$0376` |
| "SEARCHING FOR" / "LOADING" / "SAVING" | `$F5AF` / `$F5D2` / `$F68F` | `$F50F` / `$FC4A` (copies `$AE/$AF` to `$AC/$AD`, then `$F533`) / `$F5BC` |
| error exits 1-9 | `$F6FB` + 3(n-1) | `$F67C` + 3(n-1) |
| RESTOR's table | `$FD30` | `$E073` |
| the re-hook entry's vector | IMAIN `$0302` (`$A483`; INITV's copy at `$E449`) | BASIC 7's warm start `$0A00` (`$4003`; see below) |
| name and data banks | | FNBANK `$C7`, BA `$C6` |

The stock vector values (`stock[]`) are only used before INSTALL has read the real ones. The bus scan's `$FFB1`/`$FF93`/`$FFAE` and
the jump table's layout are the same.

**Which machine.** INSTALL first PEEKs the jump table's LOAD at `$FFD5`: `JMP $F265` is the C128's 128-mode KERNAL, anything else a C64
(or a C128 in C64 mode, `JMP $F49E`). So one served agent covers a launch into either mode, Exit to C128 BASIC, `GO64`, and a reset
into the other mode, with no flag from the firmware. It costs a C64 INSTALL one more round trip.

**Banks.** BASIC 7 keeps its strings, and so most file names, in bank 1 (FNBANK), and BLOAD/BSAVE take any bank (BA). The agent runs
in I/O, so it can only switch to a configuration with I/O in: the engine POKEs `$FF00` with the KERNAL's GETCFG value for the bank
(`$F7F0`) with bit 0 cleared (`$3E` bank 0, `$7E` bank 1). The agent is unchanged: a POKE to `$FF00` is an ordinary POKE. The caller's
configuration is PEEKed once per OPEN, LOAD and SAVE (one round trip) and put back after every banked op. A banked PEEK leaves the bank
switched in while the agent sends its data; the next script starts by switching back (`BPEEK`). A banked LOAD POKEs 108 bytes at a
time (`VV_CHUNK_B`: the two `$FF00` POKEs share the window). Interrupts meanwhile are safe: both RAM banks carry the KERNAL's
trampolines at `$FF05` (IRQ `$FF17`, NMI `$FF05`) and the CPU vectors, which save `$FF00`, switch to the system bank, and restore it
(read in VICE). Not reachable this way: the RAM under `$D000-$DFFF` in banks 0 and 1 (I/O is in; the C64 version has the same limit
under its I/O, as had the stock C64 KERNAL).

**The re-hook entry moved to `$0A00`.** In VICE, typing a program line crashed into a BRK in the character ROM: BASIC 7 runs much of
the time with PCRC (`$FF03`, configuration `$01`: bank 14, the character ROM where I/O would be) and jumps through IMAIN from there,
so a vector into I/O cannot be IMAIN on a C128. The KERNAL vectors themselves are called in the system bank with I/O in (checked with
an exec checkpoint on the agent page: every CHROUT/CHRIN fast path ran with `$FF00` = `$00`). RUN/STOP+RESTORE's NMI routine (`$FA53`)
runs RESTOR, IOINIT and CINT, then `JMP ($0A00)` in the system bank, and RESTOR leaves `$0A00` alone; so on the C128 the entry hooks
`$0A00` (stock `$4003`, BASIC 7's warm start) instead. A reset is a BASIC cold start, which sets `$0A00` back: the drives are gone until
`SYS 56852`, as on the C64. A reset back into the TR menu goes to C64 mode at `$E242` (the menu cartridge's GAME/EXROM) before the
KERNAL could jump through `$0A00`. The launch INSTALL compares `$0A00` with `$4003` instead of INITV's copy.

**Smaller C128 differences in the engine.** CLOSE with C set leaves a drive's command channel open on the drive, as the stock `$F1CF`
does (DCLOSE). "LOADING" (`$FC4A`) gets `$AE/$AF` = the start address first, as the stock LOAD sets them (the C64 path now does the
same; `$F5D2` ignores them). OPEN, LOAD and SAVE PEEK the zero page up to `$C7`.

**Drive bugs BASIC 7 found** (`d64/tdrive.c`; a C64 sending the 1541 manual's forms had them too): `R0:NEW=0:OLD` kept the
`0:` on the old name (62), the second and later names of `S0:A,0:B` kept theirs, and `C0:A=0:A,0:B` (CONCAT) answered 63 where a 1541
appends B to A. A true-drive 1541 in VICE (`agent128scan`) answers `00, OK` to the last and grows A, and `63` when the existing new name is
not the first source. `cmd_copy` now hands `C:A=A,...` to its own `concat_into` (`d64_append`, then the other sources), and anything else
to the shared engine's `d64_copy`, which stays byte-identical to the fork's `DiskImage` copy (section 55). Unit tests in `tests/test_tdrive.py`.

**Firmware.**
- `TDrive_C128Launch()` (`IOH_TDriveAgent.c`) is called from upstream's `LaunchC128BasicPrg()` (`C128Prg.ino`), after #98's own Kernal
  Replace line, once the launch is certain. With any TDrive Special IO as the default (the four KERNAL ones or the agent, through
  `TDriveSwift_Remap`) it sets `rwRegNextIOHndlr` to the agent for this launch only (as #98 does; `InitHndlr_TeensyROM()` reads the
  default back from EEPROM on the next return to the menu) and runs the drive's PreStart (SD/USB, the auto-mount from the image the
  program was picked from, the remembered mounts), which `KERNALPreStart()` does for a C64 launch. That also keeps the KERNAL handlers'
  bus hook off the C128's ROM. The menu's bus probe is not run; the engine scans on the first OPEN/LOAD/SAVE (since
  0.9.0.65 at the boot loader's INSTALL, for the start-up message: section 59).
- The boot ROM's loader (`C128PrgBoot.asm`) calls INSTALL (`$DE14`, A = `$A5`) once the handler swap is done and the system bank is
  back, before it types RUN, with the same ID check as `PRGLoadStartReloc.s`. `make_tr_patch.sh` edits it and rebuilds
  `C128PrgBoot.bin.h` with the TR's `build-c64.mjs`. The loader still fits its page.
- **Exit to C128 BASIC** (an empty program, no boot ROM) got the agent and the PreStart, but nothing called INSTALL: `SYS 56852`. Since
  0.9.0.63 it goes through the boot ROM as well (section 57).
- REU and SwiftLink combinations are not offered in 128 mode (the agent has none, section 54): a TDrive+REU default runs the agent alone.
- The patch applies on the fork's `7b3c3294` (section 55), which has upstream's #96 and #97 but not #98 (plain Kernal Replace dropped for
  a 128-mode launch); the `TDrive_C128Launch()` hunk anchors on the `"Starting C128 mode"` line, so it applies with or without #98.

**Tests.**
- `tests/test_vvec.py` `C128Test`: the engine against a model of the MMU (two RAM banks, the system bank's ROMs, the common page,
  `$FF00`): INSTALL and the C128 stock vectors, the launch INSTALL against `$E073` / `$0A00`, the machine told from `$FFD5` (and back to a
  C64), SAVE/LOAD/VERIFY with name and data in bank 1 (bank 0 untouched), SAVE from bank 0 under BASIC 7's ROM, the caller's `$0E`
  configuration put back, OPEN/CHKIN/CLOSE through `$0362`, CLOSE with C set, FILE NOT FOUND through `$F685`, the re-hook through `$0A00`.
- `tests/fw_host`: `TDrive_C128Launch` with each TDrive default (the agent, PreStart run, no KERNAL banner bytes, no menu probe asked) and
  with others (untouched); the plain TR's build too; the INSTALL answer starts with the `$FFD5` PEEK.
- VICE, `make test-agent` (`agent128`, `agent128scan`; skipped without `x128`): `x128` with its own ROMs, the agent in GeoRAM as for the
  C64, the mailbox in RAM at `$3F00/$3F80` (below `$4000`, RAM in the system bank) mirrored into both RAM banks. Not installed: the stock
  KERNAL, nothing reaches the mailbox; `SYS 56852,165` (the launch INSTALL); `DIRECTORY`, `CATALOG`, `LOAD"$"`, `DLOAD` + `RUN`, FILE NOT
  FOUND and `DS`/`DS$`, a 6000-byte `LOAD` and `VERIFY` (OK, then VERIFY ERROR), `BLOAD` into bank 1 with the name in a string variable,
  `BSAVE` from bank 1, a 130-character name from bank 1, `DSAVE`, `DVERIFY`, `DSAVE` over an existing file (63) and with `@`,
  `DOPEN`/`PRINT#`/`INPUT#`/`DCLOSE`, `APPEND#`, `PRINT#` of numbers (CHROUT's A), `COPY`, `RENAME`, `CONCAT`, `SCRATCH`, `COLLECT`, `FAST`
  (2 MHz: VICE says nothing about the bus timing), `BOOT` (a boot sector on 1/0 whose code runs), RUN/STOP+RESTORE through `$FA53`
  (hooked again), a reset (the stock vectors, `$0A00` = `$4003`), `SYS 56852` after it, and last `HEADER` (`N:`, the image emptied). `agent128scan` adds a true-drive 1541 at 8 (ours at
  9 after the scan): both error channels in one line, FILE NOT FOUND from the real drive, a 5000-byte `BLOAD` from it through the chained
  stock LOAD, and byte-by-byte BASIC copies real -> ours -> real -> ours, byte-exact.
- The boot ROM: upstream's `tools/c128/c128prgboot-run.test.mjs` (4 tests) passes on the patched ROM; a one-off variant of it with the
  agent's ID answered saw the loader call `$DE14` with A = `$A5` and `$FF00` = `$00`, then type RUN (not committed: it is upstream's file).

**Not done.**
- **Hardware.** Nothing of this has run on a C128 in 128 mode, and the agent itself (section 54) has not run on hardware either. First:
  the IO-execution soak test of section 52 on a C128, at 1 MHz and in FAST mode. At 2 MHz every opcode the agent runs is a Teensy IO
  answer; whether the C128 stretches IO accesses in FAST mode, and whether the Teensy's answer meets the 2 MHz timing, decides whether a
  FAST program can use the drive at all. Upstream's `C128FastTest` (Test+Diags) is the tool.
- 80 columns: VICE ran the 40-column screen only (the KERNAL's editor does both; nothing here depends on it).
- A program that calls the KERNAL with the character ROM banked in (bank 14) crashes into it, as on the C64 (section 52's table).
- The 318020-03 KERNAL (1985) and other BASIC 7 revisions; JiffyDOS-128 and other replaced C128 KERNALs.
- A real 1571's burst mode on the same bus (`agent128scan` has a 1541): our devices never reach the stock serial code, theirs is chained.

## 57. Exit to C128 BASIC installs the agent; the Alt button under the agent (0.9.0.63; host tests and the boot ROM in upstream's 6502 emulator; not on hardware)

**Exit to C128 BASIC.** Upstream's Utilities entry is an empty `$1C01` program (`01 1C 00 00`); `LaunchC128BasicPrg()` sends it to
`ExitToC128Basic()`, a reset with no ROM, so nothing ran the agent's INSTALL after it (section 56: `SYS 56852`). `TDrive_C128Launch()` now
returns whether it chose the agent, and with the agent the empty program takes the program path instead (`StartC128Prg()`, the boot
ROM): the loader streams the two zero bytes (BASIC 7's text then ends at `$1C03`, as after `NEW`), waits for the handler swap, calls
INSTALL, and for an empty program goes straight to BASIC's warm start without typing `RUN`. Without a TDrive default upstream's path is
unchanged. Two edits in `make_tr_patch.sh`: the `if` in `LaunchC128BasicPrg()` (both forms under `TDrive_Agent`) and three compares in
`C128PrgBoot.asm` after the INSTALL call (`prgEnd` = `BASIC_START + 2`).
Tests: upstream's `tools/c128/c128prgboot-run.test.mjs` (4) passes on the patched ROM; a one-off variant of it (not committed: it is
upstream's file) with the agent's ID answered: the empty program calls `$DE14` with A = `$A5` and `$FF00` = `$00`, leaves `$1C01` = 0,
`$1210` = `$1C03` and an empty keyboard buffer; a 300-byte program gets INSTALL and `RUN`. `tests/fw_host`: the return value.

**The Alt button under the agent (TR+).** Disk switching (section 22) was only wired by `InitHndlr_TDrive()`, so under TDrive Agent
(on a C64, and on a C128 in 128 mode, where the agent is the only TDrive) the button did nothing. `InitHndlr_TDriveAgent()` now calls
`TD_AltButtonInit()` as well (the button's setting must be "None", as before); the taps are counted in `TD_AltPoll()`, which the
agent's poll already reached through `TD_PollCommon()`. The plain TR has no Alt button.

**The flash by DMA.** The KERNAL handlers' flash is done by the patched KERNAL's IRQ routine (`irq_border`), which reads the BORDER
register; the agent has no IRQ hook. So the sequencer got an output hook, `tdBorderOut` (NULL for the KERNAL handlers, which
`InitHndlr_TDrive()` sets), and the agent's `TD_AgentBorder()` carries out each request on the TR+ by DMA:
- one hold of the CPU (`HoldC64()`) per request, two transfers inside it (`SetUpDMA`, `DMA_State = DMA_S_TransferExecuting`, wait for
  `DMA_S_TransferComplete`, as `FinishDMA()` does after its start handshake), then `CloseDMA()`;
- read `$D020-$D03F`; write `$D020` only if it is the VIC: `$D020-$D02E` with the top nibble set (the colour registers read back
  that way) and `$D031-$D03F` = `$FF` (unused, on a C64 and on a C128's VIC-IIe). With I/O banked out (`$01` on a C64; on a C128 a
  configuration with RAM or the character ROM at `$D000`, which BASIC 7 itself uses through PCRC) nothing is written; the request is
  tried again on every `TD_AltPoll()` while it is the current one. The CPU stays held between the check and the write, so the
  configuration cannot change in between;
- SAVE reads the colour (low nibble); SET and RESTORE write; nothing is flashed until a SAVE has worked; never while the host holds
  the C64 (`isFrozen`).
Upstream writes `$D011` by DMA the same way (`FileParsers.ino`); DMA writes while a program runs passed DMATEST (section 48), but DMA
*reads* of a running program have crashed some programs (CLAUDE.md, remote commands), and each flash step is one. 80 columns (the VDC)
are not flashed: its address register cannot be read back, and a write between a program's `$D600` and `$D601` accesses would corrupt
its next VDC access. On a C128 in FAST mode the VIC is off and the TR+'s DMA timing is untested.
Tests (`tests/fw_host`): the button wired under the agent and the KERNAL handler's hook NULL; a two-flash sequence with a VIC-like
`$D020-$D03F` (`$F6` -> `$F5` -> `$F6` -> `$F5` -> `$F6`, one hold per change); with I/O banked out nothing written, and once it is back the
flash completes and ends on the saved colour; no hold while `isFrozen`. Not on hardware.

## 58. The border flash by DMA under every handler; the BORDER register and `irq_border` dropped (0.9.0.64; host tests; not on hardware)

Section 57's DMA writer (`TD_AgentBorder()`, then only the agent's) now does the Alt button's flash under the KERNAL handlers too, so
the KERNAL no longer needs a mailbox register or an IRQ hook for it. The writer moved to `firmware/IOH_TDrive.c` as `TD_BorderDMA()`
(same rules: one `HoldC64()` per request, `$D020` written only when `$D020-$D03F` read as the VIC, retried from `TD_AltPoll()` while
I/O is banked out, never while `isFrozen`); the output hook `tdBorderOut` is gone, the sequencer calls it directly and keeps its request
in `tdBorderReq`. The sequencer's rhythm is unchanged (SAVE, 100 ms, SET 250 / RESTORE 750 ms per flash, 100 ms after the last).
KERNAL: `irq_border` and the retargeted `JSR $FFEA` at `$EA31` (`P_EA32`) are removed, so the IRQ routine is stock again and `$9C` is no
longer used; `tools/build.py` no longer checks for that `JSR`. `P_F8E2` drops from 678 to 643 of 683 bytes.
Mailbox: register 8 (`$DE18`, `VIO_BORDER`) is removed, but its offset stays a gap (an unused byte in `vio_hot_t` that reads 0), so
`ID0`/`ID1` keep `$DE19/$DE1A`. Moving them down one was considered and rejected: what answers there during a launch reset (and under a
resident TDrive KERNAL) is the TR menu's IO1 handler, whose `$DE18` is `wRegSearchLetterWAIT` (the last search letter; a shifted V is
`$D6`) and `$DE19` `rRegSIDInitHi` (`$64` for a tune at `$64xx`). That pair could pass for the IDs, and `td_here` (section 45) would then
write `$DE11`/`$DE15`, the menu's EEPROM-stored MIDI and timezone settings; at `$DE19/$DE1A` the first ID byte is a SID init high byte,
never `$D6` (I/O space). Skipping offset 8 in `IO1Hndlr_TDrive` instead would add a compare before every answer (bus timing margin).
The agent's IO2 IDs (`$DF09/$DF0A`) and the two menu loaders that check them are unchanged too.
A resident TDrive KERNAL built before this change (an EPROM, a MEGA65 core) is "another revision" to the firmware (section 45): it
keeps its drives, its `irq_border` reads 0 from the gap (not a request) and so its border is no longer flashed. Rebuild `kernal-tr.bin`.
Gains: the flash no longer depends on the program keeping the KERNAL IRQ (one that masks it or replaces `$0314` without chaining to
`$EA31` now gets the flash), and the 37 bytes are free. Costs: every flash step is a DMA *read* of a running program (CLAUDE.md, remote
commands: DMA reads have crashed some programs) under the KERNAL handlers as well now; with I/O banked out at the moment of a step the
flash waits until it is mapped in (the IRQ routine ran with I/O mapped in by definition).
Tests: `tests/fw_host` runs the section-57 checks under both the KERNAL handler and the agent (two-flash sequence, I/O banked out, the
host's hold); offset 8 reads 0 (`tests/test_vio.py`, `tests/fw_host`). `tests/test_irq_border.py` and `make test-border` are removed.

## 59. The drives in the C128's start-up message (0.9.0.65; host tests and VICE `x128`; not on hardware)

**What.** On a C64 the patched KERNAL prints the drives in the banner's second line (section 38). In 128 mode the KERNAL and BASIC 7 are
the C128's own, so nothing printed them. Now the line BASIC 7's start-up message ends with, `ALL RIGHTS RESERVED` (row 4, centered),
becomes

```
 ALL RIGHTS RESERVED  TDRIVE SD 8 USB 9
```

one space and 38 characters in 40 columns (column 1), column 21 in 80, with the C64 banner's unit fields: `SD 8` / `SD10` / `NOSD`,
`USB 9` / `USB11` / `NOUSB` (absent, or no number left).

**Who prints it.** The agent's engine (`d64/tdrive_vec.c`), at the launch INSTALL (A = `$A5`) that the C128 boot ROM's loader calls
before BASIC's warm start prints READY (sections 56 and 57): Exit to C128 BASIC and every 128-mode program launch. Nothing changes in
the agent, the boot ROM or the firmware glue. After the vectors are hooked:
- PEEK `$D7` (MODE, bit 7 = 80 columns) to `$EC` (the cursor, `TBLX` `$EB` / `PNTR` `$EC`).
- Is the message there? 40 columns: row 4 of the screen at `$0400` must read `ALL RIGHTS RESERVED` (screen codes). 80 columns: the VDC's
  memory is not read (that takes register writes between the program's own `$D600`/`$D601` accesses, section 57), so the cursor must
  be where the message leaves it, column 0 of row 5 or 6 (VICE: row 5 when the loader runs). Otherwise nothing is printed (a cleared or
  scrolled screen, a hand-typed `SYS 56852,165` in 80 columns), and a C64's INSTALL never prints anything.
- The bus scan runs here, not on the first OPEN / LOAD / SAVE, so the numbers shown are the ones the drives keep: the same LISTEN +
  SECOND `$6F` probe through the KERNAL, moved into one block that the INSTALL (`c->scan = 2`) and OPEN / LOAD / SAVE (`c->scan = 1`)
  share. It costs the launch the probe of the numbers up to the first free one (a few ms per absent device); a later OPEN does not scan
  again (`scan_state` 3).
- PLOT (`$FFF0`, C clear) to row 4, the column; the editor's PRINT (`$C00C`, what CHROUT does for the screen) for each of the 38
  characters; PLOT back to the saved cursor. One agent round trip each, 41 in all: the C128 has no "print this string" routine the
  agent could call (PRIMM reads the text after its JSR, which would be the agent's own page). The editor writes the colour too and
  handles either screen; the text never reaches the row's last column, so no line link changes.

**Tests.** `tests/test_vvec.py` (`C128Test`): the line in 40 columns (column 1, cursor put back), in 80 (column 21, `USB11`), nothing for
a row 4 that is not the message, for the cursor elsewhere in 80 columns, for an INSTALL without A = `$A5`, for a refused launch INSTALL
and on a C64; automatic numbers with a real drive at 8 (`SD 9 USB10`, the scan at INSTALL, none on the next LOAD). VICE `agent128`:
after `SYS 56852,165` row 4 reads ` ALL RIGHTS RESERVED  TDRIVE SD 8 NOUSB`, READY. lands where BASIC 7 puts it after any SYS, and DEV0/DEV1
are settled before the first OPEN; `agent128scan` (true-drive 1541 at 8) the same with `SD 9 USB10`. The 80-column path is only in the
unit test (the mock types its `SYS` at a READY prompt, where the cursor rule says no).

**Not done.** Hardware. The 80-column case in VICE through the real boot ROM. The C128's banner text of other BASIC 7 revisions is not
checked (VICE's 318018-04 / 318019-04: `(C)1986`); only the last line is matched.

## 60. The border flash by DMA crashed running programs; back to the IRQ routine (0.9.0.66; host tests; the cause found by reading the ISR, not on hardware)

**Report (owner, hardware, 0.9.0.65).** Every Alt-button disk switch under TDrive crashed the machine: the screen got corrupted first, then
the TeensyROM went back to its menu, with nothing on the serial console. Seen on C64 BASIC and in a program under the TDrive KERNAL
handlers, and in C128 BASIC (128 mode, the agent). The disk switch itself is not involved: the crash comes from the flash's DMA holds
(sections 57-58), one `HoldC64()` per flash step while the program runs.

**One cause, under the KERNAL handlers (Kernal Replace in general).** `HoldC64()` sets `DMA_S_StartAsynch`, and `isrPHI2` (ISRs.c)
picks the moment to assert `/DMA` by Gideon Zweijtzer's safe-freeze rule: watch R/W cycle by cycle and assert on the first read that
directly follows a write (after a write, the next read is an opcode or vector fetch, and the cycle after that is always a read again,
so the 6510, which only halts on reads, cannot be in the middle of a write sequence). But that state machine sits at the end of the
ISR, after

    if (fBusSnoop != NULL) if (fBusSnoop(Address, R_Wn)) return;

and `KernalCheck` returns true for every CPU read of `$E000-$FFFF` (BA high): the ISR leaves before the state machine sees the cycle.
In KERNAL code most cycles are such reads. So the machine can see a write (a zero-page store), miss the KERNAL fetches after it, and
take a later read for "the read after the write". Example: a `JSR` in the KERNAL. Opcode and low byte are KERNAL reads (skipped),
the third cycle is a dummy read of the stack page (seen: assert), and the next two cycles are the pushes of the return address. The
6510 does not halt on writes; with `/DMA` low its bus is cut off (AEC), so both pushes are lost and the `RTS` later returns to whatever
the stack held. The KERNAL's IRQ routine and the editor loop run all the time, so nearly every hold can hit this.
DMA LOAD / SAVE / VERIFY (sections 49, 51) are not exposed: the CPU waits in the mailbox loop, which does not write, so their holds
start on a badline read or after the read-loop time-out, both safe. The same flaw plausibly explains the remote DMA reads (`trmon`)
that crashed programs under Kernal Replace (CLAUDE.md, remote commands).

**Not explained: the agent (C128 128 mode).** The agent hooks no bus snoop, so the above does not apply, and its crash is still open.
Candidates: the IO handlers still run on the cycles while the CPU is held and nobody drives the address bus (`DMA_S_TransferReady` /
`TransferComplete`: the ISR decodes whatever the floating bus reads as, and a decoded IO2 write would land in the mailbox), or the
safe-freeze rule itself on a C128 (badline starts, the 2 MHz / MMU hand-off).

**0.9.0.66.** Back to 0.9.0.63's arrangement for the KERNAL handlers: `irq_border` in the KERNAL IRQ routine (`P_EA32`), the BORDER
register `$DE18` (offset 8 again; ID0/ID1 stay at `$DE19/$DE1A`), the `tdBorderOut` hook (NULL: the IRQ routine reads the register).
That path is the hardware-verified one (0.9.0.17). The agent keeps disk switching but has no flash: its DMA writer is removed.
`kernal-tr.bin` is byte-identical to 0.9.0.63's again (SHA-256 `ea5518f3...`). Tests: `make test-border` (py65) is back, `tests/fw_host`
checks the KERNAL handler's register sequence and that the agent never holds the C64.
**0.9.0.67 and 0.9.0.69 (experimental branch `dma-border-isr`, before the rename).** 0.9.0.67: the DMA flash again (0.9.0.65's code)
plus an `ISRs.c` edit, `TD_DmaSnoopedCycle`, that stepped the safe-freeze state machine for cycles the snoop takes. On hardware (owner,
2026-11-13) it still crashed at once in C64 BASIC and the TR rebooted before anything could be read. 0.9.0.69 added a trace of every
step (below). With it the Alt button worked in C64 BASIC and a program, under the VDrive KERNAL and the agent, but **Exit to C128
BASIC** filled the screen with garbage before the C128's colours appeared, the TR still running. The only change since 0.9.0.65 on
every bus cycle was the `ISRs.c` edit (idle without a pending DMA start, but it moved code inside `isrPHI2`: a removed alignment `nop`,
two branches shortened). An A/B build without it (`TD_ISR_FIX=0`) **worked everywhere on hardware** (owner, 2026-11-13): Exit to C128
BASIC, and the DMA flash in C64 BASIC and a program under the KERNAL handler and the agent. So the ISR edit is dropped: the snoop gap
described above is real in upstream's safe-freeze start, but the flash does not need the edit, and the edit broke the C128's boot (why
is not known). What crashed 0.9.0.64-0.9.0.67 is not known either: 0.9.0.69 changed nothing in the hold itself. One explanation that
fits: an Alt setting other than "None", which runs upstream's action instead (Reboot TR reboots the TR; the TR+'s EEPROM default is
AutoLaunch); not confirmed.

**0.9.0.70 (on `main` after the rename; the branch's code without the ISR edit).** The border flash is the DMA one again under every
handler (`TD_BorderDMA()`; `irq_border`, `P_EA32` and the `BORDER` register removed again, `$DE18` a gap that reads 0), so the agent
(C128 mode included) flashes too. Kept from the branch:
- Counters (`tdBorderDbg`): requests, `HoldC64` failed, a transfer timed out, not the VIC, `$D020` writes, `CloseDMA` failed, the longest
  request in µs; in the remote get's JSON as `"dbg":{"brd":[...]}` (`trlib`'s `vdrive_get()` returns it; `trvdrive` prints only the
  usual fields).
- **The Alt-button trace.** The path: Teensy.ino's loop sees the button change (`SpecialBtnBounce`) and calls `fSpecialBtnChange`,
  which is `SpecialBtn_TDrive` only when the Alt setting is "None" (`TD_AltButtonInit`; otherwise upstream's AutoLaunch, Pause, TR menu
  or Reboot TR runs); `SpecialBtn_TDrive` counts taps; `TD_AltPoll` waits out the tap window and calls `TD_SwitchNext` (quiet wait,
  config file, `TDrive_RemoteSet`), which starts `TD_Flash`; each phase calls `TD_BorderDMA` (`HoldC64`, 32-byte read, VIC check,
  1-byte write, `CloseDMA`), retried from `TD_AltPoll` while I/O is banked out. Each step is printed on the serial console as it
  happens (`TDrive trace <ms>: <step> <detail>`, flushed; never while the C64 is held; a retried request only on its 1st and every
  1000th try) and kept in the Teensy core's six CrashReport breadcrumbs (`0x2027FFC0`, not cleared by a reboot): last step and detail,
  its `millis()`, the last four steps, Alt setting / who owns the button / `DMA_State`, border requests and `$D020` writes, failed holds
  and not-the-VIC reads. `TD_TraceBoot()` (a `make_tr_patch.sh` edit ahead of upstream's `if (CrashReport) Serial.print(CrashReport)`
  in `setup()`, which clears the record and prints before a serial monitor reconnects) copies them and the core's fault record
  (CRC-checked as the core does) and clears the crumbs; the next `TDrive_PreStart` prints them with `SRC_SRSR`. `TD_TraceButton()`
  (a `loop()` edit) runs for every press, whatever the setting.
- **`!nodma`** alone on a line of `/tdrive-config.txt` makes `TD_BorderDMA` return at once: the disk switches without any hold.
Risk: the crumbs share RAM2's top 128 bytes with the core's fault record, inside the malloc heap's range (`_heap_end` is the top of
RAM2), as the core's own breadcrumbs do; a heap that reaches the top (a full REU) could be overwritten by them.
`kernal-tr.bin` changes again (new SHA-256 in the README). Tests: `tests/fw_host` (both handler kinds' flash, the trace, `!nodma`);
`make test-border` and `tests/test_irq_border.py` removed again.

## 61. Rebased on upstream `7b8ef116`; `kernalreplace-fixes.patch` dropped (0.9.0.72; host tests and the TR+ firmware build; not on hardware)

Upstream TeensyROM merged [PR 101](https://github.com/SensoriumEmbedded/TeensyROM/pull/101) (`64fe5cd8`): Kernal Replace serves its
image from a static DTCM array, `uint8_t KernalBin[8192]`, and a `bool KernalLoaded` (cleared at the start of
`InitHndlr_KERNALReplace_PreStart()`, set once the file is read) replaces the `KernalBin != NULL` test in `InitHndlr_KernalReplace()`.
That is what `kernalreplace-fixes.patch` did with its second array `KernalFast`, and what 0.9.0.54-0.9.0.56 worked around for the REU
(section 50): there is no heap buffer to free any more, so nothing costs the REU a bank. The patch file is gone and `make_tr_patch.sh`
no longer applies it; its other part, the `LATE_ISR_TRACE` debug counters (`ISRs.c`, `Teensy.ino`), went with it (not in upstream;
teensyrom-snoop's late-interrupt counter measures the same thing).

The base is now the fork's branch `tdrive-base` (`firmware/UPSTREAM`): upstream `7b8ef116` plus the six `shared-disk-*` commits
(the engine, block device, GEOS, menu loader and listing, write-back), rebased from `bc9a454b` (on `a2a2a80a`) with one conflict in
`docs/TR_Block_Device.md` (both sides' lines kept). `Source/Teensy/DiskImage` is unchanged, so `d64/` still matches it byte for byte.
There is no Kernal Replace commit in the base any more.

`make_tr_patch.sh` edits, against the new tree:
- `IOH_KernalReplace.c`: only `KernalImageSource` and the braced file branch remain. A failed `TD_KernalImage` returns with `KernalLoaded`
  still false, so nothing is hooked (before: `FreeKernalBin()`). `KernalFastOnly`, the free after the copy and the edited re-hook test
  are gone: upstream's `KernalLoaded` covers both.
- `IOH_TDrive.c` writes the banner's unit bytes into `KernalBin` (was `KernalFast`); `tests/fw_host` defines `KernalBin[8192]`.
- The Special IO anchors: upstream added `IOH_USBMouse` after `IOH_GeoRAM` (`239cb5f0`, the USB Mouse Special IO for Minesweeper) and made it
  `LastSelectableIOH`, so the TDrive entries now follow it. Upstream's indices are unchanged; ours move up by one (TDrive is 11 where it was 10, etc.),
  so a stored default that was a TDrive entry selects the entry before it after flashing (a stored TDrive: USB Mouse).

Inherited from upstream with the rebase (not TDrive changes, none run with TDrive on hardware): #98 (a C128-mode launch drops Kernal
Replace; `TDrive_C128Launch()` already ran after it, section 56), #92 / #100 (host DMA writes beside REU emulation, host REU writes), #93
(`DbgSnoopTap`), #99 (DMA write timing), #102, #103 (the build masks only priority 32 and lower in the core's USB `schedule_transfer()`,
so `isrPHI2` keeps running: cause (1) of the remote-command crashes in CLAUDE.md, and the reason the KERNAL's double reads were kept),
#104 / `239cb5f0` (Minesweeper, USB Mouse Special IO), #105.

`KernalCheck` disassembly checked (no push before the non-KERNAL returns); `KernalBin` is at `0x20014600` (DTCM). Fit (TR+ main image):
RAM1 free for locals 54812, padding 24744; RAM2 free for malloc 506688.

Tested: `tests/fw_host`, `make test`, the patch generated from and applied to a `git archive` of `tdrive-base`, the TR+ build from it
(`TeensyROM+_0.9.0.72_full.hex`) and upstream's `npm test` on the patched tree (473 pass). Not on hardware.

## 62. A blank screen held the DMA line: DEVICE NOT PRESENT after a DMA LOAD part (0.9.0.73; host test; works on hardware)

**Symptom** (owner, 2026-11-16, C128 in C64 mode, the `-DMA` build): *Quest for the King*'s engine loads `ow-cpu.hi` right after
`OW-CPU`, and an overlay right after that; both failed with DEVICE NOT PRESENT on all three of `load3()`'s tries, and worked after the
error screen's key wait. The window build was fine.

**Found with counters** added for it (kept, below): `ld` showed all eight opens answered normally and three `FLOAD_DMA` parts answered
not mine; `dma` showed three failed `CloseDMA` calls, none failed at the start, the last on the 2 KB write at `$52C0` (`ow-cpu.hi`), and
a longest DMA of 100994 µs: `CloseDMA`'s 50 ms ceiling plus `AbortDMAUnless`'s 50 ms, after which `/DMA` is dropped unsynchronised and
the call fails. The log's HIRAM byte was ROM throughout, so the KERNAL was served (the C128 HIRAM sense was not involved).

**Cause.** `isrPHI2` runs `fBusSnoop` before its DMA state machine and returns when the snoop claims the cycle, so
`DMA_S_StartDisable` is only acted on in a cycle the snoop declines. While `/DMA` holds the CPU nobody drives the address bus, and (inferred from the
counters, not measured) it reads as a CPU read of `$E000-$FFFF`, which `KernalCheck` claims every time. Only a cycle with BA low got through
(`KernalCheck` returns false then): a badline or a sprite fetch. q4k blanks the screen and turns the sprites off before disk work
(`disk_on()`), so no cycle got through; with the display on every LOAD had worked (the next badline came within a line). Every DMA
build since 0.9.0.52 had it; the border flash's `CloseDMA` too (possibly a part of section 60's crashes: an unsynchronised release).
Same family as the start-side note in section 60: the safe-freeze states are also only seen on cycles the snoop declines.

**Fix, in the glue (upstream's ISR untouched):** `TD_CloseDMA()` (`IOH_TDrive.c`) swaps `fBusSnoop` for `tdCloseSnoop` (`FASTRUN`)
around `CloseDMA()`: it returns false while `DMA_State == DMA_S_StartDisable` and otherwise calls the saved check, so the release
comes on the next cycle and the CPU's first cycle after it is served as before; the pointer goes back when `CloseDMA()` returns (the
wrapper costs one test on the few cycles in between). Since 0.9.0.76 a compiler barrier sits between the store to `tdSnoopHeld` and
the one to `fBusSnoop`: both are plain globals and GCC stored `fBusSnoop` first, so a cycle in between ran `tdCloseSnoop` through a
`tdSnoopHeld` still NULL (the first close after boot: a hard fault) or left from the previous close. The core sees its own stores in
program order, so the ISR needs neither a `DMB` nor an interrupt mask (the TeensyROM maintainer's review of the same wrapper, PR #106).
Used by the DMA LOAD/SAVE/VERIFY transfers (`TD_DmaDo`) and the border flash;
not the PreStart KERNAL read (no snoop hooked then) or the agent (none hooked). Changing the ISR's order would fix it for every DMA
user (upstream's remote DMA under Kernal Replace with a blank screen is exposed too), but the 0.9.0.67 ISR edit broke Exit to C128
BASIC; a candidate for an upstream issue.

**Since 0.9.0.77 upstream does it (TeensyROM PR #106, merged 2026-11-25).** `CloseDMA()` itself puts `CloseDMASnoop` in front of
`fBusSnoop` until the release, with the same barrier, but only when `/DMA` is known to be held (`DMA_State` is `TransferComplete`,
`TransferReady` or `ActiveReady`), so a close after a start that never asserted leaves a running CPU's snoop alone. `TD_CloseDMA()`,
`tdCloseSnoop` and `tdSnoopHeld` are gone and `TD_DmaDo` and the border flash call `CloseDMA()`. Every success path reaches the
close in one of those states (`FinishDMA` ends in `TransferComplete`, `HoldC64` in `TransferReady`); a border flash whose transfer
timed out (still `TransferExecuting`) now closes without the stand-in, as upstream's own callers do.

**Counters kept** (main loop only), in the remote get's `"dbg"` beside `brd`:
- `dma`: DMAs, `PerformDMA` failed, `CloseDMA` failed, longest µs, ms of the last failure (since the handler started), its C64 address.
- `ld`: `FLOAD_OPEN`s, answered not mine, answered 5 (no device), `FLOAD_DMA`/`FLOAD_BLK` answered not mine.
- `now` (ms) and `log`: the last 16 mailbox commands as `ms:cmd,arg,len>stat,data,st,hiram`, `hiram` = `HIRAM_State | KDS_Guess << 2 |
  KDS_State << 4`. The log is cut to what fits the 876-byte reply.

Tested: `tests/fw_host` (its `CloseDMA` stub now releases only on a cycle `fBusSnoop` declines; a blank-bus DMA LOAD passes with the
fix and a plain `CloseDMA` fails there). **On hardware (owner, 2026-11-16, C128 in C64 mode):** q4k's loads work, the longest DMA is
2319 µs, the Alt-button flash works.

## 63. Aliases in the Alt-button list and TDrive Config's `*` (0.9.0.74; host tests; not on hardware)

Reported by the owner: an image picked in TDrive Config whose host name has an alias (section 44, `THE-PU^SIDE1.D64`) never got its `*` (mounted)
in the list, and the Alt button skipped it. TDrive Config's browser lists folders with `$/path/`, so it sees, and writes into `/tdrive-config.txt`,
the C64 spelling: `/long folder^name/the-pu^side1.d64`. Two places took that line as a host path:

- **The Alt button** (`TD_SwitchNext`) checked each entry with `TD_CheckImage`, a plain `open()` on the card: no such file, so the entry was skipped as gone;
  and it found the current image in the list by comparing its host path with the entries, which never matched an alias.
- **`!STATE`**'s first line, which TDrive Config compares byte for byte with its entries to draw the `*`, gave the host path (`/LONG FOLDER WITH A LONG NAME/THE-PUMPKINS-...`).

Fixes, all in the glue (`firmware/IOH_TDrive.c`):

- `TD_ResolvePath(fs, path)` turns a whole host path whose components may be aliases into the host path, component by component (folders too): a component
  that does not exist as written and holds a `^` is looked up with `TD_CountShownIn` (the folder scan of `TD_CountShown`, now for any folder of any file system),
  and replaced by the one entry it is the alias of. The same rules as `TD_Resolve`: the real name wins, a dropped (colliding) alias stays unresolved. Paths without
  a `^` cost nothing. Used by the Alt button (the check, the mount and, for entries with a `^`, the search for the current image), by `TDrive_RemoteSet`
  (so `trvdrive` set takes alias paths as well) and by `TDrive_RemoteIdleSet` (the sidecar is written with the host path).
- `!STATE` gives the mounted image's path in the C64 spelling (`TD_C64Path`: each component through `TD_Shown`, the listing's own rule), so it equals what
  TDrive Config's browser wrote. The second line (the folder) stays the host path; TDrive Config does not read it. The sidecar, remote get and the trace keep host paths.

Not covered: a list written by hand with the long host names shows them, and they mount (no `^`, plain paths), but TDrive Config draws no `*` for them,
since `!STATE` now gives the alias. `tests/fw_host`: an Alt-button list in aliases (mount, the next entry from the mounted one, wrap), a colliding alias not mounted,
a remote set by an alias path, `!STATE` in aliases.

## 64. TDrive Config under the agent (0.9.0.74; py65; not on hardware)

**Report** (beta tester comicbookman, the first plain-TR user): TDrive Config from the TR menu said "TDrive is not active. Start this
program from the TeensyROM menu with the TDrive KERNAL."

**Cause.** The menu side was right: the plain TR pairs the entry with the agent (`IOH_TDriveMenu`), the PRG loader installs it, and the
engine hands every mailbox command that is not its own to `vio_poll()`, so `!CONFIG`/`!STATE`, `FLOAD_OPEN`/`FLOAD_BLK` and `VIO_MENU`
are all answered. But `util/tdconfig.s` had the KERNAL build's register addresses built in (`$DE10-$DE17`). Under the agent the
registers are at IO2 `$DF00` (53) and IO1 `$DE08-$DEFF` is the agent's code: `$DE16/$DE17` read `$DE $20`, not a device number, so it
stopped. Had they read 8-30 it would have written its commands into the agent (the handler keeps IO1 writes: the agent patches its own
operands).

**Fix** (program only, no firmware logic):
- `findmb` reads the ID bytes, `$D6 $64` at `$DE19/$DE1A` (KERNAL build) or `$DF09/$DF0A` (agent), four tries as the KERNAL's `td_here`.
  Reads only until then: under the TR menu's own handler `$DE11`/`$DE15` are EEPROM-backed settings (45). Neither: "not active", with
  "a TDrive Special IO" in the message.
- Every register access is written `MREG op, reg` (assembled for `$DE10`); the macro puts the operand's address and the register's
  offset into segment `MRT` (`MRTAB`), and `findmb` writes base + offset into each operand (idempotent: a second `RUN` gives the same
  bytes). An unnamed label in the macro, not a named one: a global symbol would end the `@` scopes of the code around it.
  `tools/build_agent.py` asserts that the agent's bytes at `$DE19/$DE1A` can never read as the KERNAL build's IDs.
- Under the agent the device numbers are provisional until a bus scan, which the engine runs at the first OPEN with a name (53), after
  the program would have read them; with a real drive at 8 the SD unit's provisional 8 would then have sent `OPEN 15,8,15` to the
  1541. `agscan` runs the KERNAL's scan instead (`VIO_SCAN`, then `LISTEN` + `SECOND $6F` through the stock routines, which the agent
  does not hook, and `VIO_FREE` for each number nobody answers at), which leaves `scan_state` 3 so the engine does not scan again.
  On the TR+ the menu's probe (37) has settled the numbers: no scan there.
- The PRG grew past `$2000`; the BSS moved to `$2200-$51FF` (all buffer references are by label). The PRG ends at `$2089`.

Tested: `tests/c64_sim.py` models both layouts (`layout="kernal"`/`"agent"`/`None`), fails any IO write that is not a register of the
handler, and models the agent's provisional numbers, `VIO_SCAN`/`VIO_FREE` and the engine's own scan at the first OPEN (`real`: the
numbers a real drive answers at; an OPEN that reaches one fails). New cases: the agent on an empty bus (scan, mount, browser blocks,
`Q` at `$DF00`), a real drive at 8 (units 9 and 10), no USB with drives at 8 and 9, and no handler (no IO write at all). The 0.9.0.73
PRG fails all four, and the fix without `agscan` the three agent ones. **Not on hardware.** TDCOPY reads `$DE16/$DE17` the same way
(only for its labels and defaults; it is on the test disk, not in the TR menu): not changed here (section 65).

## 65. TDCOPY under the agent (0.9.0.74; py65; not on hardware)

`util/tdcopy.s` had the same fault as TDrive Config (64): it took the SD/USB numbers from `$DE16/$DE17`, which under the agent read `$DE $20`
(the agent's code), out of range, so it saw no TDrive unit: no `TDRIVE:` line, the wrong default destination, and `isvd` false for the
SD/USB units, so a whole-disk copy treated them as real drives (no `CD:`, no `N:`). Under the agent the numbers it would read are
also provisional (53): the engine scans at the first OPEN with a name, and TDCOPY's own `probe` (`LISTEN` + `SECOND` through the stock
routines, which the agent does not hook) does not start it, so with a real drive at 8 the SD unit would still read 8.

TDCOPY only reads the device registers, so the fix is smaller than TDrive Config's (no `MREG` table):
- `findmb` reads the ID bytes, `$D6 $64` at `MBXK+9/+10` (`DEV0REG-6`: `$DE19/$DE1A`, the VICE mock's `$C809/$C80A` with `-D DEV0REG=$C806`)
  or at `$DF09/$DF0A`, four tries, reads only, and leaves the base in `P1` (`$FB`, free until the copy code uses it as `PTR`). Neither:
  no TDrive unit, whatever `$DE16` reads.
- Under the agent `agscan` runs the scan as TDrive Config does (`VIO_SCAN`, `LISTEN` + `SECOND $6F` on 8-30, `VIO_FREE` for each number
  nobody answers at, until DATA is 0) through `mcall`, which writes CMD/ARG and reads STAT/DATA by `(P1),y`. The engine's `scan_state`
  is then 3: it does not scan again at the first OPEN. Under the KERNAL build the first `probe` still starts the KERNAL's own scan
  (its `LISTEN` is hooked) and the TR menu's probe (37) has run anyway.
- DEV0/DEV1 are read at base + 6/7 by `(P1),y`.

Tested: `tests/test_tdcopy.py` with `c64_sim`'s `layout="agent"` (a new `real_open` lets an OPEN on a real number reach the test's drive,
which plays the real 1541 there): a real drive at 8 (the SD unit becomes 9, `TDRIVE: SD UNIT 9`, then a whole-disk copy of an SD image onto
the drive at 8), an empty bus (SD stays 8), and no handler (`layout=None`: no unit shown, no IO write). The 0.9.0.73 PRG fails all three.
**Not on hardware**, and not in VICE under the agent (`make test-agent` does not run TDCOPY).

## 66. Review fixes from the TeensyROM tree; TDrive Config's source moves to ACME (0.9.0.78; host tests; not on hardware)

A code review of the patched tree (the fork's `tdrive` branch, 0.9.0.73) on the fork's `tdrive-panel` branch found four firmware
bugs, added host tests that run in the tree's `npm test` and documented the remote commands. All of it is carried by the patch now.

- **Only image files mount** (`TD_MountHost`, `TD_CheckImage` in `firmware/IOH_TDrive.c`). The engine takes the format from the size
  alone, so a remote set, an Alt-button list entry or a remembered `/.tdrive` naming any file of 174848 bytes or more mounted it:
  a 1 MB `.crt` became a writable D81 and a `SAVE` or `N:` wrote into it. The C64-side paths already wanted an image name; the mount
  itself and the remote check now apply the same `image_kind` test, before the current disk is unmounted (74 / "not a disk image").
- **A fast LOAD or SAVE stays on its unit** (`tdrive_select` in `d64/tdrive.c`; `fl_unit` / `fs_unit` in `tdrive_io.c`). The open
  transfer addressed the unit by the device number it was opened with; a `U0>` or a bus scan meanwhile moved that number. The save's
  close then looked the unit up as -1 (reading before the unit table), left channel 1 open and the file unfinished; the load's blocks
  reached nobody and came back empty without an end. `tdrive_select` is the LISTEN/TALK half of `tdrive_mailbox` by unit index.
- **Fast VERIFY stops measuring once a file cannot fit** (`fverify_open`). It read a whole file to learn its length before comparing
  it with what a DMA read reaches; with nothing mounted a card file has any size, and the read ran inside one mailbox command (a 4 MB
  file: 4 MB with the main loop waiting). The count stops past `$D000 - start`, and the start is checked first.
- **An immediate REU command disarms the `$FF00` trigger under TDrive+REU and TDrive+Swift+REU** (`IO2Hndlr_TDriveREU`). The plain
  REU drops an armed trigger on an immediate command only when it finds its own hook in `fBusSnoop`; under the TDrive handlers the
  armed hook is `TDREU_Snoop` (32, 34), so the trigger survived and the next store to `$FF00` ran a second, unrequested transfer.
  While armed, `IO2Hndlr_REU` is now shown its own hook, so its own logic decides, and register reads go straight through.

The tests: `firmware/tr-tests/` (copied into the tree's `Source/Teensy/tests/`: `tdrive.test.js` for the open-spec parsing, LOAD,
scratch and aliases, `tdrive-io.test.js` for the fast paths, `tdrive-mount.test.js`, `tdrive-reu.test.js`, each with its harness over
the tree's own sources). Here, `tests/test_vio.py` also moves the number under an open fast LOAD and SAVE. The tree's docs get the
remote get / set commands (`docs/ControlComms.md`, from `firmware/tr-docs/ControlComms-tdrive.md`, and two paragraphs in
`tools/tr_docs.py`), and `Disk-Images.md` says TDrive already uses the shared write-back policy (55).

**TDrive Config in ACME.** The review ported `util/vdconfig.s` (ca65, as of 0.9.0.73; `util/tdconfig.s` after the 0.9.0.75 rename) to ACME, the assembler of every other menu
program, as `Source/C64/TDriveConfig/tdconfig.asm`, a project in the tree's `tools/c64-projects.json`, so the tree's own tests check
`tdconfig.prg.h` against a source (before, the header was a binary made here). It also renamed the program's files and array to
`tdconfig` and the prompt to "Color 0-15:". 0.9.0.74 (64) had changed the ca65 source after the port, so the two were reconciled by
making the ACME file the only source: `util/tdconfig.asm`, assembled by `tools/make_util.py` for the tests and the test disk and
copied unchanged by `make_tr_patch.sh`, whose `build-c64.mjs` run now also builds `TDriveConfig`. 0.9.0.74's changes were carried into
it; ca65's `MREG` macro, which collected the operand table in a segment of its own, becomes `+mr ~name` in front of each instruction
(ACME has no segments: the macro defines `name` as the operand's address and counts the uses) and an `MRTAB` written out in source
order at the end, which an `!if` checks against the count. The result assembles to the same 6281 bytes as ca65 from 0.9.0.74's
source with the one prompt changed. `make util`, `make test-tdconfig` and `make testdisk` now need ACME 0.97.

Verified: the patch applied to a pristine `tdrive-base` tree differs from `tdrive-panel` only by 0.9.0.74, the repository name in
comments, the version and the source location named in the manifest and the C64 docs; the tree's `npm test` (500) passes on it, the
new TDrive tests included; the header in the tree holds the PRG this repository builds. **Not on hardware.**

The work was written on top of 0.9.0.74 and numbered 0.9.0.75; `main` meanwhile used 0.9.0.75 for the vd -> td rename, so it was
carried over onto that rename (every `vd`/`VD` name in it to `td`/`TD`, `VD_COLD` kept; the ca65 file it replaces is `util/tdconfig.s`)
as 0.9.0.76, then renumbered 0.9.0.77 when `main` used 0.9.0.76 for the DMA store-order fix (62), and 0.9.0.78 when `main`
used 0.9.0.77 for the move to upstream's `CloseDMA()` (62). Checked again after the 0.9.0.77 renumbering: the patch from a pristine `tdrive-base` tree applies, the tree's `npm test` passes (500, the 27
TDrive tests included), `tdconfig.prg.h` holds the 6281-byte PRG built here, the TR+ firmware builds (`TeensyROM+_0.9.0.1.77_full.hex`),
and `make test` passes.

## 67. Rebase on TeensyROM Beta 0.9.0.2 (0.9.0.79; host tests; not on hardware)

Upstream tagged `Beta_v0.9.0.2` (`28f5b687`); its main is one docs commit later (`3929f2dd`). The fork's `main` was fast-forwarded to
it (it was at `eed8bcec`, an ancestor), and the seven-commit chain on top of it rebuilt: `shared-disk-engine`, `-blockdev`, `-geos`,
`-menu` (two commits), `-image` and `tdrive-base` (the `.dnp` reading) are the same commits rebased, with no conflict (`git range-diff`
shows every commit unchanged), and each `shared-disk-*` branch points at its commit inside the new `tdrive-base` (`0056cc68`).
`Source/Teensy/DiskImage` still matches `d64/` byte for byte.

The regenerated patch differs from 0.9.0.78's only in hunk offsets, the `TRVersion` line (`0.9.0.2.79`) and the rebuilt
`TeensyROMC64.h`; none of `make_tr_patch.sh`'s anchors moved. Inherited, not TDrive changes: #125 (each bus wait converts its
nanoseconds to cycles once before it spins; `nS_RWnReady` 135, `nS_VICStart` and the derived-signal read retuned per machine), #123
(Shift+S hands a `.sid` to the SIDHost extension), the RTC battery line in the build info, and debug-build bus counters. The timing
changes are on the path of the drive's IO1/IO2 answers (bus timing margin, `CLAUDE.md`): `BUSTEST` (TDSUITE `11`) is the first
hardware check for this build.

`KernalCheck` disassembly checked (the only `push` follows the `$E000` and HIRAM tests). Fit (TR+ main image, the tree's own build with
the patch, DMA LOAD on): RAM1 free for locals 54556, padding 23896; RAM2 free for malloc 506688. Tested: the patch from and onto a
pristine `tdrive-base`, the tree's `npm test` (515 pass), `tests/fw_host` (as a non-root user), and `tools/build_firmware.sh` for `tr`,
`tr-plus` and `tr-plus-dma` (`TeensyROM_0.9.0.2.79_full.hex`, `TeensyROM+_0.9.0.2.79_full.hex`, `TeensyROM+_0.9.0.2.79-DMA_full.hex`).
Not on hardware.

## 68. DMA on a C64: the KERNAL check kept off every held cycle (0.9.0.80; host tests; works on a C64)

**Symptom** (owner, 2026-12-09, a real C64, 0.9.0.79-DMA and the release 0.9.0.73-DMA alike): TDSUITE's `LOADTEST` (`12`) fails its first
load every run with `BFF0-BFFF GUARD 1 BAD AT $BFFF`, `GOT $D5 WANT $55`: one byte past `LDA000` (`$A000-$BFEF`), in the RAM under BASIC,
changed although no DMA part reaches it (the parts end at `$A7FF`, `$AFFF`, `$B7FF`, `$BFEF`). *Quest for the King*, which loads under the
ROMs, failed at random. Every earlier DMA run on hardware (LOADTEST, q4k, DMATEST; sections 49, 62) was on a C128 in C64 mode, so the bug
was in every DMA build (0.9.0.52 on) and only showed once a C64 ran one.

**Cause** (from the code; the address fits, the bus state is not measured). While /DMA holds the CPU nobody drives the address bus or R/W,
and the lines float up: `isrPHI2` sees a CPU read of `$FFFF` (section 62) and hands it to `fBusSnoop` first. Upstream's `CloseDMA()` (#106)
holds the check off only for the release cycle. In the other held cycles (`DMA_S_TransferReady` before the transfer, `TransferComplete`
after it) `KernalCheck` still runs, and on a C64 it senses HIRAM the Skoe way: it drives the address with A14 low (`$FFFF` -> `$BFFF`) and
asserts /EXROM and /GAME, with R/W and the data bus owned by nobody and R/W just let go by the DMA write. `$BFFF` is exactly that address.
A C128 senses by DMA (section 40's note on PR 78) and never drives A14, which is why the C128 runs were clean.

**Fix** (glue only). `TD_DmaDo` (DMA LOAD, SAVE, VERIFY and the pointer writes) and `TD_BorderDMA` (the Alt-button flash) put
`tdDmaSnoop` in front of the hooked check for the whole DMA (`TD_DmaSnoopOn` before `PerformDMA`/`HoldC64`, `TD_DmaSnoopOff` after
`CloseDMA`, both `MASKEDRUN`: they mask interrupts for the swap, and the tree's build refuses a mask in flash code). It declines every cycle while /DMA is held (`DMA_S_ActiveReady` ..
`DMA_S_TransferComplete`, and `DMA_S_StartDisable`) and hands the rest to the check: the start handshake's cycles, in which the CPU
still runs KERNAL code, and the first fetch after the release are served as before. Upstream's `CloseDMA` then wraps ours for the release,
which changes nothing. Cost: one state load and compare ahead of the check while a drive DMA is pending, when the CPU only polls the mailbox.
A snoop that changes `fBusSnoop` meanwhile (the REU's `$FF00` wait) keeps its change, as with `CloseDMA`. Other DMA users (remote
`trmon` reads, the REU) still run with the check on held cycles: the same exposure on a C64, upstream's to fix (suggested there).

**Tests.** `tests/fw_host`: the stub's DMAs offer held cycles (`$FFFF` reads in `TransferReady` and `TransferComplete`) to `fBusSnoop`,
and its `KernalCheck` counts any it sees: none during a DMA LOAD or the border flash, the check hooked again after, the guard byte left
alone; a bare `PerformDMA` with the check hooked shows the count rising (the test can see the bug). The tree builds (`tr-plus-dma`: `TeensyROM+_0.9.0.2.80-DMA_full.hex`).
**On hardware (owner, 2026-12-10, a real C64, the 0.9.0.2.80-DMA build):** tested successfully.

## 69. Built on the TeensyROM 0.9.1 tag; the version rides on upstream's build tag (0.9.0.81; host tests; not on hardware)

Upstream tagged `Release_v0.9.1` on `27c53ace` (2026-12-10); its main is one docs commit later. The owner asked for the tag itself,
not main. From `3929f2dd` (`Beta_v0.9.0.2` plus a docs commit, the 0.9.0.79 base) to the tag upstream changed docs, `tools/check-pins.mjs`
(it skips arduino-cli 1.6.0), `bin/TeensyROM/FW_Release_History.md` (new; the 0.9 hex files went) and `TRVersion` (`0.9.1`): nothing the
firmware runs. `tdrive-base` was rebased with `git rebase --onto 27c53ace 3929f2dd`: the seven commits are unchanged (`git range-diff`),
with no conflict, and the new `tdrive-base` is `e165089e`. Only `tdrive-base` moved. The fork's `main` and the `shared-disk-*` branches
are the heads of upstream PRs #88-#91 and stay where they are.

**Version.** Until 0.9.0.80 `make_tr_patch.sh` rewrote `TRVersion` to `<stock>.<REV>` (`0.9.0.2.80`), and `build_firmware.sh` added
`-DMA` to it for `tr-plus-dma`. Upstream's build has had a special-build tag since Beta 0.9.0.1 (`d2faddc`): `--tag <name>` defines
`TRVersionSuffix` as `"-<name>"`, so the banner reads `TeensyROM+ v<TRVersion>-<name>` and the hex is `TeensyROM+_<TRVersion>-<name>_full.hex`;
a tree with uncommitted changes adds `*` to the banner and `-dirty` to the name. Upstream's `Common_Defs.h` asks to leave `TRVersion` to
releases, since it also goes into the browser's User-Agent (`IOH_Swiftlink.c`). So the patch leaves `TRVersion` alone, and
`build_firmware.sh` runs `npm run build:tr|build:tr-plus -- --tag tdrive-<REV> --force` (`tdrive-<REV>-DMA` for `tr-plus-dma`, after
checking the patched `Common_Defs.h` still defines `Fab04_TDriveDMALoad`), then fails unless the hex name ends in `-<tag>_full.hex`, so
a `-dirty` build never ships. The patch no longer carries the REV: bumping REV alone leaves it unchanged. `TeensyROM+ v0.9.1-tdrive-81-DMA`
is 31 characters, within the 40-column banner that `tools/lib/build-tag.mjs` allows for. The release check in `artifacts.yml` strips
`TeensyROM+?_`, `_full.hex` and `-DMA` from the hex name, so a release's tag is now `v0.9.1-tdrive-81`. A local build of the tree without
`--tag` reads as stock 0.9.1.

The regenerated patch differs from 0.9.0.80's only in the dropped `TRVersion` hunk; no other hunk moved. Tested: the patch from and onto
a pristine `tdrive-base`, the tree's `npm test` (515 pass), `tests/fw_host` and the rest of `make test`, and `build_firmware.sh` for `tr`,
`tr-plus` and `tr-plus-dma` as far as the compile (`TeensyROM v0.9.1-tdrive-81`, `TeensyROM+ v0.9.1-tdrive-81`,
`TeensyROM+ v0.9.1-tdrive-81-DMA`, a clean tree), where the cloud session stops without the Teensy core. Not on hardware: the bus
timing is 0.9.0.79's, so `BUSTEST` (TDSUITE `11`) on a C128 in C64 mode is still the first hardware check.

## 70. Engine fixes from the upstream review of #88; built on TeensyROM main (0.9.0.82; host tests; not on hardware)

Upstream reviewed the shared engine (TeensyROM PR #88, `shared-disk-engine`) on 2026-12-15 against main `349f0e57` and asked for three
changes; the fork's `shared-disk-*` branches (#88-#91 and `shared-disk-image`) were rebased onto that main and carry them, and
`tdrive-base` is `shared-disk-image` plus the `.dnp` commit again. Upstream squash-merged #88 as `0fafe591` (the same tree as
`shared-disk-engine`'s `fffa7e43`), followed by `999389e5` (docs: contributors' commits carry no AI attribution), so the rest was moved
with `git rebase --onto upstream/main fffa7e43 --update-refs`, dropping the `Co-Authored-By`/`Claude-Session` trailers from the upstream-bound
commits on the way (`shared-disk-image` = `b5c8f78d`, `tdrive-base` = `34fb665f`).
`d64/d64.c` and `d64/d64.h` are copied back from it, byte for byte.

* **Scratch on a 40-track D64.** `free_chain()` stopped with `D64_E_IO` at the first block on tracks 36-40 (`free_sector()` refuses tracks
  past the BAM's 35) after freeing the blocks before it, and `d64_scratch_entry()` then left the directory entry: a listed file with
  blocks marked free. It now skips those blocks, as `vbam_use()` does for `V`; `d64_block_free()` still refuses them, matching
  `d64_block_alloc()`. TDrive never allocates there, so only a file written by another tool reaches it.
* **A dead write handle.** `abort_write()` (after a failed `d64_write()` or `d64_close_write()`) now sets `dir_t` to 0 (the directory
  is never on track 0), and both functions refuse such a handle with `D64_E_IO` without writing. Before, a close after a failed write
  re-created a plain save's entry over freed blocks, freed the chain a second time (cross-linking any file saved meanwhile into those
  blocks), or, for `@:` on a nearly full disk, scratched the original. `tdrive.c` already set the channel's mode to 0 before
  `chan_close()` after a write error (the `TD_CIOUT` case), so the drive's own SAVE never closed a dead handle; `concat_into()` closes
  only live handles.
* **`spt35()`** reads an explicit 41-entry `D64_FLASH` table. The review measured its range tests as a 40-byte DTCM table; in the tree's
  own TR+ build of `shared-disk-image` RAM1 is the same with and without the change (variables 223268), and flash grows by 36 bytes.

The tree's harness has a case for each (`scratch40`, `writefail new|replace|reuse`). Upstream main since the 0.9.1 tag (section 69)
adds port-test serial output (`StatusFunctions.c`, `SerUSBIO.ino`), debug-build timing commands and docs; `TRVersion` stays `0.9.1`.
The regenerated patch differs from 0.9.0.81's only in index lines and the hunk offsets in those two files.

Tested: the patch from and onto a pristine `tdrive-base`, the patched tree's `npm test` (519 pass), `make test` (`tests/fw_host` as a
non-root user; as root its read-only-image case fails, root being able to write the file), and the tree's own `build:tr` and
`build:tr-plus` with `--tag tdrive-82` (TR+ main image: RAM1 free for local variables 54556, padding 23768). Not on hardware.

## 71. The `tdrive` branch is the firmware's only copy (0.9.0.82; build and test layout only)

Until now this repository kept the firmware's sources (`d64/tdrive*`, `firmware/IOH_TDrive*.c`, `util/tdconfig.asm`, the menu's
probe, the remote dispatcher, the tree tests and doc text) and `tools/make_tr_patch.sh` turned them into `firmware/teensyrom-tdrive.patch`,
which `tools/build_firmware.sh` applied to `tdrive-base`. The patched tree was already pushed as the fork's `tdrive` branch, so every
change existed twice and had to be carried both ways. Now the `tdrive` branch of wesbiggs/TeensyROM is the source: the patch, its
generator and every copied file are gone, and `firmware/UPSTREAM` names the `tdrive` commit (and the repository) the tests and releases use.

* **The tests read the tree.** `make` resolves the tree as `TR` (a checkout, used as it stands) or, by default, fetches the
  `firmware/UPSTREAM` commit shallow into `build/teensyrom` (`tools/tr_tree.sh`; `build/tr.stamp` changes only when the tree's commit
  does, so nothing rebuilds needlessly). `libd64`, `devcfg`, `fw_host`, `variants_vice.py`, `menuprobe_vice.py` and TDrive Config's
  PRG (`tools/make_util.py`) take their sources from it (`tools/trtree.py` for the Python side).
* **What stays here** is what the firmware embeds as generated data and the tests: the KERNAL patches (`patches/`, ca65) and the agent
  (`vector/`), with their generators. `make tr-headers TR=<checkout>` writes `td_kpatch.h` and `td_agent.h` into the tree, to commit on
  the branch, and `make test-tr-headers` (part of `make test`) fails when the tree's copies differ from what this repository builds.
  `fw_host` no longer regenerates the headers, so its KERNAL comparison checks the committed table.
* **Releases** (`tools/build_firmware.sh`) fetch the commit and build it; `tr`/`tr-plus` still take out `Fab04_TDriveDMALoad` and
  rebuild `td_kpatch.h` with `TD_DMA_LOAD=0`, committed in the scratch tree so the tag does not read `-dirty`.

The branch commit that goes with this (`fff15d22`) changes only comments and docs that pointed at the patch; the firmware and the C64
headers are byte-identical to the 0.9.0.82 patch's, so REV stays 82. Tested: `make test` against the branch checkout and against the
fetched tree. Not on hardware (nothing that runs changed).
## 72. A stuck DATA line no longer holds up the bus probe (0.9.0.83; host tests; not on hardware)

**Seen on hardware** (owner, 2026-12-14, a real C64, nothing plugged into the serial port): every TDrive launch sat for minutes in the
TR menu's bus probe (section 37). `PRINT PEEK(56576) AND 192` gave 0. The C64 holds its own CLOCK line low while idle, so 128 is normal there,
and the 0 means the DATA input reads low with no device on the bus: a fault inside the machine (the 7406 that drives the port, or CIA 2's
PA7). The stock firmware never probes the bus, so it showed nothing wrong. An EEPROM mix-up was suspected first, since a Multi IO build had
just run: its migration rewrites the stored default Special IO (byte 6) to `IOH_MultiIO` = 14, which this build's list reads as
TDrive+Swift+REU. That changes the default handler, but nothing the probe reads: the probe's only stored values are the `U0>` pins
(EEPROM 4235-4236), and `tdrive_set_devices()` drops anything outside 8-30.

**Why the probe waited.** Every probe is `LISTEN n` + `SECOND $6F`. The stock LISTEN (`ISOUR`, `$ED40`) takes DATA low after ATN for "a
device is there", releases CLOCK and then waits for DATA to go high (the listener is ready) with no time-out (`$ED5A`). With DATA
held low by a fault, that wait lasts as long as the fault does. Between transactions (ATN up, nobody addressed) every device lets go
of DATA, so DATA low at that moment is a fault, not a drive.

**The check.** Before each LISTEN, all three probes let go of DATA themselves (the KERNAL leaves it released anyway) and read `$DD00` until two
reads agree, for up to about 1 s. The time is generous because a 1541 switched on together with the C64 can hold DATA through its own reset. DATA
up: the probe goes on as before (one read on a healthy bus). Still low: no LISTEN, and the number counts as free, as on an empty bus. So with
a stuck line the drives get 8 and 9 after about 2 s, with nothing probed.
* The TR menu's probe (`TDriveProbe` in the `tdrive` branch's `MainMenu.asm`, `TDriveDataUp`; 200 x 256 rounds of 19 cycles, coded on `$DD00` directly since
  the menu runs on whatever KERNAL the C64 has) offers such a number with `$40` added (`TD_ProbeStuck`, 72-94: no clash with 8-30 or the
  end marker `$FF`). `TDrive_ProbeStep()` (`IOH_TDrive.c`) strips it, and `TD_ProbeFinish()` says on the serial port that the DATA line is held low and
  that `U0>` pins the numbers.
* The KERNAL's scan on the first disk access (`bus_scan`, `patches/vcall.inc`) and the banner's probe (`patches/tdbanner.s`) share
  `data_up` in `patches/tdrive.s` (128 x 256 rounds of ~31 cycles through the stock `DATAHI` `$EE97` and `DEBPIA` `$EEA9`, byte-identical
  on all five whitelisted ROMs). The banner calls it through `chk_listen` (`iec_listen`, or ST `$80` through `UDST` `$FE1C`), which costs
  the banner area no bytes (it has two left). The tape space now holds 677 of 683 bytes (666 without the DMA requests).
* Not covered: the agent's scan (`tdrive/tdrive_vec.c` on the branch, plain TR and "TDrive Agent"), which drives LISTEN through mailbox round trips.
  A stuck line still holds it up.

Pinned numbers (`U0>`) were never affected: a unit with a fixed number is not probed, and the KERNAL sends its devices to the mailbox, not
the bus. Tests: `tests/test_bus_scan.py` (new: `bus_scan` in py65 with a mailbox model) and `tests/test_menuprobe.py` (new: the menu's
routine, taken from the tree's `MainMenu.asm` as `menuprobe_vice.py` takes it (now down to `TDriveDataUp`'s `rts`) and assembled with ACME, in py65 with a model of `$DD00`) cover an empty bus, real drives, a DATA line that comes up late and one
that never does (`make test-busscan`). `tests/test_banner.py` covers the same cases for the banner, and `tests/fw_host` the `$40` numbers.
The VICE runs (`make test-menuprobe`, `scan`, `variant`) check that nothing changes with true-drive 1541s on a healthy bus.

## 73. TeensyROM's Multi IO layout: the agent and the mailbox move, the ID bytes go (0.9.0.84)

TeensyROM's Multi IO runs several Special IO services at once, and gives each a fixed place in IO1 and IO2: SwiftLink's ACIA at
`$DE00-$DE07`, Passport MIDI at `$DE08-$DE09`, the REU's registers at `$DF00-$DF0A`, the USB mouse at `$DF30-$DF35`, Multi IO's
descriptor at `$DF38-$DF3D`, and TDrive's window at `$DF80`.

**The agent.** At `$DE08` it sat on Passport's registers, and its mailbox at `$DF00` on the REU's, so it moved: linked at `$DE0A` (its
246 bytes fill IO1 from there; the assert in `tdagent.s` is now 246) and its mailbox to IO2 `$DF40-$DF47`, unclaimed in the layout.
INSTALL is `$DE16` (`SYS 56854`). Its bytes are the same as before apart from the address.

**The descriptor.** Multi IO answers six bytes at `$DF38-$DF3D` whatever its set: `T` `R` ($54 $52), then the running set in the
layout of EEPROM 4241-4244 (Mask1, Mask2, Cfg1, Cfg2), with Mask1 $20 for either TDrive and Cfg1 $20 set when the agent runs, clear
when the KERNAL build does (`IOS_DescFill` in TeensyROM's `IOServices.h`). The standalone TDrive handlers answer it too, as that set.
Since it says that a TDrive handler answers, the mailbox's own ID bytes (`$D6 $64` at +9/+10, `VIO_ID0`/`VIO_ID1`) are gone, and the
mailbox is the eight registers CMD..DEV1 (`VIO_NREGS` 8).
* The KERNAL's gate (`td_here`) reads `T` at `MIO_ID` (`$DF38`; `-D MIO_ID` for the VICE mock, `$C838`) up to 4 times, the reset
  hook (`rst_hook`) `T` twice and `R`. Same bytes as before, only the operands change: the tape space and `P_F875` hold what they did.
  Under the TR menu's own handler (a launch reset) the menu answers only `$DF7F` in IO2, so `$DF38` floats; that is safer than the
  old `$DE19/$DE1A`, which there held a SID's init address.
* The menu's PRG loader and the C128 boot ROM call INSTALL when `TR`, Mask1 $20 and Cfg1 $20 read right; TDrive Config and TDCOPY
  (`findmb`) take the agent's registers when Cfg1 has $20, else the KERNAL build's.
* Not covered: a TDrive KERNAL in the machine itself (an EPROM, a MEGA65 core, docs/DESIGN.md 46) under Multi IO without TDrive in
  its set. The gate sees `TR` and sends the transaction to a mailbox nobody answers, so each serial call waits for vcall's ~1 s
  time-out (with the agent in the set it would write into the agent's page). Checking Mask1 $20 too would cost about 8 bytes, and
  the tape space has 6 left. With no Multi IO at all, or another Special IO, the gate still lets the real bus have every call.

**The KERNAL build's mailbox** moves to `$DE0A-$DE11`, the layout's spot. It stayed at `$DE10` while it had ID bytes, which at
`$DE0A` would have been `$DE13/$DE14`, the TR menu's power-up defaults during a launch reset. `DEV0`/`DEV1` are now `PEEK(56848)`,
`PEEK(56849)`. Host tests (py65: `test_reset_hook.py`, `test_vcall_gate.py`, `test_bus_scan.py`, `test_tdconfig.py`,
`test_dmatest.py`); the VICE runs and `c1541`-based tests were not run. Not on hardware yet.


## 74. The `tdrive` branch rebased on TeensyROM main (0.9.0.85; host tests and VICE; not on hardware)

0.9.0.84 and section 73 were the Multi IO layout on the `multiio-layout` branch (register addresses and the ID bytes change there); it was not
part of this version, which kept the mailbox at `$DE10` and the IDs at `$DE19/$DE1A`. Both lines meet in 0.9.0.86 (section 75).

`firmware/UPSTREAM` moves from `fff15d22` to `894f5cc6`, the head of the fork's `tdrive` branch. The branch was rebased, so the old
commit is no longer on it. It is upstream main at `abab70e6`, four engine commits, and the TDrive commits (82, docs, 83, a test stub):

* **EEPROM.** Upstream gave TDrive its own two bytes, `eepAdTDriveSD` (4245) and `eepAdTDriveUSB` (4246), in place of our `eepAdTDriveDevs`
  (4235-4236, now MPE.TRH's). Upstream's settings version is `0x6416` (was `0x6415`), so the first start resets all settings, the
  `U0>` pins and the default Special IO included. The Special IO list gained Swift-Turbo No Web and, in the USB keyboard build, USB Keyboard
  Out, so indices moved; the reset covers that.
* **Engine: writes that cannot lose files.** `d64_validate()` returns the error of an unreadable or marked-bad sector and leaves the BAM as
  it was; a full directory's new sector is written before it is linked; scratch deletes the entry before it frees the blocks.
* **Engine: 1581 partitions** (type 5, `CBM`) are runs of sectors, not chains. Validate keeps the run, scratch and `@:` free it, append and
  copy refuse one (`D64_E_TYPE`). Nothing looks inside one.
* **Engine: GEOS.** Validate keeps info blocks, VLIR records and files on the border sector.
* **Engine: `.dnp`** (a CMD native partition as a file) reads and writes, with sub-directories. `tdrive.c` is unchanged: `image_kind()`
  knows only `.D64`, `.D71` and `.D81`, so no `.dnp` mounts, and `CP`, `G-P`, `$=P` and the 1581 `/` command are still missing (section 36).
  The engine is described in the tree's `docs/Architecture/Disk-Images.md`.

Here only `tests/fw_host` changed (the EEPROM names in its stub). The KERNAL image is 0.9.0.83's.

Tested against the fetched `894f5cc6`: every target of `make test` (the py65 tests included), run as separate parallel jobs with the VICE runs on their own
monitor ports; the tree's `npm test` (692 pass); `tools/build_firmware.sh` for `tr`, `tr-plus` and `tr-plus-dma` (TR+ main image: RAM1 free for
local variables 51452, padding 22456; plain TR 107740 and 4248); the disassembly of `KernalCheck` (no push on entry). Not on hardware.

## 75. TDrive as a Multi IO service; 0.9.0.84 and 0.9.0.85 merged (0.9.0.86; host tests; not on hardware)

`main` takes both lines at once: `claude/tdrive-current` (0.9.0.85, the rebase on upstream main) and `multiio-layout` (0.9.0.84, the
Multi IO layout of section 73). They touched different files apart from CHANGELOG.md and this file, where both entries stay.

`firmware/UPSTREAM` moves to `eafc017d`, the fork's `tdrive` branch on `proto/combined-special-io` (TeensyROM's Multi IO, PR #3 of the
fork) with the C64 command mailbox. In that tree TDrive is only a Multi IO service:

* `IOH_TDrive`, `IOH_TDriveSwift`, `IOH_TDriveREU`, `IOH_TDriveSwiftREU` and `IOH_TDriveAgent` are gone as Special IOs, and with them
  `TDriveSwift_Remap()` (sections 32 and 34). `TD_IsHandler(h)` is `h == IOH_MultiIO` with TDrive KERNAL or TDrive Agent in the running set
  (`MultiIOMask`); `MultiIO_Remap()` turns a menu program's set into the one it runs.
* `TDrive_C128Launch()` sets `MultiIOLaunchCfg = miocTDriveAgent` for the launch instead of rewriting the next handler.
* TDrive's IO2 handler answers the descriptor at `$DF38-$DF3D` below the window; the rest of `$DF00-$DF7F` stays open bus for the REU.
* `TDrive_PreStart()` hooks DMA for the KERNAL build only when `eepAdMultiIOCfg1` has `miocTDriveDMA` (Multi IO's key `d`); the agent always.
* `U0>` writes bits 0-4 of EEPROM 4245/4246 and keeps bits 5-7.

`tests/fw_host` follows. `run.py` compiles `IOH_TDrive.c` and `IOH_TDriveAgent.c` only. `stub.h` stands in for the Multi IO symbols TDrive
uses (`MultiIOMask`, `MultiIOLaunchCfg`, `MultiIO_Remap`, the descriptor, `iosTDriveKernal` / `iosTDriveAgent`, the two cfg bits); main.cpp
and plain.cpp give a small model of `MultiIO_Remap` over a saved set. The checks on the combined handlers (which ACIA offsets reach SwiftLink,
the REU's `$FF00` snoop hand-back, the remap table) went with the handlers: Multi IO's own tests in the tree's `npm test` cover those parts
now. New checks: the mailbox at `$DE0A` with `$DE00-$DE09` and `$DE12` up unmapped; which running sets are TDrive handlers; the descriptor
through TDrive's IO2 handler, with `$DF00-$DF37` and `$DF3E-$DF7F` open; no ID registers after DEV1; the C128 launch's switch to the agent for
a set with TDrive KERNAL or TDrive Agent and none for a set without TDrive; the DMA hook Off / On by the setting, and the agent keeping it;
`U0>` keeping bits 5-7. The plain TR's checks moved to the agent's new addresses (`$DE0A`, mailbox `$DF40`, descriptor `$DF38`).

Run here against `eafc017` with clang (as CI): every check of `fwhost`, `fwhost_nodma` (299) and `fwplain` passes. That run had a local
stand-in for `c1541` (the cloud container had no VICE), so the three image checks at the end of `run.py` and the c1541-checked engine tests are
CI's to confirm, as are `make test-tr-headers` and the py65 and VICE targets.

`tests/asm/bustest.s` defaults to the mailbox at `$DE0A` (the mock still passes its own). `firmware/README.md` describes TDrive under
Multi IO in place of the three combined handlers.

## 76. The 6502 sources move to the fork's `tdrive` branch (0.9.1-tdrive-87; build and test layout; not on hardware)

Travis's rule for TeensyROM's repository: its tests may run 6510 code on the tree's own emulator (`tools/lib/mos6502.mjs`), not in VICE,
and nothing that needs a Commodore ROM goes in. Section 71 moved the firmware there; this section moves the rest that fits the rule.

* **On the branch now** (ACME, the menu programs' assembler): `Source/C64/TDriveKernal` (was `patches/`), `Source/C64/TDriveAgent` (was
  `vector/`), `Source/C64/TDriveCopy` (was `util/tdcopy.s`). Each port assembles to the same bytes as the ca65 source: the tree's
  `td_kpatch.h` and `td_agent.h`, the TDCOPY PRG, and the variants built here (no DMA LOAD; the VICE mock's mailbox at `$C800`/`$CA00`,
  with and without DMA; the agent at `$C800` and the C128's at `$3F00`; TDCOPY with the mock's registers), checked against ca65 builds of the
  old sources. TDCOPY then had three 40-column lines shortened. The tree's `tools/build-c64.mjs` writes the headers, so `make tr-headers`
  and `make test-tr-headers` are gone.
* **Tests that moved with them**: the KERNAL routines (reset hook, gate, bus scan, banner) on a synthetic image, TDrive Config, the menu's
  probe, TDCOPY against the real drive code (a FIFO server around `tdrive.c`), the glue harness (`tests/fw_host` became
  `Source/Teensy/tests/tdrive_glue_harness.cpp`, with images made by the tree's own reader) and the vector engine (`test_vvec.py` became
  `tdrive-vec.test.js`). py65 is needed here only for `DMATEST`.
* **What stays**: the overlay onto a stock KERNAL (`tools/build.py`, now assembling the tree's `tdkernal.asm` and cutting it at its
  `P_XXXX`/`P_XXXX_end` labels, with the stock-ROM checks), the VICE runs, the patch on each whitelisted ROM, the glue compared with that
  image (`tests/fw_host/run.py`, cards made with `c1541`), the engine against `c1541`, `DMATEST`, the release builds and the test disk.

## 77. One TR+ build: TDrive's DMA is a setting for the agent too (0.9.1-tdrive-88; host tests; not on hardware)

Since 0.9.0.86 Multi IO's key `d` (key `t` since the page was re-lettered, 88) turned TDrive KERNAL's DMA on or off at run time, so the `tr-plus` build without `Fab04_TDriveDMALoad`
(and with the `TD_DMA_LOAD=0` KERNAL table) only differed from `tr-plus-dma` in one way: the agent, which used DMA whenever it was compiled
in. The fork's `tdrive` branch now gives the agent the DMA hook only when the setting is On too (`TDrive_PreStart`, `IOH_TDrive.c`), and the
row reads "TDrive DMA". `tools/build_firmware.sh` builds the tree as it is for `tr` and `tr-plus`; `tr-plus-dma`, the `-DMA` tag and
`tools/build.py --table` are gone. With the setting Off, the KERNAL still asks for DMA parts and the Teensy, with no hook, answers each
through the window (the glue test checks both settings for both); `build/kernal-tr-nodma.bin` stays for a `/TDrive/kernal.bin` that never asks.
The plain TR has no DMA either way.

