# A DMA hold changes C64 RAM it never touches while the screen is on (draft report for TeensyROM)

Found with `HELDTEST`, a test written for the TDrive DMA LOAD, then run on **stock firmware 0.9.1** with **Special IO None**, a TR+ on a
**real C64, board 250425, PAL**. Nothing here depends on TDrive, Kernal Replace or any handler. One machine so far: the first thing we
need is other machines (the kit below).

## Summary
While the TR+ holds the CPU with /DMA (a remote `ReadC64Mem` / `WriteC64Mem`, a one-byte peek, the remote pause), bytes elsewhere in
C64 RAM change: one to three bits of the old contents flip, always in the same few cells. It happens only with the screen on. With the
screen blanked (`$D011` bit 4 clear, no badlines), the same holds leave RAM intact. Without any DMA, RAM stays intact too. Holds of 1 ms
and of 100 ms do about the same damage, so it is not the memory losing its contents during a long hold. A remote pause does far more
than a transfer. Over Ethernet and over USB serial alike, and not changed by any of four experimental firmware builds.

## Try it on your machine: the HELDTEST kit
`heldtest-kit.zip` (`make heldtest-kit` in teensyrom-tdrive: `build/heldtest-kit.zip`) holds `heldtest.prg`, the host script
`heldtest.py`, the `trlib.py` it uses (from teensyrom-rcp, Apache 2.0) and a README. Python 3.8+, nothing to install, stock firmware,
nothing changed on the TeensyROM. In short: launch `heldtest.prg` from the TR menu with Special IO None, answer **A** and **N** (screen on), then

```
python3 heldtest.py -H <TR address or serial device> --phases all --seconds 10
```

and once more with **Y** (screen blanked) as the control. About two minutes a run. The README asks for the board number, PAL/NTSC,
the TR+ PCB revision and the power supply with the output: a clean machine tells us as much as a failing one.

## How it was measured
`HELDTEST` (`tests/asm/heldtest.s`, a 2 KB PRG at `$0801`) fills `$1800-$CFFF` and `$E000-$FFFF` with an address-dependent pattern
and checks one page per loop from the CPU, ROMs banked out (`$01 = $35`, IRQs off in its mode A; mode B runs with the KERNAL and IRQs
and fails the same way). A changed byte is logged, counted per data bit and direction, and repaired. The host (`tools/heldtest.py`)
only ever DMAs to `$1200-$17FF`, which HELDTEST does not check. The C64 finds a change only when its sweep (3.4 s) reaches the page, so
every count below was read after 5.6 s without any DMA.

**Stock 0.9.1, Special IO None, screen on, 10 s of each op, then the quiet wait:**

| op (what one round does) | over TCP | over USB serial |
|---|---|---|
| none (HELDTEST alone) | 0 | 4 |
| read: `ReadC64Mem` 256 bytes | 69 | 239 |
| peek: 64 one-byte `ReadC64Mem`s | 44 | 452 |
| write: `WriteC64Mem` 256 bytes | 78 | 226 |
| verify: write, then read back (the data read back was always right) | 80 | 241 |
| pause: pause on, 50 ms, pause off | 661 | 657 |

Serial makes about 15 times as many rounds in 10 s; per hold it is lower than TCP, not zero. (The 4 in `none` are most likely the
script's own status reads between phases, which are holds too.)

**The same with HELDTEST's screen blanked:** 0 in every op.

**Pause only, 10 s each, by hold length (two runs):** 1 ms: 1304, 1337; 20 ms: 960, 717; 100 ms: 931, 990.

The CPU's own checks (a page of stores read back every loop, 16 pushes/pulls and a JSR chain with SP checked) never failed.

**A caution on comparing counts.** A count is "cells found changed when the sweep got there". Only a few dozen cells ever fail, and a
cell hit twice between two sweeps counts once, so the numbers saturate: differences of 30-50 % between runs, links or builds are within
what one setup gives from run to run (pause alone: 661 to 969). Zero against not zero is the reliable reading.

## The pattern
* **The old contents, slightly changed.** Never the host's data, never a random byte: `$4F` became `$5F`, `$C0` became `$D0`, `$34` became `$74`.
* **The same cells, run after run, op after op, build after build:** `$7101 $7181 $7304 $7384 $7501 $7581 $7704 $7784 $F101 $F304 $F384
  $F501 $F704 $F784` turn up everywhere. **All 192 distinct addresses logged over seven runs have A12 = A13 = 1** (pages
  `$70-$77 $7F $B7 $F0-$F7 $FF`), though HELDTEST checks `$1800-$CFFF` and `$E000-$FFFF`. Transfers hit low bytes `$01-$06`/`$81-$86`
  most; pauses spread wider (`$77A1-$77CC`, `$F789-$F7CC`, `$FF0C`, `$FF8C`).
* **Some data bits much more than others** (stock over TCP, 932 errors, every bit counted; every run since looks the same):

  | | D7 | D6 | D5 | D4 | D3 | D2 | D1 | D0 |
  |---|---|---|---|---|---|---|---|---|
  | 0 -> 1 | 142 | 231 | 42 | 250 | 0 | 191 | 6 | 110 |
  | 1 -> 0 | 150 | 187 | 0 | 160 | 0 | 197 | 4 | 114 |

  D3 almost never, D1 rarely, D5 only from 0 to 1, in every run.

## What it is not
* **Not a snoop or a handler.** Special IO None: `fBusSnoop` is NULL.
* **Not DMA data landing at a wrong address.** The changed bytes hold their old contents with a bit or two flipped.
* **Not the memory losing its contents during a long hold.** 1 ms holds do as much as 100 ms holds.
* **Not the C64 by itself.** HELDTEST alone, screen on, is clean; so is every op with the screen blanked.
* **Not TCP, and not the Ethernet interrupt.** USB serial does it too, and so does 0.9.1.904 (below), which masks `IRQ_ENET` and `IRQ_PIT`
  around every DMA start, transfer and release.
* **Not where the hold starts or ends against BA.** 0.9.1.901-903 (below).

## What we tried
Experimental builds on `Release_v0.9.1`, one change each (local branches `exp/dma-ba-high` and `exp/dma-quiet-net`, not pushed):

| build | change | result (TCP; read / write / pause) |
|---|---|---|
| stock 0.9.1 | | 69 / 78 / 661 |
| 0.9.1.901 | `isrPHI2` never starts a hold on a BA-low cycle (skips them; the read-after-write and timeout rules unchanged) | 87 / 93 / 678 |
| 0.9.1.902 | 901, and the release (`DMA_S_StartDisable`) only on a cycle with BA high | 79 / 81 / 925 |
| 0.9.1.903 | the release only with BA high, the start as stock | 49 / 52 / 969 |
| 0.9.1.904 | stock, with `IRQ_ENET`/`IRQ_PIT` masked around `PerformDMA`, `HoldC64`, `CloseDMA`; the remote pause through `HoldC64`/`CloseDMA` | 59 / 53 / 809 (serial: 233 / 219 / 674) |

None changes the picture (see the caution on counts).

## Why the existing DMA tests did not catch it
They test a different thing, and they test it well: whether a DMA transfer itself lands.
* `TestDMAPage`, `TestDMAPattern` and the serial `z` sweep (`StatusFunctions.c`) write a page and read **that page** back by DMA,
  right away. The damage here is in bytes the DMA never addresses. A test can only see it if it watches the rest of memory.
* The damage shows up later. A changed byte is noticed only when someone reads it: the CPU, seconds later, in a program that happens
  to use it.
* It is a few dozen bytes per ten seconds of continuous DMA, out of 64 KB, in a handful of cells, and none with the screen blanked. In
  normal use (an occasional remote write, a peek with `trmon`, a pause) that is now and then a flipped bit somewhere: a program that
  crashes once in a while, with nothing pointing at the DMA.
* It may depend on the board. Our earlier whole-memory DMA test (DMATEST: 28 KB written by `WriteC64Mem` per round and every byte
  checked from the CPU, under the ROMs too, 250 rounds, screen on) was clean on a C128 in C64 mode, where all of our earlier DMA testing
  happened. This C64 (250425) is the first we have tested this way. Which machines were the upstream DMA tests run on?

## Next steps
1. **Other machines (anyone, with the kit).** Above all: another C64 board revision (250407, 250466, 250469), a C64C, a C128 in C64 mode,
   NTSC. Then, to split the TR+ from the C64: a second TR+ on this C64, and this TR+ on another C64.
2. **A scope or logic analyser around one hold.** The kit can make the holds rare and regular, one pause every half second:
   `heldtest.py -H <TR> --op pause --hold 1 --pace 0.5 --seconds 120` (a pause does the most damage per hold). Trigger on /DMA falling,
   then separately on /DMA rising, a few dozen cycles either side. Signals: PHI2, BA, AEC, /DMA, the CPU's RDY, R/W (at the CPU and at the
   DRAMs' /WE), /RAS, /CAS, the DRAM address MA0-MA7, D4 or D6 (the bits that flip most), and the TR's data-buffer direction and enable.
   The questions, in order:
   * Is /WE ever low during a held cycle, or in the cycle where the hold begins or ends? A write with nobody driving the data bus would
     leave exactly "the old byte with a bit or two changed", and the pause, which transfers nothing, is the worst case.
   * Who drives the address bus and R/W in the phi2 half of a held cycle with no transfer (a pause, or the cycles around a transfer)?
     The CPU is off the bus there; is anything on it while the DRAMs get /RAS and /CAS?
   * What is on the data bus in those cycles? With `Fab04_DataBufAlwaysEnabled` the ISR sets the buffer's direction from R/W on every
     cycle; with R/W undriven, which way does it point?
   * Where do the /DMA edges fall against PHI2, BA and AEC when they land inside a badline (the only time anything goes wrong)?
   * Map the failing addresses (all with A12 = A13 = 1) to DRAM chips, rows and columns on the 250425: one column range, one chip, or
     one row group?
3. **Firmware brackets, no scope needed**, each one build:
   * During a hold with no transfer (the pause), have the TR drive a harmless read every held cycle (R/W high, a fixed address such as
     `$1200`) instead of leaving the bus to float. If the pause damage goes away, the floating bus during holds is the cause.
   * Move the /DMA assert and release within the cycle (`nS_DMAAssert`, and the release `StartDisable` makes without it: the source says
     "Have seen corruption with this in place" there) and see whether the damage moves.
4. **A per-hold count for comparing builds** (to add to `heldtest.py`): one hold, then one full sweep with no DMA, and whether anything
   changed. Repeated, that gives the chance that one hold damages RAM, which does not saturate like the counts above, and it gives a scope
   one hold per known outcome.
