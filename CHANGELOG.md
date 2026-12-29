# Changelog

Versions are named as the firmware build tags them, `v<TeensyROM version>-tdrive-<firmware/REV>`, from 0.9.1-tdrive-87 on.
0.9.0.81 to 0.9.0.86 below were already built and released as `0.9.1-tdrive-81` to `0.9.1-tdrive-86`.

## v0.9.1-tdrive-88

### Changed
- **One TR+ firmware.** The separate `-DMA` build is gone: TDrive's DMA is Multi IO's setting `t` (it was `d`; the page's keys are now `a` Special IO, `b`-`i` the services, `q`-`v` the rows below), now named **TDrive DMA**, Off until
  turned on, and it covers the agent too (a C128 in 128 mode, or TDrive beside Kernal Replace), which used DMA whenever the firmware had it.
  Off, every LOAD part, SAVE and VERIFY goes through the 128-byte window, as the non-DMA build did. A release carries
  `TeensyROM+_0.9.1-tdrive-88_full.hex` and `TeensyROM_0.9.1-tdrive-88_full.hex`. `docs/DESIGN.md` section 77.

Host tests; **not on hardware**.

## v0.9.1-tdrive-87

### Changed
- **TDCOPY is in the TeensyROM menu**, as "TDrive Copy Utility" under Utilities (with Multi IO and TDrive on). Its guide is the fork's
  `docs/TDrive_Copy_Utility.md`. Three lines of its screens were one character too long for 40 columns and now fit.
- **All the 6502 sources are on the fork's `tdrive` branch** (`eafc017` to `4f3cb99`): the KERNAL patch, the agent and TDCOPY were ported
  from ca65 to ACME there, byte-identical in every build, and their tests run on TeensyROM's own 6502 emulator and host builds. This
  repository keeps the runs that need VICE or Commodore ROMs, builds the KERNAL image, the release firmware and the test disk from that tree,
  and needs ACME in place of `cc65` for them. `docs/DESIGN.md` section 76.

Host tests and VICE; **not on hardware**. After flashing, pick the Special IO again.

## v0.9.0.86

### Changed
- **TDrive is a Multi IO service only.** Built on the fork's `tdrive` branch at `eafc017`, which sits on TeensyROM's Multi IO
  (`proto/combined-special-io`). TDrive has no Special IO of its own any more: pick "Multi IO" and turn TDrive on in its set. A TR+ runs
  TDrive KERNAL on a C64 and the agent otherwise (a C128 in 128 mode, the plain TR, or beside Kernal Replace). The combined Special IOs
  TDrive+SwiftLink, TDrive+REU and TDrive+Swift+REU are gone: Multi IO runs SwiftLink, the REU and the rest beside TDrive.
  **After flashing, pick the Special IO again.** `docs/DESIGN.md` section 75.
- **TDrive KERNAL's DMA is a setting**, Multi IO's key `d` (TR+), Off until turned on. Off, every LOAD part, SAVE and VERIFY goes through the
  128-byte window, as the upstream build does. The agent keeps its DMA.
- This version brings in 0.9.0.84's layout (the mailbox at `$DE0A`, the agent at `$DE0A`/`$DF40`, Multi IO's descriptor at `$DF38` in place of
  the ID bytes), which was on its own branch until now. Rebuild `kernal-tr.bin` for `/TDrive/kernal.bin` and any KERNAL in a ROM socket.
- The `U0>` numbers use bits 0-4 of EEPROM 4245/4246; bits 5-7 are kept for later use.
- New in the firmware, not from this repository: a C64 program can send the TeensyROM's `$64xx` commands through Multi IO's command mailbox.

Host tests (`tests/fw_host` reworked for Multi IO); **not on hardware**.

## v0.9.0.85

(0.9.0.84, the Multi IO layout, was on its own branch then; it is merged in 0.9.0.86.)

### Fixed
- **Saving to a damaged or unusual image no longer risks other files on it.** From the shared disk image engine: `V` (validate) stops with
  an error at a sector it cannot read, instead of freeing the rest of that file; it keeps the sectors of 1581 partitions on a `.d81` and the
  info blocks and records of GEOS files; scratching a 1581 partition frees that partition's sectors and no others; and a write error while the
  directory grows or a file is scratched no longer leaves a listed file on blocks marked free. Host tests; **not on hardware**.
  `docs/DESIGN.md` section 74.

### Changed
- **Built on current TeensyROM main** (`abab70e6`; `TRVersion` is still `0.9.1`). **The first start resets the TeensyROM's settings**
  (upstream's settings version changed), and with them the default Special IO and the drive numbers fixed with `U0>`: set them again.
  New from upstream, not run together with TDrive on hardware: REUs of 1-16 MB kept on the SD card, "Swift-Turbo No Web" and USB
  keyboard output Special IOs, and USB mouse changes. `docs/DESIGN.md` section 74.
- The engine can now read and write CMD native partitions (`.dnp`), but **the drive does not mount them yet**.

## v0.9.0.84 (not released)

### Changed
- **TDrive follows TeensyROM's Multi IO layout.** The agent is linked at `$DE0A` (was `$DE08`, on Passport MIDI's registers) and its
  mailbox is at IO2 `$DF40-$DF47` (was `$DF00`, on the REU's), so it can run beside SwiftLink, Passport MIDI, the REU and the USB mouse.
  After a reset, `SYS 56854` installs it (was `SYS 56852`). The KERNAL build's mailbox moves to `$DE0A` (was `$DE10`): the SD unit's
  number is `PEEK(56848)`, the USB unit's `PEEK(56849)`.
- **The mailbox has no ID bytes any more.** A TDrive handler is found by Multi IO's descriptor at `$DF38` (`TR`, then the running set),
  which the standalone TDrive handlers answer too. The KERNAL's gate and reset hook, the menu's PRG loader, the C128 boot ROM, TDrive
  Config and TDCOPY read it. Rebuild `kernal-tr.bin` for `/TDrive/kernal.bin` and any KERNAL in a ROM socket. Host tests;
  **not on hardware**. `docs/DESIGN.md` section 73.

## v0.9.0.83

### Fixed
- **A stuck serial DATA line no longer holds up a TDrive launch for minutes.** On a C64 whose serial port holds DATA low (a fault inside
  the machine; with nothing plugged in, `PRINT PEEK(56576) AND 192` gives 0 instead of 128), the bus probe before every launch waited
  in the C64's own LISTEN for a "drive" that was never there. Now the TR menu's probe, the KERNAL's scan on the first disk access and the
  banner's probe check DATA first. If it stays low for about 1 s, they send no LISTEN and the drives get the free numbers in order (SD 8,
  USB 9) after about 2 s, and the serial port says the DATA line is held low and that `U0>` pins the numbers. A healthy bus is probed as before.
  The fault itself is still there: real drives will not work on such a C64. The plain TR's agent scan does not have the check. Every
  build with the probe was affected (since 0.9.0.7 for the KERNAL's scan, 0.9.0.35 for the menu's, 0.9.0.36 for the banner's).
  `docs/DESIGN.md` section 72. Host tests (py65: `make test-busscan`, `test_banner.py`; `tests/fw_host`) and VICE with true-drive 1541s
  on a healthy bus; **not on hardware**. Rebuild `kernal-tr.bin` for `/TDrive/kernal.bin`.

## v0.9.0.82

### Fixed
- **Scratching a file that reaches tracks 36-40 of a 40-track D64 removes it.** The BAM of a 40-track image covers tracks 1-35 only,
  and the engine stopped freeing at the first block past track 35: the file stayed in the directory with its earlier blocks marked
  free, so the next save could overwrite it. Such blocks are now skipped, as the BAM rebuild (`V`) already did. Files written by
  TDrive never reach those tracks; one written by another tool or DOS can. Host test; **not on hardware**. `docs/DESIGN.md` section 70.
- **The engine refuses a write or close on a file whose write already failed.** It used to accept them, so a caller that closed after
  a write error re-created a plain save's entry over freed blocks, and an `@:` replace on a nearly full disk lost the original. The
  drive itself already dropped the channel after a write error, so TDrive's own SAVE behaved before too; the fix is for the engine's
  other users in the TeensyROM tree. Host tests; **not on hardware**. `docs/DESIGN.md` section 70.

### Changed
- **Built on TeensyROM main** (`999389e`: the 0.9.1 tag plus port-test serial output, debug-build timing commands, docs, and the
  shared engine itself, merged as PR #88), because the `shared-disk-*` series now builds on it. `TRVersion` is still `0.9.1`.
  `docs/DESIGN.md` section 70.

### Build
- **The firmware's source is now the `tdrive` branch of wesbiggs/TeensyROM**, not a patch kept here. `firmware/teensyrom-tdrive.patch`,
  `tools/make_tr_patch.sh` and the copies of the drive, glue, TDrive Config and menu sources are gone; the tests read them from that branch
  (fetched at the commit in `firmware/UPSTREAM`, or `make TR=<checkout>`), and the release builds it as it is. The firmware is unchanged.
  `docs/DESIGN.md` section 71.

## v0.9.0.81

### Changed
- **Built on TeensyROM 0.9.1.** The firmware is now upstream's release tag `Release_v0.9.1` (`27c53ace`) with TDrive on top. Since
  the 0.9.0.2 beta that 0.9.0.80 was built on, upstream changed only its docs, the pin check and the version, so apart from the version
  the firmware is 0.9.0.80's. `docs/DESIGN.md` section 69.
- **The version now reads `0.9.1-tdrive-81`.** TDrive keeps upstream's version and adds its own with upstream's special-build tag:
  the menu title reads `TeensyROM+ v0.9.1-tdrive-81`, and the files are `TeensyROM_0.9.1-tdrive-81_full.hex`,
  `TeensyROM+_0.9.1-tdrive-81_full.hex` and `TeensyROM+_0.9.1-tdrive-81-DMA_full.hex` (they were `0.9.0.2.<REV>`). A release's
  tag follows the same form: `v0.9.1-tdrive-81`.

### Build
- `tools/build_firmware.sh` runs upstream's `npm run build:tr` / `build:tr-plus` with `--tag tdrive-<REV>` (`tdrive-<REV>-DMA` for
  `tr-plus-dma`) and fails unless the hex is named for that tag (a tree with uncommitted edits would add `-dirty`).
  `tools/make_tr_patch.sh` no longer writes the REV into `TRVersion`, which stays upstream's (it also names the hex and the browser's
  User-Agent), so the patch changed only by losing that line. The fork's `tdrive-base` is rebased onto the tag without conflicts (each
  commit unchanged, `d64/` still byte-identical to the tree's `DiskImage`). Patch applies to a pristine `tdrive-base`; the tree's
  `npm test` (515) passes; `build_firmware.sh` reaches the compile for all three targets with the new banner; **not on hardware**.

## v0.9.0.80

### Fixed
- **DMA LOAD no longer corrupts memory on a C64.** With a `-DMA` build on a real C64, a LOAD into the RAM under the ROMs changed a byte
  it never loaded: `LOADTEST` failed every run with `BFF0-BFFF GUARD 1 BAD AT $BFFF` (`$D5` for `$55`), and *Quest for the King* failed
  at random. While the CPU is held for a DMA the KERNAL check still ran on the idle bus and, on a C64, its HIRAM sense drove the RAM
  address `$BFFF`. The drive now keeps the check off every cycle the CPU is held, for DMA LOAD, SAVE and VERIFY and for the Alt-button
  border flash. Every DMA build had it (0.9.0.52 on; reported on 0.9.0.73-DMA and 0.9.0.79-DMA); earlier hardware runs were all on a
  C128, which senses HIRAM another way. Host tests; **works on a real C64 (owner, 2026-12-10)**. `docs/DESIGN.md` section 68.

## v0.9.0.79

### Changed
- **Built on TeensyROM Beta 0.9.0.2.** The firmware is now upstream's `Beta_v0.9.0.2` (main at `3929f2dd`, the tag plus one docs
  commit) with TDrive on top, so the version reads `0.9.0.2.79`. Inherited from upstream, not TDrive changes and none run with TDrive
  on hardware: the bus waits convert nanoseconds to cycles once before they spin (#125) with retuned `nS_RWnReady`, `nS_VICStart` and
  the derived-signal read; Shift+S plays a `.sid` in the SIDHost extension (#123); the build info shows whether the RTC battery held.
  The bus timing changes touch the same path as the drive's IO1/IO2 answers (see the bus timing margin in `CLAUDE.md`), so a
  `BUSTEST` run belongs on the first hardware check. `docs/DESIGN.md` section 67.

### Build
- The fork's `shared-disk-*` chain and `tdrive-base` are rebased onto upstream main without conflicts (each commit unchanged, `d64/`
  still byte-identical to the tree's `DiskImage`); `firmware/UPSTREAM` names the new `tdrive-base`. The patch changed only in hunk
  offsets, the version stamp and the rebuilt menu header. Patch applies to a pristine `tdrive-base`; the tree's `npm test` (515) and
  `tests/fw_host` pass; `tr`, `tr-plus` and `tr-plus-dma` build; **not on hardware**.

## v0.9.0.78

### Fixed
- **Only `.d64`, `.d71` and `.d81` files mount.** A remote set (`trvdrive`), an Alt-button list entry or a remembered mount naming any
  other file of 174848 bytes or more mounted it as a disk (the format comes from the size): a 1 MB `.crt` became a writable D81, and a
  `SAVE` or `N:` from the C64 wrote into the cartridge file. Such a mount is now refused before the current disk is unmounted; the remote
  set answers "not a disk image". Since remembered mounts (0.9.0.3), remote set (0.9.0.8) and the Alt button (0.9.0.17). Found in a code
  review of the patched tree. Host tests; **not on hardware**. `docs/DESIGN.md` section 66.
- **A LOAD or SAVE keeps working when the drive's number changes under it** (a `U0>` on the command channel, or the automatic bus scan,
  while a fast LOAD or SAVE is open). The SAVE left its file unfinished and the channel open; the LOAD's blocks came back empty and never
  ended. The transfer now stays on its drive whatever number it answers to. Every version with `U0>` or the bus scan had it. Host tests
  (`tests/test_vio.py`, the tree's `tdrive-io.test.js`); **not on hardware**.
- **DMA builds: a VERIFY of a large card file no longer stalls the TeensyROM.** With nothing mounted, the fast VERIFY read the whole file
  to measure it before deciding it did not fit in RAM (a 4 MB file: 4 MB read while ASID, TCP and remote commands waited). It stops at
  the first byte past `$CFFF` now. Since DMA VERIFY (0.9.0.57). Host tests; **not on hardware**.
- **TDrive+REU and TDrive+Swift+REU: an immediate REU command now cancels a pending `$FF00` trigger**, as on the plain REU. Before, the
  program's next store to `$FF00` started a second transfer nobody asked for, over C64 or REU memory. Since TDrive+Swift+REU (0.9.0.28).
  Host tests (the tree's `tdrive-reu.test.js`); **not on hardware**.

### Changed
- TDrive Config's prompt for a list colour reads "Color 0-15:" (was "Colour").

### Build
- **TDrive Config is built from source inside the TeensyROM tree.** Its source is now ACME (`util/tdconfig.asm`, replacing the ca65
  `util/tdconfig.s`; the same bytes but for the prompt), the assembler of the other menu programs; the patch adds it as the C64 project
  `TDriveConfig` and the tree's own tool builds `tdconfig.prg.h` (made here before), so the tree's tests check the header
  against the source. `make util`, `make test-tdconfig` and `make testdisk` now need ACME 0.97 (as `make test-menuprobe` did).
- The patch also adds the review's host tests of the TDrive engine and handlers to the tree's `npm test` and documents the remote
  get / set commands in the tree's `docs/ControlComms.md`. All of this came from the code review on the fork's `tdrive-panel` branch.

## v0.9.0.77

### Changed
- **The DMA release now uses TeensyROM's own fix.** The maintainer merged the upstream version of 0.9.0.73's release fix (TeensyROM
  PR #106): `CloseDMA()` itself holds the Kernal Replace check off until the DMA line is released, with 0.9.0.76's store order. The
  drive's DMA LOAD, SAVE and VERIFY parts and the border flash now call it directly, and TDrive's own stand-in (`TD_CloseDMA()`,
  `tdCloseSnoop`) is gone. Upstream swaps the check only when the DMA line is known to be held, so a border flash whose transfer timed
  out releases without it, as upstream's other callers do. `docs/DESIGN.md` section 62.

### Build
- Built on the fork's `tdrive-base` rebased on upstream `823d92f4` (`firmware/UPSTREAM` `e6e0df8f`; `TRVersion` still `0.9.0.1`, so
  this build is `0.9.0.1.77`). Also inherited from upstream: interrupt-masked code runs from ITCM and the firmware build fails on a mask
  in flash (#115), USB controller register accesses kept inside the Phi2 window, asynchronous DMA starts on BA as the read cycle saw
  it, the snoop tap, and bench tools. `tdrive-base` now also carries the shared engine's read-only `.dnp` (CMD native partition) support,
  so `d64/d64.c` and `d64/d64.h` are copied from it again; D64/D71/D81 behave as before. The patch's edits to upstream files all still
  apply unchanged. Host checks only (the glue builds against the host stubs with clang, the engine builds as C and C++, upstream's
  `npm test`); **not on hardware**.

## v0.9.0.76

### Fixed
- **A DMA release could crash the TeensyROM+, most likely on the first one after power-on.** The drive's DMA LOAD, SAVE and VERIFY
  parts and the Alt button's border flash hold the Kernal Replace check off while the DMA line is released (0.9.0.73): they save the
  check, then point the bus hook at a stand-in that calls it. The compiler was free to store those two the other way round, and does,
  so a bus cycle between the two stores ran the stand-in with no check saved yet (a hard fault and a reboot) or with the one from the
  previous release. The saved check is now stored first; the fix adds no instructions. The TeensyROM maintainer found the same gap in
  the upstream version of this fix (TeensyROM PR #106). Every TR+ build since 0.9.0.73 had it. Host build only: the glue compiles
  against the host stubs, and the ARM compiler's output shows the two stores in order; **not on hardware**. `docs/DESIGN.md` section 62.

## v0.9.0.75

### Changed
- **The KERNAL's banner tag is now `TDUNITS:` (was `VDUNITS:`).** The firmware finds the two drive-number bytes for the power-on banner
  after this tag in the KERNAL it serves. A KERNAL built before this version (an old `sd:/TDrive/kernal.bin`, an EPROM, a MEGA65 core's
  KERNAL file) does not carry the new tag: it shows the stock banner line and, when resident, is no longer recognized as this build's.
  Rebuild `kernal-tr.bin` (the README's hash row is updated). Firmware builds; patch regenerated; host tests and VICE; **not on hardware**.

### Build
- The remaining `vd`/`VD` names are now `td`/`TD`: the firmware and library identifiers (`VD_*` → `TD_*`, `vd_*` → `td_*`, `vdXxx` →
  `tdXxx`, `VDREU_Snoop` → `TDREU_Snoop`, the build knobs `TD_DEV0`/`TD_DEV1`/`TD_NSLOT`/`TD_TRACE`, `TD_DMA_LOAD=0` for the build without
  DMA LOAD), the files `d64/td_cfg.h`, `patches/tdbanner.s`, `vector/tdagent.s` (and the generated `td_kpatch.h`, `td_agent.h`,
  `build/tdagent*-vice.prg`, `build/kernal-td.bin`), and TDSUITE's machine-code tag (`"TD"`). `VD_COLD` keeps its name: the shared disk
  image engine (TeensyROM's `Source/Teensy/DiskImage`) uses it.

## v0.9.0.74

### Fixed
- **Images with long names (shown as aliases like `THE-PU^SIDE1.D64`) in TDrive Config's list and on the Alt button.** TDrive Config writes the
  names its browser shows, i.e. the aliases, into `/tdrive-config.txt`; the Alt button looked for those names on the card as they were, so it skipped
  such an entry as missing, and TDrive Config never drew the `*` (mounted) next to it. The firmware now finds the host file (and folder) of each alias
  in a list entry, and the drive reports the mounted image to TDrive Config in the same alias spelling. `trvdrive` set takes alias paths too. Every version
  with aliases (0.9.0.47-0.9.0.73) had the bug. Host test; **not on hardware yet**. `docs/DESIGN.md` section 63.
- **TDrive Config works on the plain TeensyROM (and with "TDrive Agent" on the TR+).** Started from the TR menu, it said "TDrive is
  not active. Start this program from the TeensyROM menu with the TDrive KERNAL." (first reported by beta tester comicbookman, the
  first plain-TR user). It looked for the drive's registers only where the TR+ KERNAL build has them (`$DE10`); under the agent
  they are at `$DF00`, and `$DE16` reads the agent's own code. It now finds them by their ID bytes (`$DE19/$DE1A` or `$DF09/$DF0A`) and
  writes nothing to IO before it has found them. Under the agent it also does the bus scan itself before reading the device numbers, so
  with a real drive at 8 it opens the SD unit on its real number (9), not the drive's. The message now says "with a TDrive Special
  IO". Every agent build had the bug (since 0.9.0.58). py65 (`tests/test_vdconfig.py`, both layouts, with and without real drives);
  **not on hardware**. `docs/DESIGN.md` section 64.
- **VDCOPY sees the SD and USB units on the plain TeensyROM (and with "TDrive Agent" on the TR+).** It read the device numbers at the
  TR+ KERNAL build's `$DE16/$DE17`, which under the agent is the agent's own code, so it showed no TDrive unit and picked its defaults and
  its "is this a TDrive unit" decisions (whole-disk copy: `CD:`/`N:` on a TDrive source or destination) as if there were none. It now finds
  the registers by their ID bytes as TDrive Config does, and under the agent runs the bus scan before reading the numbers (a real drive at 8:
  the SD unit is 9, as the drive will answer). Every agent build had the bug (since 0.9.0.58). py65 (`tests/test_vdcopy.py`: the agent with
  a real drive at 8 and a disk copy onto it, the agent on an empty bus, no handler); **not on hardware**. `docs/DESIGN.md` section 65.

### Build
- The GitHub repository is now `wesbiggs/teensyrom-tdrive` (was `teensyrom-vdrive`; GitHub redirects the old URL). The README's
  install line, the build tools and the comments the patch carries into the TeensyROM tree use the new name (no behaviour change of its own).
- The utilities and test files are renamed from `vd*` to `td*`: `VDCOPY` is `TDCOPY` (`util/tdcopy.s`, `build/util/tdcopy.prg`), TDrive Config's
  source is `util/tdconfig.s` (on the test disk as `TDCONFIG`; in the TeensyROM tree `tdconfig.prg.h`), `VDSUITE` is `TDSUITE`
  (`tests/basic/tdsuite.bas`, scratch folder `TDSCRATCH`), and the test files are `tdtest.d64`, `tdbad.d64` and `tdplain.prg` (also the
  release assets). `make test-tdconfig` / `make test-tdcopy` (`tests/test_tdconfig.py`, `tests/test_tdcopy.py`). Copy the new test files to
  the card; the old `vd*` ones can be deleted (with a left-over `/VDSCRATCH` folder). The firmware's behaviour is unchanged.

## v0.9.0.73

### Fixed
- **DMA builds: a LOAD started with the screen blanked and sprites off could fail with DEVICE NOT PRESENT** (seen in *Quest for the King*,
  whose engine and overlay loads failed right after the previous load and worked after a key press). Each 2 KB part was written,
  but the TeensyROM could not let the C64 run again: its bus interrupt only releases the DMA line on a cycle the Kernal Replace
  check does not claim, and while the line is held the idle address bus looks like a KERNAL read, which the check claims every time.
  Only VIC badlines and sprite fetches let a cycle through, so with the display off the release gave up after 100 ms and the load
  failed. The drive now holds the check off until the release, for DMA LOAD, SAVE and VERIFY and for the Alt button's border flash.
  Every DMA build since DMA LOAD (0.9.0.52) had the bug. **Works on hardware (owner, 2026-11-16, C128 in C64 mode): the game's
  loads work, a 2 KB part takes 2.3 ms, the Alt-button flash works.** Host test. `docs/DESIGN.md` section 62. This fix left a gap
  between two stores that a bus cycle could land in, closed in 0.9.0.76.

### Added
- **More counters in the remote get's `"dbg"` JSON** (`trlib`'s `vdrive_get()`; `trvdrive` does not print them): `dma` (DMAs, failed
  starts, failed releases, the longest in µs, when the last one failed and its address), `ld` (fast LOAD opens and the ways a LOAD
  ends in DEVICE NOT PRESENT) and `log`, the last 16 mailbox commands with their answers and times. `docs/DESIGN.md` section 62.

### Changed
- **Rebased on upstream TeensyROM `a1dbf5e3`** (upstream's version is now `0.9.0.1`, its first beta toward 0.9.1), so this firmware
  calls itself **`0.9.0.1.73`** (the menu title, the hex name `TeensyROM+_0.9.0.1.73_full.hex`, the flash tool) rather than `0.9.0.73`.
  No other upstream change. The fork's `tdrive-base` is the same commit as its `shared-disk-image` (`9df749d5`). Patch applies
  cleanly; **not built or on hardware yet**.

## v0.9.0.72

### Changed
- **Rebased on upstream TeensyROM `7b8ef116`** (main as of 2026-11-16; the fork's `tdrive-base` branch adds the shared disk image engine on
  top). Upstream's Kernal Replace now serves its image from DTCM itself (TeensyROM PR 101), so TDrive's own `kernalreplace-fixes.patch`
  is gone. Also inherited: USB transfers no longer hold off the bus interrupt (PR 103: the cause of crashes and late bus answers under USB
  serial traffic), the USB Mouse Special IO and Minesweeper, C128-mode launches without Kernal Replace (PR 98), and upstream's DMA and
  REU fixes (PRs 92, 99, 100). **The TDrive Special IOs move down one place** in the list, after upstream's new USB Mouse entry: if your
  stored default Special IO was a TDrive entry, choose it again in Settings. Firmware builds (TR+); host tests and upstream's tests;
  **not on hardware**. `docs/DESIGN.md` section 61.

### Build
- `firmware/kernalreplace-fixes.patch` removed; `tools/make_tr_patch.sh` no longer applies it. The `LATE_ISR_TRACE` debug counters it
  carried are gone with it.

## v0.9.0.71

### Changed
- **The TDrive entries now come last in the Special IO list**, after every Special IO of upstream TeensyROM (Swiftlink, the MIDI
  ones, REU, Kernal Replace, Debug, REU TR Page, GeoRAM): TDrive, TDrive+SwiftLink, TDrive+Swift+REU, TDrive+REU, TDrive Agent.
  Upstream's own entries keep the positions they have in stock firmware, so a default Special IO chosen under stock firmware
  means the same one here, and new upstream entries no longer shift the TDrive ones' neighbours. **If your stored default
  Special IO was a TDrive entry, Kernal Replace or Debug (any earlier TDrive build), it now selects a different entry: choose it
  again in Settings.** Firmware builds (TR+ with DMA, plain TR); host tests; **not on hardware**.

## v0.9.0.70

### Changed
- **The Alt button's border flash is done by DMA again, under every TDrive handler**, so it flashes under TDrive Agent and in C128
  mode too (0.9.0.66-0.9.0.69 flashed only under the KERNAL handlers, through the KERNAL's IRQ routine). The KERNAL's `irq_border`
  and the BORDER register `$DE18` are gone again. **Rebuild `kernal-tr.bin`** (new SHA-256 in the README). On hardware this is the
  code of the experimental 0.9.0.69 built without its `ISRs.c` edit (owner, 2026-11-13, before the rename): the flash in C64 BASIC
  and in a program under the KERNAL handler and the agent, and Exit to C128 BASIC, all work. The DMA flash of 0.9.0.63-0.9.0.65
  crashed on hardware; why is not known (`docs/DESIGN.md` section 60). This build itself is **not on hardware** yet.

### Added
- **A trace of every Alt-button step**, on the serial console as it happens and kept across a TeensyROM reboot: which action the
  press goes to and the Alt setting, the tap, the switch, the image mounted, the flash, each border request, the hold, the VIC read,
  the `$D020` write, the release. After a reboot the next TDrive launch prints what was kept (`TDrive trace from before the last
  reboot`) with the reset reason and any CPU fault's return address. The border flash's counters are also in the remote get's JSON
  (`"dbg"`). A line `!nodma` in `/tdrive-config.txt` switches disks without the border flash (no DMA at all). Host tests
  (`tests/fw_host`); **not on hardware** in this form (it was in 0.9.0.69).

## v0.9.0.69

### Fixed
- **Changing the disk while a program has a file open for writing no longer damages the new disk.** A remote swap (`trvdrive`,
  command `0x64E4`) or an Alt-button switch opened the new image first and only then closed the unit's channels, so a file a
  program had left open for writing (`OPEN 2,8,2,"LOG,S,W"` between `PRINT#`s) was closed against the new image: its last block,
  BAM entries and directory entry were written into it, and on the old image the file stayed unclosed (a `*SEQ` splat). The
  channels are now closed first, on the old image, as `CD:` always did. Unmounting with an empty path lost the file the same way
  (the image was closed before its channels). In every version with the remote swap (0.9.0.8) or the Alt button (0.9.0.17), up to 0.9.0.68.
  Host test (`tests/fw_host`); **not on hardware**. `docs/DESIGN.md` section 20.

## v0.9.0.68

### Changed
- **VDrive is now called TDrive.** Everything in the project uses the new name: the Special IOs in the TR menu ("TDrive KERNAL",
  "TDrive+SwiftLink", "TDrive+Swift+REU", "TDrive+REU", "TDrive Agent"), the power-on banner (`TDRIVE SD 8 USB 9`, also on the C128's
  start-up message), "TDrive Config", serial messages, source files (`d64/tdrive*.c`, `firmware/IOH_TDrive*.c`,
  `firmware/teensyrom-tdrive.patch`) and identifiers (`Fab04_TDrive`, `TDrive_PreStart`, ...). The repository keeps its name
  (`teensyrom-vdrive`) for now, and the remote-control client in teensyrom-rcp is still `trvdrive` (its protocol has no name in it).
  Entries below this one were rewritten with the new name; those versions said VDrive.
- **Files on the card are renamed too; rename yours by hand:** `/.vdrive` (the remembered mount) is now `/.tdrive`,
  `/vdrive-config.txt` (the Alt button's lists) is now `/tdrive-config.txt`, and `sd:/VDrive/kernal.bin` is now `sd:/TDrive/kernal.bin`.
  The old names are not read any more.
- **Rebuild `kernal-tr.bin`**: the banner text changed (new SHA-256 in the README). Version 0.9.0.67 is the experimental
  `dma-border-isr` build. Host tests and VICE (`make test`); TR+ patch regenerated and checked with `git apply --check`; **not on hardware**.

## v0.9.0.66

### Fixed
- **The Alt button's disk switch no longer crashes the machine.** Since 0.9.0.64 (0.9.0.63 under TDrive Agent) the border flash was
  written by DMA, holding the running program for every flash step; on hardware that corrupted the screen and then sent the TeensyROM
  back to its menu, in C64 BASIC, in programs and in C128 BASIC (owner, 0.9.0.65). The flash is the KERNAL IRQ routine's again, as in
  0.9.0.63 and before (`irq_border`, the BORDER register `$DE18`), the way that worked on hardware since 0.9.0.17. Under TDrive Agent
  (the plain-TR vectors, C128 mode) the disk still switches, but the border no longer flashes. **Rebuild `kernal-tr.bin`**: it is
  byte-identical to the 0.9.0.63 image again (SHA-256 in the README). A cause, under the KERNAL handlers, is described in
  `docs/DESIGN.md` section 60 (the bus ISR's safe-freeze logic does not see the cycles the KERNAL snoop takes); it is being tried
  as an experimental 0.9.0.67. Host tests (`make test-border`, `tests/fw_host`); **not on hardware** in this form (the IRQ flash itself is).

## v0.9.0.65

### Added
- **The C128's start-up message shows the drives** (128 mode, with a TDrive Special IO as the default): after Exit to C128 BASIC or a
  128-mode program launch, its last line reads ` ALL RIGHTS RESERVED  TDRIVE SD 8 USB 9`, centered in 40 or 80 columns, with the same
  `SD10` / `NOSD` / `NOUSB` forms as the C64 banner. The automatic numbers are settled by the bus scan at start-up now instead of on
  the first disk access, so the line shows what the drives keep. Written only over the message itself (40 columns) or with the cursor
  where the message leaves it (80 columns). Host tests (`tests/test_vvec.py`) and VICE `x128` (`make test-agent`, 40 columns); **not on
  hardware**. `docs/DESIGN.md` section 59.

## v0.9.0.64

### Changed
- **The Alt button's border flash is done by DMA under every TDrive handler** (TR+), as it already was under TDrive Agent since
  0.9.0.63: the Teensy writes `$D020` itself, only when the VIC is mapped in at that moment. The KERNAL no longer takes part: its IRQ
  hook `irq_border` and the BORDER mailbox register are gone (`$DE18` is now unused; the ID registers stay at `$DE19/$DE1A`), so the
  IRQ routine is stock again and `$9C` is left alone; a program that takes the KERNAL IRQ over now gets the flash too. A resident
  TDrive KERNAL (EPROM, MEGA65) from an earlier revision keeps its drives but no longer flashes. **Rebuild `kernal-tr.bin`** (new
  SHA-256 in the README). Host tests (`tests/fw_host`, both handler kinds); **not on hardware**. `docs/DESIGN.md` section 58.
- **One test program, `VDSUITE`.** The separate programs on `vdtest.d64` are folded into it: SEQTEST, DOSTEST, DOS2TEST, BLKTEST and
  RELTEST were already its image sections; CDTEST's root header and missing-image (62) checks joined setup (`1`), GETRAW's byte-by-byte
  `GET#` read joined each image section (now 44 checks; "run all" 191), and SOAK, STATUS and RENUM are menu items `15`-`17` (the soak saves
  its own 4 KB file; renumber goes on with the new number). BUSTEST, LOADTEST, VAULTTEST and REUTEST are machine code appended to the
  program (`tests/asm/suite.s`), items `11`-`14`; REUTEST's buffers moved to `$6000`/`$8000` (VDSUITE lowers the top of BASIC to `$6000`).
  `DMATEST` stays separate. `vdtest.d64` now holds `VDSUITE`, `DMATEST`, `HELLO`, `BIG`, `LDA000`, `LDD000`, `VDCOPY`, `VDCONFIG`.
  VICE (`make test`): every item but `12` (its `LDD000` overwrites the mock's mailbox), with a 512 KB REU in the `basic` run; the agent run
  takes VDSUITE's setup and D64 sections. **Not on hardware** in this form (the checks themselves are the hardware-run ones). `tests/basic/README.md`.

### Build
- **The VICE mock polls instead of waiting fixed pauses** (`tools/tdrive_mock.py`): after each typed command it serves the mailbox until
  the machine waits for keyboard input again (keyboard buffer empty, the screen editor's cursor flag on). Locally the VICE runs went from
  about 26 minutes (the last CI run) to about 13 (`basic` 9 to 5 minutes, the agent runs 2-3 minutes to under one). Resets blank the screen
  first, so an old `READY.` cannot pass for the new one. The dead-handler check was passing on a stale `DEVICE NOT PRESENT`: the mock answered
  the mailbox on every monitor stop, so the drive never went away; now it does, and the KERNAL's time-out to the real bus is really checked.
- The release workflow is now **"build artifacts"** (`.github/workflows/artifacts.yml`, was `release.yml`): besides the three firmware
  hex files it builds the test files `vdtest.d64`, `vdbad.d64` and `vdplain.prg` and attaches them to a published release too. It now
  runs only on demand (a published release or a manual run), no longer on pushes that touch the firmware. Not run in CI yet.
- GitHub Actions updated off the deprecated Node 20 versions: `checkout` v7, `setup-python` v7, `setup-node` v7, `cache` v6,
  `upload-artifact` v7, `download-artifact` v8 (all Node 24). No change to what the workflows do; not run in CI yet.

## v0.9.0.63

### Added
- **Exit to C128 BASIC installs the drives** when a TDrive Special IO is the default: it now starts through the C128 boot ROM, like a
  C128 program, whose loader installs the agent (no `SYS 56852`, no `RUN` typed). Upstream's plain reset is kept otherwise. Upstream's
  boot-ROM test and a one-off run of the loader in its 6502 emulator; **not on hardware**. `docs/DESIGN.md` section 57.
- **The Alt button switches disks under TDrive Agent** (TR+; on a C64 and on a C128 in 128 mode), as it does under the KERNAL
  handlers, with the border flash done by DMA (`$D020`) since the agent has no IRQ hook: only when the VIC is really mapped in at
  that moment, never in 80 columns. Host tests (`tests/fw_host`); firmware builds; **not on hardware**. `docs/DESIGN.md` section 57.

## v0.9.0.62

### Added
- **TDrive on a C128 in 128 mode** (BASIC 7.0), through the same agent as the plain TeensyROM's vector build: a C128 BASIC program the
  TR menu starts in 128 mode (upstream's [PR 96](https://github.com/SensoriumEmbedded/TeensyROM/pull/96)), with any TDrive Special IO as
  the default, gets the agent instead (a cartridge cannot replace the C128's own KERNAL in 128 mode), after the drive's start-up
  (SD/USB, the auto-mount from the image it came from, the remembered mounts); the boot ROM's loader installs it before RUN. After
  Exit to C128 BASIC, or after a reset, `SYS 56852` installs it. The engine tells the C128's KERNAL from a C64's by itself and switches
  RAM banks for BASIC 7's strings and BLOAD/BSAVE. RUN/STOP+RESTORE keeps the drives (through BASIC 7's warm-start vector `$0A00`).
  Host tests (`tests/test_vvec.py`, `tests/fw_host`) and VICE `x128` (`make test-agent`: `DIRECTORY`, `DLOAD`, `DSAVE`, `DVERIFY`,
  `BLOAD`/`BSAVE` in bank 1, `DOPEN`/`DCLOSE`, `DS$`, `COPY`, `RENAME`, `CONCAT`, `SCRATCH`, `COLLECT`, `BOOT`, a true-drive 1541 on the
  same bus); **nothing on hardware yet**, FAST (2 MHz) mode on hardware the main open question. `docs/DESIGN.md` section 56.

### Fixed
- `R0:NEW=0:OLD` (the drive prefix on the old name, as the 1541 manual writes it and BASIC 7's `RENAME` sends it) answered 62; the
  later names of `S0:A,0:B` kept their `0:` too.
- `C0:A=0:A,0:B` (BASIC 7's `CONCAT`) answered 63 FILE EXISTS; a 1541 appends B to A, and so does the drive now (another existing
  new name is still 63, as on a 1541; both checked against a true-drive 1541 in VICE). Unit tests.

### Changed
- A 128-mode launch with a TDrive KERNAL Special IO as the default runs the agent: the KERNAL handlers' bus hook never reaches the
  C128's ROM. The patch hooks upstream's `C128Prg.ino` and `C128PrgBoot.asm` ([PR 96](https://github.com/SensoriumEmbedded/TeensyROM/pull/96)),
  both in the fork's `7b3c3294`; that base does not have upstream's [PR 98](https://github.com/SensoriumEmbedded/TeensyROM/pull/98)
  (plain Kernal Replace dropped for a 128-mode launch) yet, which only matters with plain Kernal Replace as the default.
  Firmware builds (`tools/build_firmware.sh tr-plus`); fw_host and upstream's boot-ROM test pass on the patched tree.
- The agent's INSTALL reads the KERNAL's jump table first (one more round trip on a C64), and LOAD sets `$AE/$AF` to the start address
  before "LOADING", as the stock LOAD does.

## v0.9.0.61

### Changed
- **The D64/D71/D81 engine is now TeensyROM's shared one** (`Source/Teensy/DiskImage`, which GEOS, the TR block device and the menu's
  image browser also use): the patch no longer carries its own `tdrive/d64.c` and `d64.h`. The glue includes `DiskImage/DiskImage.h`, and
  the patch now applies on the fork's `kernalreplace-fixes` branch (`7b3c3294`, which already holds `kernalreplace-fixes.patch`), not on
  upstream `main`; `firmware/UPSTREAM` names that commit and the fork, and `tools/build_firmware.sh` fetches from it.
  `d64/d64.c`, `d64.h` and `DiskImage.h` here are byte-identical copies for the host tests; `tools/make_tr_patch.sh` refuses a tree whose
  copies differ. What the newer engine changes for the drive: `@:` (save with replace) keeps the old file until the new one closes, as a
  1541 does (so a disk too full for both gives `72` and leaves the old file; a locked old file gives `26`); a write that runs off the last
  track starts over from the first instead of reporting the disk full; a failed close removes the half-written file.
- **Image writes reach the card the way the TR block device's do** (`DiskImage/WriteBack.h`, shared with it): a mounted image is now an
  SdFat `FsFile` on the unit's volume (`SD.sdfs`, the USB stick's `mscfs`) instead of an SD.h `File`, whose `flush()` dropped whether the
  sync worked. A sync the card fails now leaves the image dirty and is tried again after the next idle quarter second (it used to be
  counted as done); the serial console says `TDrive n: writes are not reaching the card; retrying` once, and `last writes did not reach
  the card` when an unmount's close fails. Unmount, and a new launch, close the image (which syncs) instead of leaving it open until the
  next mount. Host test (`tests/fw_host`: a failing card, the retry, the recovery).
  Unit tests, `tests/fw_host` (both DMA builds) and the TR+ firmware build; **not on hardware**. `docs/DESIGN.md` section 55.

## v0.9.0.60

### Fixed
- **A program launched from inside a `.d64`/`.d71`/`.d81` in the TR menu got the remembered image mounted instead of that one** under
  TDrive+REU and TDrive+Swift+REU (0.9.0.55-0.9.0.59; the other TDrive Special IOs were not affected). 0.9.0.55 frees the menu's
  directory listing before the drive starts, and upstream's free also resets the menu source and the image path the auto-mount reads.
  The drive now notes both first. Host test (`tests/fw_host`); firmware builds; works on hardware (owner, 2026-11-10, C128 in C64 mode, on the build then numbered 0.9.0.58,
  i.e. without 0.9.0.57's DMA SAVE/VERIFY and 0.9.0.58's agent:
  `LOADTEST` launched from inside `vdtest.d64` with another image remembered, `REUTEST` full size). `docs/DESIGN.md` section 50.

### Added
- `LOADTEST` on the test disk (`tests/asm/loadtest.s`, data files `LDA000` and `LDD000`): a LOAD into the RAM under BASIC
  (`$A000-$BFEF`) and one across `$D000` (`$C7F0-$DBFF`: RAM, then VIC, SID and colour RAM by the window path), every byte, the guards,
  the RAM under I/O, the end address and the jiffies checked. VICE (true-drive 1541, stock LOAD; the checker catches planted errors);
  on hardware (owner, 2026-11-10, C128 in C64 mode, the build then numbered 0.9.0.57-DMA, now 0.9.0.59): passes, `LDA000` in 2 jiffies, `LDD000` in 6. One unexplained first run from the
  TR menu failed both loads with FILE NOT FOUND (4); not reproduced since, power cycle included. `docs/DESIGN.md` section 49.

## v0.9.0.59

### Changed
- **Rebased on upstream TeensyROM `ac24701b`**, which merged [PR 85](https://github.com/SensoriumEmbedded/TeensyROM/pull/85) (the
  Ethernet stack polled from `loop()` while a replaced KERNAL is served). `firmware/kernal-fnet-poll.patch` is gone; the firmware now
  has #85 as merged, with its review fixes: the PIT is unmasked for SwiftLink browser commands as well as AT commands, `ReadC64Mem`
  replies and file sends poll the stack while the socket is full instead of spinning, and the poll is held from the KERNAL's PreStart
  until the menu returns whatever the Special IO (so the TDrive Special IOs need no entry of their own; TDrive+SwiftLink keeps the PIT
  unmask through `Fab04_TDrive`). Also from upstream since `6518b966`: the Special IO "REU+USB Mouse/Disk" for GEOS, the C64 banner row
  composed on the Teensy, the C128 2 MHz bus test. Firmware builds; fw_host and upstream's `npm test` pass on the patched tree. On hardware, as a build numbered 0.9.0.57 before this
  branch was renumbered (without 0.9.0.57's DMA SAVE/VERIFY and 0.9.0.58's agent) (owner, C128 in C64 mode, TDrive+Swift+REU):
  `BUSTEST` clean in 4 runs with Ethernet on and `trls` traffic over TCP; with USB serial traffic a few late answers (the known USB core issue).
  Also on hardware (owner, 2026-11-10, NTSC C128 in C64 mode, the same build with `-DMA`): TR menu and banner, TDrive launches from F2 and the SD browser,
  clean directory listings, `VDSUITE` "run all" on SD and USB (the first full suite with DMA LOAD). Not yet on a C64.

## v0.9.0.58

### Added
- **TDrive on the plain TeensyROM (no TR+), through the KERNAL's RAM vectors** (branch `plain-tr-vectors`): the C64 keeps its own
  KERNAL (tape keeps working), its vectors point into a 246-byte 6502 agent served from IO1 `$DE08`, and the drive logic runs on the
  Teensy (`d64/tdrive_vec.c`). The Special IO is "TDrive" on the plain TR and "TDrive Agent" on the TR+; the TR menu's PRG loader
  installs the agent at launch (`SYS56852` installs it by hand). Host tests and VICE (GeoRAM stands in for the served page);
  **nothing on hardware yet**, the menu loader change is not run anywhere. `docs/DESIGN.md` sections 52-54.

### Changed
- On the TR+ the new "TDrive Agent" entry sits before Kernal Replace in the Special IO list: a stored default of Kernal Replace or
  Debug now selects the entry below it; pick it again.

## v0.9.0.57

### Added
- **DMA SAVE and VERIFY** (TR+ `-DMA` build): `SAVE` takes the program out of C64 RAM by DMA, up to 2 KB at a time,
  instead of the C64 copying it into the 128-byte window; `VERIFY` is compared by the TR+ (file against RAM read by DMA) instead of one
  mailbox round trip per byte, and `?VERIFY ERROR` comes out as before. Only `$0200-$CFFF` is read by DMA: a SAVE goes on through the window
  above `$D000`, and a VERIFY of a file that reaches outside that range uses the stock byte path. A firmware without DMA (or an older one)
  gets window SAVEs and the stock VERIFY from the same KERNAL. `docs/DESIGN.md` section 51; host, glue and VICE tests; **not on hardware**
  (DMA reads of a running machine are new: see the remote-read note in `CLAUDE.md`). **Rebuild `kernal-tr.bin`** for `/TDrive/kernal.bin`
  (new SHA-256 in the README); `kernal-tr-nodma.bin` is unchanged.

## v0.9.0.56

### Fixed
- **Programs launched from the TR menu with a TDrive Special IO ran on the C64's own KERNAL** (0.9.0.54 and 0.9.0.55): freeing the
  KERNAL's 8 KB heap copy (0.9.0.54) also made the hand-over after the program transfer skip re-hooking the replacement KERNAL, so
  TDrive Config hung after switching to lower case and other programs had no virtual drives. Works on hardware (owner: TDrive Config
  launches from the TR menu again). `docs/DESIGN.md` section 50.

## v0.9.0.55

### Fixed
- **TDrive+REU one bank short when launched from the SD/USB browser** (512 KB from F2, 256 KB from the browser): the menu's 64 KB
  directory listing was freed only after the drive had opened its files above it, leaving a hole the REU's banks could not use.
  It is now freed first. Works on hardware (owner: TDrive+REU 512 KB with `REUTEST` launched from the SD browser). `docs/DESIGN.md` section 50.
  **Broke the auto-mount** of the image a program is launched from under the two REU Special IOs (fixed in 0.9.0.60).

## v0.9.0.54

### Fixed
- **TDrive+REU still 256 KB after 0.9.0.53** (62 banks): TDrive now frees the 8 KB heap copy of the KERNAL that Kernal Replace's
  start-up keeps (TDrive serves from its DTCM copy), and the TDrive+REU / TDrive+Swift+REU inits print the free RAM2 before the REU
  allocates. On hardware (owner): 512 KB from F2, still 256 KB from the SD browser (fixed in 0.9.0.55). **Broke menu launches with a
  TDrive Special IO** (fixed in 0.9.0.56). `docs/DESIGN.md` section 50.

## v0.9.0.53

### Fixed
- **REUs back to full size**: the drive's buffers (~9.4 KB: the drive state, the DMA LOAD buffer, the Alt-button list, the alias
  hashes) sat in RAM2 as `DMAMEM` statics, which shrink the heap the REU takes its 8 KB banks from. The REU got 63 banks and rounded
  down to 32, so the plain "512KB REU" and TDrive+REU gave 256 KB (stock: 512 KB). They are now in RAM1 (DTCM). On hardware (owner):
  the plain "512KB REU" 512 KB again; TDrive+REU still 256 KB (fixed in 0.9.0.54/0.9.0.55). `docs/DESIGN.md` section 50.

### Added
- `REUTEST` on the test disk (`tests/asm/reutest.s`): the REU's real size by bank wrap, then a check of every byte.

### Build
- **Releases carry firmware**: publishing a GitHub release builds three hex files in CI (`tools/build_firmware.sh`, on the upstream commit
  in `firmware/UPSTREAM`) and attaches them: `TeensyROM_<ver>_full.hex` (plain TR, no TDrive yet), `TeensyROM+_<ver>_full.hex` (without
  DMA LOAD) and `TeensyROM+_<ver>-DMA_full.hex` (with DMA LOAD; the menu shows `<ver>-DMA`).

## v0.9.0.52

### Added
- **DMA LOAD**: the TR+ writes `LOAD` data straight into C64 RAM by DMA, up to 2 KB at a time, instead of the C64 copying it out of the
  128-byte IO2 window. A 48 KB program loads in about 0.23 s instead of 1.4 s (owner, C128 in C64 mode). The KERNAL's LOAD loop sends
  the load address with each request; below `$0200` and in `$D000-$DFFF` the window path is still used. A failed DMA ends the LOAD with
  DEVICE NOT PRESENT. `VERIFY` and `SAVE` are unchanged. `docs/DESIGN.md` section 49; host, glue and VICE tests; timed on hardware,
  the other hardware checks (loads under ROM and across I/O, VDSUITE, SwiftLink) not done yet.
  **Rebuild `kernal-tr.bin`**: an older firmware fails every LOAD with this KERNAL.
- Build switches: the firmware's DMA LOAD is compiled in only with `Fab04_TDriveDMALoad`, and the KERNAL's request only with
  `VD_DMA_LOAD` (on by default). `VD_DMA_LOAD=0 tools/make_tr_patch.sh <tree>` writes a patch without either (for upstream
  TeensyROM pull requests); `make build/kernal-tr-nodma.bin` builds the matching KERNAL, byte for byte the 0.9.0.51 loop.

## v0.9.0.51

### Fixed
- Remote commands that receive a payload (`WriteC64Mem` and the like) keep the Ethernet stack polled while they wait for its bytes.
  With the timer interrupt masked while a Kernal Replace or TDrive handler runs, a wait could not receive the rest of a payload.
  Also part of upstream TeensyROM PR 85. Not shown to fix anything seen: the `DMATEST` time-outs it was meant for turned out to be
  WiFi loss on the host's path (`docs/DESIGN.md` section 48).

### Added
- `tools/dmatest.py`: `--nodelay` (TCP_NODELAY), `--slow MS` (list slow commands with send and reply times) and the slowest round in
  the summary. `DMATEST` passed 300 rounds over a wired link (C128 in C64 mode).

## v0.9.0.50

### Changed
- **TDrive Config's browser reads folder listings in 128-byte blocks**, the way the KERNAL's fast `LOAD` does (`FLOAD_OPEN` /
  `FLOAD_BLK` through the IO2 window), instead of one mailbox round trip per byte. Folders with many files open much faster (reported
  slow on a MEGA65 with a full card). Falls back to `OPEN` + `CHRIN` when the block commands are not answered. `docs/DESIGN.md`
  section 47; py65 tests; not on hardware. Firmware only (TDrive Config is in the TR menu); `kernal-tr.bin` is unchanged.

## v0.9.0.49

### Added
- **The banner's drive numbers with a TDrive KERNAL in the machine itself** (EPROM, MEGA65 core): `TDRIVE SD 8 USB 9` instead of the
  stock line. The menu prints the banner itself before the program loads, while its own handler answers IO1, so the firmware leaves
  the same two unit bytes it writes into a served image in four unused menu registers (`$DE3C-$DE3F`: tag `$D6 $64`, SD, USB), and
  clears them for a launch with another Special IO. `docs/DESIGN.md` section 46; py65 and host tests; not on hardware.

### Changed
- `tools/build.py`'s check of INITMS never ran (it looked for a segment the banner does not have); it runs now, along with a check of
  the stock ` 64K RAM SYSTEM  ` text at `$E49A`, which the stock line now prints from the ROM. **Rebuild `kernal-tr.bin`.**

## v0.9.0.48

### Added
- **A TDrive KERNAL in the machine itself**: an EPROM in the KERNAL socket, or a MEGA65 C64 core with `kernal-tr.bin` as its KERNAL,
  works with the regular firmware; no separate build. The firmware sees that the C64's own KERNAL is already this build's, serves
  nothing and answers the drives; a resident TDrive KERNAL of another revision gets its drives too, but no bus probe in the menu.
  `docs/DESIGN.md` section 45; py65, host and VICE tests; works on a MEGA65 (Boris Schneider-Johne); not on an EPROM yet.

### Changed
- The KERNAL touches the mailbox only while a TDrive Special IO answers (`$DE19` reads `$D6`). Without one (no TR, another Special
  IO, the TR menu's own handler) serial calls go to the real bus at once, instead of waiting a ~1 s time-out per call, and no longer
  write the IO1 registers at `$DE11`/`$DE15`, which under the TR menu are stored settings. **Rebuild `kernal-tr.bin`** for `/TDrive/kernal.bin`.
- With an unknown KERNAL (or a failed DMA read) the menu no longer runs its bus probe before the launch; it had nothing to give then.

## v0.9.0.47

### Added
- Card files and folders with names over 16 characters (or with characters the C64 cannot type) are listed under an alias with an
  up arrow, which `CD:`, `LOAD` and paths accept: `The-Pumpkins-Breadbin-of-Horror-side1.D64` shows as `THE-PU↑SIDE1.D64`. They used
  to be hidden. Two names with the same alias are both left out (rename one). Firmware only (`docs/DESIGN.md` section 44); host and
  glue tests; works on a real C64.

### Changed
- `trvdrive` get and the `/.tdrive` sidecar keep the case of an image path as it was given (`/GAME.D64`, was `/game.d64`).

## v0.9.0.46

### Added
- **Drive activity LED**: the TR+'s LED blinks (75 ms phases) while a TDrive unit services requests and gets its previous state back
  180 ms after the last one; commands handed back to a real drive on the bus do not count. Contributed by ziggystar12, the creator of
  Mean Hamster Engine, from his own TDrive build. Host tests (`tests/fw_host`); builds; works on a real C64 (`docs/DESIGN.md` section 43).

Firmware only: `kernal-tr.bin` is unchanged.

## v0.9.0.45

### Changed
- **SwiftLink sends a byte at once when nothing is in flight** (Nagle's rule ahead of the 2 ms / 20 ms timers), so programs that wait for
  an echo or reply (CCGMS text send, XMODEM ACKs) no longer pay 2 ms per exchange. The Tx buffer now takes its 256 bytes of RAM2 only
  while SwiftLink runs and is emptied when the connection changes. Matches the revised upstream PR #80; builds; works on a real C64.

### Upstream
- PR #80 merged into TeensyROM (`6518b966`); the patch now applies on that commit without its own copy of the SwiftLink fix. Same firmware.

## v0.9.0.44

### Changed
- **SHIFT+RUN/STOP loads from disk**: it types `LOAD"*",8,1` and `RUN` (stock: `LOAD` and `RUN`, from the tape, whose code the TDrive
  KERNAL reclaimed), so it starts the first file on the disk in device 8, loaded to the address in its file. The line shows on the screen
  as if typed. VICE on the five KERNAL ROMs the firmware patches; works on a real C64 (`docs/DESIGN.md` section 42).

Firmware 0.9.0.44 (the KERNAL patch it lays over the C64's ROM) **or** a rebuilt `kernal-tr.bin` for `/TDrive/kernal.bin`.

## v0.9.0.43

### Added
- **`VDCOPY` copies whole disks** (`D` in its new start menu): a `.d64` image onto a real floppy, a floppy into a new `.d64`, or between
  any two units, all 683 sectors through the drives' own block commands (`U1`, `B-P`, `U2`). Mounts a source image by path, makes the
  destination image with `N:`, or formats a real destination first with the source's disk name and ID. A sector map shows the progress
  and read errors (counted; the sector is written as read). For running disks whose loaders need their own drive code from a real 1541.
  Host tests (py65 against the drive code) and VICE with a true-drive 1541; not on hardware (`docs/DESIGN.md` section 40).

### Changed
- `VDCOPY` takes the TeensyROM menu's colours (as TDrive Config does), starts with a menu (`F` files, `D` disk, `Q` quit; RETURN at the
  file selection goes back to it) and keeps its tables at `$2800-$3FFF`.
- **No KERNAL file to build or select any more.** The TDrive Special IOs no longer use the `<Shift-K>` KERNAL setting (it stays the plain
  "Kernal Replace" Special IO's). At each launch the firmware reads the C64's own KERNAL ROM by DMA and patches it in memory, when it is one
  the patch has been tested on: 901227-03, 901227-02, 251104-04 (SX-64), 325179-01 and 325182-01 (a C128's C64 mode). A
  `/TDrive/kernal.bin` on the SD card (a `kernal-tr.bin` built on a PC, for any other ROM) is used instead whenever it exists. With an unknown
  ROM and no such file the drives stay off (the serial console says why). `docs/DESIGN.md` section 40.
- **`SYS64738` returns to the TR menu** while a TDrive Special IO runs (so does any program that jumps to the RESET vector), writing back what
  is not saved yet. Two new read-only mailbox registers, `$DE19/$DE1A` (`$D6 $64`), let the KERNAL tell this from the reset of a launch.
  Tape transfers with PLAY pressed now restart the machine instead of crashing (their code space holds the new routine).

Host tests (py65, firmware glue against the 901227-03 ROM), VICE (`basic`, and the five ROMs with `make test-variants`); works on a real C64 (`SYS64738` on a C128 not checked).
Firmware 0.9.0.43 **and a new KERNAL**: built in by the firmware, or rebuild `kernal-tr.bin` for `/TDrive/kernal.bin`.

## v0.9.0.42

### Fixed
- Directory listings (and other reads from the virtual drives) came through with lost or wrong bytes on a C64 since 0.9.0.37. Upstream's
  C128 HIRAM sense (TeensyROM PR 78) put a test in front of every IO1/IO2 answer that made the bus handler save registers on each cycle,
  and the answers came late. Rebased on upstream `136baa83`, which picks the C64 or C128 check once per launch. Firmware only; the KERNAL
  image is unchanged.

## v0.9.0.41

### Changed
- The Ethernet loop poll (Kernal Replace with Ethernet initialized: `fnet_poll()` from `loop()` instead of the 1 ms PIT interrupt) is now
  carried as upstream [TeensyROM PR 85](https://github.com/SensoriumEmbedded/TeensyROM/pull/85), byte for byte (`firmware/kernal-fnet-poll.patch`,
  applied first by `tools/make_tr_patch.sh`); `kernalreplace-fixes.patch` keeps only `KernalFast` and the `LATE_ISR_TRACE` debug trace. The TDrive
  Special IOs join the poll list, and the AT-command PIT unmask also builds under `Fab04_TDrive`. Plain SwiftLink on the stock KERNAL no
  longer switches to the loop poll, as in the PR (it was never measured). Firmware builds for TR+ and TR; not on hardware.

## v0.9.0.40

### Changed
- `TDrive Config` takes the TR menu's colour theme and look: a reverse banner, keys in reverse in the option colour with their meaning in
  the sources colour, paths in the name colour, messages in the time colour. The colours come as a third `!STATE` line (the seven colour
  references as hex digits, which the Teensy keeps after handing over to the TDrive handler); without it, the menu's defaults. Host tests
  (py65, firmware glue); not on hardware.

## v0.9.0.39

### Added
- **Deleting image files on the card:** with nothing mounted, `S:NAME.D64` (also `.D71` / `.D81`, a comma list, a folder path or a CMD
  path) deletes image files. Exact names only (`33` for a pattern), images only (`64`), no such name `34`; a file with the FAT read-only
  attribute stays (`26`). Answers `01,FILES SCRATCHED,nn` as on a disk (`docs/DESIGN.md` section 39). `L:` for card images is not
  possible (SdFat 2.1.2 cannot set the attribute). VDSUITE gets section 8 (clean-up) and 186 checks. Unit, glue and VICE tests; not on hardware.

## v0.9.0.38

### Changed
- The TDrive menu remap in `IOHandlers.ino` is now a macro defined before `IOHandlerSelectInit()` instead of a case inserted above
  upstream's menu case, so the patch also applies on top of TeensyROM PR 81 (which rewrites that line and adds a GEOS case first);
  the TDrive+SwiftLink remap leaves GEOS's handlers alone. No change in behaviour. Not on hardware.

## v0.9.0.37

### Changed
- Rebased on upstream TeensyROM `fa509421`, which includes [PR 78](https://github.com/SensoriumEmbedded/TeensyROM/pull/78): Kernal Replace
  senses HIRAM by DMA on a C128, and its early return when HIRAM is known to be RAM replaces the hunk `kernalreplace-fixes.patch` carried.
  After the menu's bus probe the DMA sense state is reset when `KernalCheck` is hooked back in. The patch applies on upstream main and on
  open PRs 79, 82 and 83. TDrive has not been run on a C128. This build and the next four corrupted directory listings on a C64
  (late bus answers; fixed in 0.9.0.42).

## v0.9.0.36

### Changed
- The power-on banner shows the virtual drives' device numbers on the second line, as wide as the stock one:
  `64K RAM  38911 FREE  TDRIVE SD 8 USB 9` (`SD10 USB11`, `NOSD` / `NOUSB` for a missing card or stick; the stock line without the TDrive firmware). The top line is the stock `COMMODORE 64 BASIC V2` again (the
  `TRTDRIVE` bring-up text moved to `bringup/banner.s`, still built as `kernal-banner.bin`). The firmware writes each unit's number (fixed, or what the menu's
  bus probe gave), or "absent", into the KERNAL copy it serves before the C64 starts; a KERNAL launched without the menu probe probes
  the real bus itself at power-on for automatic units, as the first disk access will (`docs/DESIGN.md` section 38). Firmware 0.9.0.36 and **a rebuilt `kernal-tr.bin`** (either
  alone works, without the numbers). Host tests (py65 with a fake bus, firmware glue) and VICE with true-drive 1541s; not on hardware.

### Fixed
- A command or `OPEN` that succeeds now resets an error nobody had read, as a 1541 answers `00, OK` after any successful command: a stale
  `62` from a `LOAD` of a missing file came back after a `CD:/` that worked. Found by VDSUITE.

### Added
- **VDSUITE** (`tests/basic/vdsuite.bas`, on `vdtest.d64`): the hardware checklist as one BASIC menu program. It makes a scratch folder with a
  D64, a D71 and a D81, runs the SEQ, DOS, block and REL checks on each, bad sectors from an error table, plain files and `MD:` / `RD:`, and
  the CMD path syntax, and lists the checks that need a person. `make testdisk` also writes `vdbad.d64` and `vdplain.prg` for the card root.

Also checked on hardware (owner, 2026-10-30): the first-access bus scan adds no noticeable delay; single and double taps of the Alt button switch disks.

## v0.9.0.35

Works on hardware (owner, 2026-10-30).

### Added
- **Device numbers settled before the program starts.** The TR menu now probes the serial bus itself before every launch with a
  TDrive Special IO (any PRG start: menu, remote launch, hot keys, auto-launch, "Exit to BASIC"), with the C64's own KERNAL, so
  `PEEK(56854)` / `PEEK(56855)` (`$DE16/$DE17`) give the SD / USB numbers from the program's first instruction. Programs no longer need
  a bus access of their own first. The firmware holds the replacement KERNAL back during the probe; the KERNAL's own scan on the first
  disk access stays as the fallback (`docs/DESIGN.md` section 37). Both numbers fixed with `U0>`, or no card and no stick: no probe.
  The patch now changes the menu too (`MainMenu.asm`, routine in `firmware/tdrive_probe.asm`, `TeensyROMC64.h` rebuilt by
  `tools/make_tr_patch.sh` with the TR's own tool, so regenerating the patch needs ACME 0.97 and node).
- **Back to the TR menu from a program:** mailbox command 16 (`POKE 56848,16`) writes back what is unsaved and resets into the TR
  menu, as the menu button does. TDrive Config's `Q` uses it ("Exit to Menu"); without an answer it returns to BASIC as before.
- `TDrive Config` is in the TR menu's Utilities (Teensy memory), run with the user's default TDrive Special IO (its REU / SwiftLink
  kept).

### Changed
- `TDrive Config.prg` is now machine code (`util/vdconfig.s`, assembled by `make util`; no petcat needed) instead of BASIC: the same
  screen and keys, but reading the list, the directory listings of the browser and every redraw no longer crawl through BASIC string
  handling. The screen is in the lower-case character set: paths show as they are on the card, messages in mixed case. The list
  header and the start-up message say which Alt-button gesture switches that list (1 tap SD, 2 taps USB). It reads the device numbers
  the menu's probe left (before this firmware it made one bus access first).

Tests: unit and firmware glue host tests; `tests/test_vdconfig.py` runs the real PRG in py65; the menu's probe routine runs in VICE
with true-drive 1541s (`make test-menuprobe`, needs ACME). Not on a C64 yet: the probe through the real menu and Teensy, TDrive Config
on screen, the return to the menu.

## v0.9.0.34

### Fixed
- SwiftLink transmit could hang the whole firmware: NativeEthernet's `client.write()` waits for send-buffer space, and with the
  Ethernet stack polled from `loop()` (0.9.0.14) a full buffer stopped `loop()` for good (an 8 KB HTTP POST stalled after a lost
  segment). Bytes now go into a 256-byte buffer, sent after a 2 ms pause, every 20 ms or when full, never more than
  `availableForWrite()`; while it is full the ACIA's transmitter stays "not empty" (`firmware/swiftlink-tx-fix.patch`, meant
  for upstream). Works on hardware (owner): the stalled uploads complete.

## v0.9.0.33

### Added
- CMD HD / sd2iec path syntax in names, listings and `CD`/`MD`/`RD`/`N`: a path before the colon, `//` = card root, a single `/` =
  current folder (`LOAD"//GAMES/G.D64/:START"`, `LOAD"$//GAMES/:*"`, `CD//GAMES`, `CD/SUB/:INNER`, `CD0//:GAMES`,
  `MD//GAMES/:NEW`, `N//GAMES/:NEW.D64,ID`; `docs/DESIGN.md` section 36). `MD`/`RD` with a path leave the current folder as it was.
  Unit tests; not in VICE or on hardware.

### Changed
- **`CD/NAME` (no colon) is now relative**, as on a CMD drive; before it started at the card root. `CD:/NAME`, `CD//NAME` and
  `LOAD"$/GAMES/..."` still start at the root. `CD/` alone is now the current folder (nothing happens) instead of the root.

## v0.9.0.32

### Added
- Bad sectors from the image's error table: a `.d64` / `.d71` / `.d81` with the trailing error-info bytes (175,531 / 197,376 /
  351,062 / 822,400 bytes) now fails reads of the sectors it marks bad, as a real drive does, so copy protection that reads a bad
  sector with `U1` and checks the error channel works. Each byte maps to the DOS error (`2`..`6`, `9`, `11`, `15` = `20`..`24`, `27`,
  `29`, `74`); the error channel shows it with the bad sector's track and sector (`23,READ ERROR,17,00`). A `U1` of a bad sector still
  fills the buffer with the image's data, as VICE does. A `LOAD` or `GET#` stops at the bad sector (fast `LOAD`: `ST` = `$42`), and a bad
  directory or BAM sector cuts the listing or fails the write. The write errors in the table (`25`, `26`, `28`) are not emulated, and
  writing to a bad sector does not repair it. The firmware keeps the table in RAM2 (683 to 3,200 bytes) only when it marks a sector bad
  (`docs/DESIGN.md` section 35). Unit and firmware glue host tests; not in VICE or on hardware.

## v0.9.0.31

### Added
- Special IO **TDrive+REU**: the virtual drive and the full **512 KB** REU together (TDrive+Swift+REU only has room for 128 KB;
  `docs/DESIGN.md` section 34). With any TDrive Special IO as the default, menu programs paired with the REU now start with it
  instead of the plain REU (or the 128 KB one of TDrive+Swift+REU), so they keep the drive. Host tests and firmware build; not on hardware.

### Changed
- The Special IO list is TDrive, TDrive+SwiftLink, TDrive+Swift+REU, TDrive+REU, Kernal Replace, Debug:
  **if your stored default Special IO was Kernal Replace, choose it again in Settings.**

## v0.9.0.30

### Changed
- The TeensyROM patch is rebased onto upstream `5728ddc9` (196 commits, mostly GEOS: GeoRAM Special IO, RAM bank refactor,
  USB mouse, TR block I/O). Only a context line moved in `firmware/kernalreplace-fixes.patch` (`DMAWaitAssertReady` in `ISRs.c`);
  the patch still applies with the open upstream PRs (#60, #62, #63) merged. GeoRAM sits after Debug in the Special IO list, so
  stored TDrive defaults keep their index. Firmware build only; not run on hardware.

## v0.9.0.29

### Added
- `LOAD`, `SAVE` and `VERIFY` without a device number use device 8, as on the SX-64 (the stock default, tape, only hung at
  PRESS PLAY ON TAPE since its code space is reused; `docs/DESIGN.md` section 33). `OPEN` keeps its own default. KERNAL only:
  **rebuild and re-copy `kernal-tr.bin`**. Tested in VICE; not on hardware.
- The README's Installing section publishes the SHA-256 of the stock ROM, of `kernal-tr.bin` built from this revision and of the
  last image run on a real C64, so you can check that you built the tested image. `make test-hash` (part of `make test` and CI) checks the row.

### Changed
- The TeensyROM patch is rebased onto upstream `57a9d76` and placed so it also applies with the open upstream PRs merged
  (#39, #61-#70). The Special IO list order is now TDrive, TDrive+SwiftLink, TDrive+Swift+REU, Kernal Replace, Debug:
  **if your stored default Special IO was Kernal Replace, it now selects a TDrive entry; choose it again in Settings.**
  Firmware build only; not run on hardware.

## v0.9.0.28

### Added
- Direct sector access (firmware 0.9.0.16, `docs/DESIGN.md` section 21): `OPEN n,d,n,"#"` buffer channels, `U1`/`UA` and `U2`/`UB`
  (`B-R`/`B-W` as aliases), `B-P`, `B-A` / `B-F`; D64, D71 and D81. Unit tests and `BLKTEST` in VICE; not on hardware.
- "TDrive+Swift+REU" Special IO: the virtual drive, SwiftLink and a 128 KB REU at the same time (firmware 0.9.0.28, `docs/DESIGN.md` section 32). With it as the default Special IO, menu programs paired with SwiftLink or the REU get it. Host tests, VICE, a firmware build, and works on a real C64.

- `MD:NAME` / `RD:NAME` make and remove (empty) folders on the card when nothing is mounted (CMD syntax; firmware 0.9.0.26, `docs/DESIGN.md` section 31). With an image mounted they answer 31 (no D81 partitions). Unit and glue host tests, not on hardware.
- Plain files on the card: with nothing mounted, `LOAD"GAME.PRG",8` (also `"GAME"`, `"GA*"`, `"DIR/GAME.PRG"`) loads the file itself; reading only (firmware 0.9.0.25, `docs/DESIGN.md` section 30). Unit and glue host tests, not on hardware.
- `N:NAME.D64,ID` (or `.D71` / `.D81`) with nothing mounted creates a new blank image in the current folder (or `N:/DIR/NAME.D64`), mounts it and formats it; an existing file is never replaced (firmware 0.9.0.24, `docs/DESIGN.md` section 29). Unit and glue host tests; works on a real C64. Still to check: the time a D81 takes on a USB stick against the KERNAL mailbox wait.
- `L:name` toggles the lock flag of matching files, `W-1` / `W-0` turn write protection of the mounted image on / off (CMD drive syntax; firmware 0.9.0.23, `docs/DESIGN.md` section 28). Unit tests only, not in VICE or on hardware.
- `V` (validate) rebuilds the BAM from the files, REL side sectors included, and deletes unclosed files; it used to do nothing (firmware 0.9.0.22, `docs/DESIGN.md` section 27). Byte-identical to `c1541 -validate` in the unit tests; not in VICE or on hardware.
- Append mode: `OPEN n,d,n,"NAME,A"` (or `"NAME,S,A"`) adds to the end of an existing file; a disk full puts the file back as it was (firmware 0.9.0.21, `docs/DESIGN.md` section 26). Unit tests only, not in VICE or on hardware.
- REL (relative) files: `OPEN n,d,n,"NAME,L,"+CHR$(len)`, `P` positioning, one record per `PRINT#`, reads up to the last non-zero byte; D64/D71 up to 720 blocks, D81 with super side sectors; `C` and `S` handle them (firmware 0.9.0.20, `docs/DESIGN.md` section 25). Unit tests only, not in VICE or on hardware.
- `C:new=old[,old2...]` copies a file on the mounted image, or joins up to 8 files into one (firmware 0.9.0.19, `docs/DESIGN.md` section 24). A failed copy leaves the disk unchanged. Unit tests only, not in VICE or on hardware.
- `TDrive Config.prg` (`util/vdconfig.bas`, built by `make util`; firmware 0.9.0.18, `docs/DESIGN.md` section 23): a text-screen BASIC utility to
  add / edit / delete / reorder the entries of `/tdrive-config.txt` for the SD and USB drives, show what each drive has mounted, and mount
  any image (from the list, or by browsing the card). New channel names `"!CONFIG"` (read, `,W` write) and `"!STATE"` give a C64 program the
  list file and the mounted image path (`vd_host_t` hooks `hf_*`). Tested in a small BASIC interpreter model on the host
  (`tests/test_vdconfig.py`), not on a C64 yet.
- Alt-button disk switching (firmware 0.9.0.17, `docs/DESIGN.md` section 22). With the TR's Alt button setting on "None", one tap
  mounts the next image listed in `/tdrive-config.txt` on the SD card, two taps within 1 s the next one from the same file on
  the USB stick (`/path/IMAGE.D64, colour, flashes` per line; missing images are skipped, nothing mounted = first entry), and
  the border flashes the entry's colour that many times (250 ms on, 750 ms off); a missing card or stick, a missing or empty
  list or nothing usable flashes red for 2 s. Needs the new KERNAL image (`irq_border` in `patches/tdrive.s`, new `BORDER`
  mailbox register `$DE18`) together with the new firmware; an old KERNAL image only lacks the flash.
- `VDCOPY` (`util/`, `make util`, also on `vdtest.d64`): copies files in 2 KB chunks between any two units (real drive, SD, USB;
  either direction). Directory list, `A` / `1,3,5-8` selection, optional replace; RUN/STOP aborts cleanly and removes the partial file.
  First a BASIC program with a machine-code copy loop (worked on a real C64: tdrive to tdrive and tdrive to a 1541), now all machine code
  (tested in VICE with a true-drive 1541 in every direction; not yet on hardware).
- `make test` runs on GitHub Actions for every push and pull request, and in cloud sessions with VICE's own ROMs (`tools/cloud_setup.sh`).

### Changed
- The Ethernet stack is polled from the main loop from `PreStart` on (firmware 0.9.0.15), not only once the handler runs: the late
  interrupts in the first 0.4 s after a launch had crashed *Quest for the King*.
- The KERNAL's IO2 window is now 128 bytes at `$DF80` (was 256 at `$DF00`), so the REU's registers fit beside it; fast LOAD / SAVE move 128-byte blocks, and names of 128 characters or more open through the byte-level path. **Rebuild `kernal-tr.bin` together with firmware 0.9.0.28**: an older image does not match.

### Fixed
- With an image mounted, a `/` inside a file name is literal (a legal CBM name such as `A/B`); only a leading `/`, a component
  with an image suffix or `..` makes it a path (firmware 0.9.0.27). Before, `OPEN"A/B"` tried to enter a folder `A` and failed.
- Real IEC drives never received UNTALK: the UNLSN hook at `$EDFE` overwrote the operand of the `BIT` that stock UNTLK
  falls through, so the drive kept talking and later byte reads (`GET#`, `INPUT#`) were garbled. `hk_untlk` now spells out
  the whole routine. KERNAL image only; rebuild `kernal-tr.bin`; `firmware/REV` stays 14.
- Real IEC drives (e.g. a 1541-II as device 9): every byte read through the ACPTR hook ran `LDA $20 / STA $EE` instead of
  the stock `STA $A5`, because the hook jumped into the operand byte (`$EE17`) rather than the instruction (`$EE16`).
  `$EE` is in the screen line-link table, so `LOAD"$",9` left earlier screen lines shifted/indented, and the clock-line
  setup (`JSR $EE85`) was skipped. KERNAL image only (`patches/tdrive.s`); no firmware change, so `firmware/REV` stays 14.

## v0.9.0.14
- First public version
