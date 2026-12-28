# TeensyROM+ integration: how it works

Implementation notes for the firmware side. Installing and using the result is described in the [top-level README](../README.md).
The firmware is the `tdrive` branch of [wesbiggs/TeensyROM](https://github.com/wesbiggs/TeensyROM/tree/tdrive); `UPSTREAM` names the commit this
repository tests and releases. Over upstream TeensyROM the branch adds `Fab04_TDrive` (enabled next to `Fab04_KernalReplace` in
`Common_Defs.h`), `TDrive_Agent` and `TDrive_Any` (both boards; the agent, below), TDrive as a service of the "Multi IO" Special IO
(`IOServices.h`, `IOH_MultiIO.c`: its KERNAL on a TR+ C64, the agent otherwise; since 0.9.0.86 TDrive has no Special IO of its own), the library under
`MinimalBoot/Common/tdrive/` (with `td_kpatch.h`, the KERNAL patches as a table from this repository's `tools/build.py --table`, and `td_agent.h`, the agent from
`tools/build_agent.py`, both written into a checkout by `make tr-headers`; the D64/D71/D81 engine is the tree's own `Source/Teensy/DiskImage`, which `IOH_TDrive.c` includes through `DiskImage.h`), and
edits to upstream files: `KERNALPreStart()` and `InitHndlr_KERNALReplace_PreStart()` so Multi IO with TDrive KERNAL serves its own KERNAL image
(and the agent runs its PreStart), the remote commands and the `trls` exception in `SerUSBIO.ino`, the EEPROM bytes `eepAdTDriveSD` / `eepAdTDriveUSB`, the
menu's launch-time bus probe (`MainMenu.asm`), the agent's INSTALL call in the menu's PRG loader and the C128 boot ROM, TDrive Config in the
menu's Utilities (`tdconfig.prg.h`, built by the tree's own `tools/build-c64.mjs` from `Source/C64/TDriveConfig/tdconfig.asm`), and Multi IO's remap of a
menu program's set (`MultiIO_Remap()`). The TR's own commits list every edit.

## The KERNAL image
`KERNALPreStart()` sets `KernalImageSource` (new in `IOH_KernalReplace.c`) to `TD_KernalImage` when Multi IO runs TDrive KERNAL and to NULL for Kernal
Replace; `InitHndlr_KERNALReplace_PreStart()` then fills `KernalBin` from that function instead of the `<Shift-K>` file. `TD_KernalImage`
(`IOH_TDrive.c`) takes `/TDrive/kernal.bin` from the SD card when it is there (8192 bytes, as it is), else reads `$E000-$FFFF` by DMA, checks
the CRC-32 against `TD_KnownKernals` and lays `TD_KernalPatch` over it; anything else serves nothing (the C64's own KERNAL, drives off).
An image that already holds every run of `TD_KernalPatch` (`TD_KernalPatchPresent`: this build's KERNAL in an EPROM or a MEGA65 core) also
serves nothing, but its drives work: the mailbox is live whatever is served. Only a served image or that one gets the menu's bus probe
(`tdNoMenuProbe`); docs/DESIGN.md section 45.
When TDrive KERNAL runs, the KERNAL's cold start (`SYS64738`) sends `VIO_MENU` after reading Multi IO's descriptor `$DF38/$DF39` (`TR`;
the ID registers `$DE19/$DE1A`, `$D6 $64`, until 0.9.0.83). `docs/DESIGN.md` sections 40 and 73.

## Under Multi IO (0.9.0.86)
TDrive is a service of the "Multi IO" Special IO, beside SwiftLink, MIDI, the REU, the USB mouse and the rest (the tree's `IOServices.h` has
the IO map). IO1 `$DE0A-$DE11` is the KERNAL build's mailbox, `$DE0A-$DEFF` the agent's code; IO2 `$DF38-$DF3D` the descriptor, `$DF40-$DF47` the
agent's mailbox, `$DF80-$DFFF` the window. The REU keeps `$DF00-$DF0A` and answers its registers first. Multi IO's settings page holds TDrive
KERNAL's DMA (key `d`, `Cfg1` bit `$40`, Off by default): Off, every LOAD part, SAVE and VERIFY goes through the window; the agent always has
its DMA hook. The combined Special IOs TDrive+SwiftLink, TDrive+REU and TDrive+Swift+REU (`IOH_TDriveSwift.c`, `IOH_TDriveREU.c`,
`IOH_TDriveSwiftREU.c`, `TDriveSwift_Remap()`; docs/DESIGN.md sections 32 and 34) went with 0.9.0.86: Multi IO runs those services together.
`tests/fw_host` stands in for Multi IO (the tree's `npm test` tests it) and checks TDrive's part: which running set is a TDrive handler, the
descriptor read through TDrive's IO2 handler, the DMA setting and the C128 launch's switch to the agent.

## The agent: "TDrive" on the plain TeensyROM, "TDrive Agent" on the TR+
`IOH_TDriveAgent.c` (gate `TDrive_Agent`, both boards) needs no Kernal Replace. The C64 keeps its own KERNAL; its RAM vectors point into a
246-byte 6502 agent (`vector/tdagent.s`, `tdrive/td_agent.h`) served from a RAM1 page at IO1 `$DE0A-$DEFF` (`$DE08` until 0.9.0.83). The page keeps the agent's own
writes and is refreshed at init. The mailbox registers are at IO2 `$DF40-$DF47` (`$DF00-$DF0A` until 0.9.0.83) and the window at `$DF80`. The vector engine
(`tdrive/tdrive_vec.c`, `vvec_poll`) answers it, on the same drive and SD/USB glue as the KERNAL handlers (`IOH_TDrive.c`: shared parts under
`TDrive_Any`, KERNAL parts under `Fab04_TDrive`).

- `KERNALPreStart()` calls `TDrive_AgentPreStart()` first, which runs the drive's PreStart and skips the KERNAL load.
- The menu's PRG loader calls the agent's INSTALL entry (`$DE16`) once the program is in memory, when Multi IO's descriptor says the agent runs
  (`TR` at `$DF38`, `Mask1` and `Cfg1` both with `$20`).
- After a reset, `SYS 56854` hooks the vectors again.
- **C128 in 128 mode** (0.9.0.62, VICE only): upstream's `LaunchC128BasicPrg()` (`C128Prg.ino`) calls `TDrive_C128Launch()`, which with TDrive
  in the default's Multi IO set sets the agent for that launch (`MultiIOLaunchCfg`) and runs the drive's PreStart; the C128 boot ROM's loader
  (`C128PrgBoot.asm`) calls INSTALL before it types RUN. The engine tells the C128's KERNAL from the C64's at INSTALL (`$FFD5`).
  Since 0.9.0.63 Exit to C128 BASIC goes through the boot ROM too when `TDrive_C128Launch()` chose the agent (no RUN typed for it).
  Since 0.9.0.65 that INSTALL also writes the drives into BASIC 7's start-up message (` ALL RIGHTS RESERVED  TDRIVE SD 8 USB 9`), after the bus scan.
- **Alt button under the agent** (TR+, 0.9.0.63): `InitHndlr_TDriveAgent()` wires disk switching; the border flash is `TD_BorderDMA()`
  (in `IOH_TDrive.c`, shared with the KERNAL handlers), one `HoldC64()` per step, `$D020` written only when `$D020-$D03F` read as the VIC
  (0.9.0.66-0.9.0.69: no flash under the agent; `docs/DESIGN.md` 60).

`docs/DESIGN.md` sections 52-57.

## Device numbers
`pin[]` (user, two EEPROM bytes, `eepAdTDriveSD` / `eepAdTDriveUSB`; 0 or an invalid value = automatic) and `dev[]` (current, 0 = none). Build-time defaults of the
automatic numbers are `TD_DEV0`/`TD_DEV1` in `tdrive/td_cfg.h`; `tdrive_set_devices()` is the C API. The EEPROM bytes are upstream's
4245 and 4246 (4235 and 4236 until 0.9.0.83; those belong to MPE.TRH now). A settings reset zeroes them, and 0/0xFF/garbage all mean automatic.

## Remote control
`TDrive_RemoteStatus` / `TDrive_RemoteSet` in `IOH_TDrive.c` implement commands `0x64E3` / `0x64E4` on the TeensyROM remote-control port; the dispatcher is
`TDriveRemoteCommand()` in `SerUSBIO.ino`. Framing and details are in `docs/DESIGN.md` section 20.
The Alt button disk switching (`SpecialBtn_TDrive`, `TD_SwitchNext`, `/tdrive-config.txt`, the border flash by DMA, `TD_BorderDMA`, and the step trace `TD_Trace*`) is in the same file; see `docs/DESIGN.md` sections 22, 58 and 60.

## What changed in the KERNAL (`patches/tdrive.s`)
* The 8 serial entry points (`LISTEN TALK SECOND TKSA CIOUT ACPTR UNLSN UNTLK`) `JMP` into stubs that ask the mailbox
  whether the transaction is for one of the virtual drives; "not mine" replays the displaced instructions into the stock routine.
* `LOAD` (`$F4C8`) and `SAVE` (`$F605`) get block-transfer fast paths (any device is offered to the Teensy first; ~one extra mailbox round trip when the device is a real drive):
  128-byte window blocks, or with the `-DMA` firmware parts of up to 2 KB that the Teensy writes into / reads from RAM by DMA (`VIO_FLOAD_DMA`, `VIO_FSAVE_DMA`;
  docs/DESIGN.md 49, 51). `VERIFY` is compared by the Teensy (`VIO_FVERIFY_OPEN`) when the firmware can read RAM by DMA and the whole file lies in
  `$0200-$CFFF`, else it takes the stock path through the hooked serial routines.
* The first LISTEN / TALK / LOAD / SAVE of a run may be answered with the token `$3C`: `vcall` then runs the bus scan (`bus_scan`, ~100 bytes) and repeats the command.
  Since 0.9.0.35 the TR menu probes the bus before the launch (`TDriveProbe` in `MainMenu.asm`, docs/DESIGN.md 37), so this is only the fallback.
* The mailbox answer is a token (`$5A` / `$A5`); a bad or missing answer in the middle of a transfer aborts it with an error. Before any mailbox write `vcall` checks Multi IO's descriptor `$DF38` for `T` (`td_here`, 4 tries; the ID register `$DE19` until 0.9.0.83); without a TDrive handler every call goes to the stock IEC code at once and nothing is written to IO1/IO2, so the image is harmless in a ROM socket, with another Special IO and under the TR menu (since 0.9.0.48; before, a ~1 s time-out per call). A handler that does not answer still falls back after the ~1 s time-out.
* Smaller hooks: the cold start
  (`$FCE2`: `SYS64738` back to the TR menu), SHIFT+RUN/STOP (`$E5EE`: types `LOAD"*",8,1` and `RUN`), device 8 as the default for `LOAD`/`SAVE`/`VERIFY`
  (`$E1DA`), and the drive numbers in the power-on banner (`patches/tdbanner.s`, INITMS at `$E42D`/`$E43D`).
* Space comes from the cassette code: `$F8E2-$FB8D` (the serial hooks and fast paths), `$F875-$F8CF` (`rst_hook`, `shift_run`) and `$FB97-$FCD0`
  (the banner): **tape I/O (device 1) no longer works.**


Build with `-DTD_TRACE` for a per-command serial trace; it is off by default because the printing makes the bus handler answer late.

The KERNAL image is served from upstream's DTCM `KernalBin` (TeensyROM PR 101). The `LATE_ISR_TRACE` late-interrupt counters and `KERNAL_NO_DTCM` went with `kernalreplace-fixes.patch` in 0.9.0.72 (docs/DESIGN.md 61); teensyrom-snoop's late-interrupt counter measures the same.

## What is and isn't verified
Host (`make test`): the D64 / D71 / D81 engine against `c1541` (contents, BAM equality with `c1541 -validate`, formats), the bus scan in VICE with
true-drive 1541s at 8 and 10 (the SD drive lands on 9, the USB drive on 11), the register-level engine, the 6502 patches in VICE (via a RAM mailbox +
monitor-driven mock), and `IOH_TDrive.c` compiled as C++ with `-Wall -Wextra -Werror` against host stubs of the Teensy/TeensyROM API, driving real
files through the IO1/IO2 entry points.

Hardware (real C64, TR+, SD and USB): the core drive path, device numbers (`U0>`, EEPROM) and the automatic numbers with a real 1541 on the bus,
paths, `.d64` / `.d71` / `.d81` images (TDSUITE), auto-mount and remembered mounts, TDrive+SwiftLink (the combined Special IO before 0.9.0.86), remote get/set, `trls` and image swap while a
program runs, the Alt button. The status list, with what is not on hardware yet, is in `CLAUDE.md`.

**Not yet checked on hardware** (among others): `STATUS` compared with a real drive, IRQ/STOP-key interplay during loads, DMA SAVE and VERIFY, the
agent (plain TR, TDrive Agent, C128 in 128 mode).
