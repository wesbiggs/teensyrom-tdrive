# A DMA hold changes C64 RAM it never touches while the screen is on (draft report for TeensyROM)

Found with `HELDTEST`, a test written for the TDrive DMA LOAD, then run on **stock firmware 0.9.1** with **Special IO None**, a TR+ on a
**real C64, board 250425**. Nothing here depends on TDrive, Kernal Replace or any handler. Draft: the experimental builds in the last
section are not tested yet.

## Summary
While the TR+ holds the CPU with /DMA (a remote `ReadC64Mem` / `WriteC64Mem`, a one-byte peek, the remote pause), bytes elsewhere in
C64 RAM change: one to three bits of the old contents flip, always in the same few cells. It happens only with the screen on. With the
screen blanked (`$D011` bit 4 clear, no badlines), the same holds leave RAM intact. Without any DMA, RAM stays intact too. Holds of 1 ms
and of 100 ms do about the same damage, so it is not the memory losing its contents during a long hold: something goes wrong when a
hold starts or ends, and only when the VIC is taking cycles from the CPU at the time.

## How it was measured
`HELDTEST` (`tests/asm/heldtest.s` in teensyrom-tdrive, a 2 KB PRG at `$0801`) fills `$1800-$CFFF` and `$E000-$FFFF` with an
address-dependent pattern and checks one page per loop, from the CPU, with the ROMs banked out (`$01 = $35`, IRQs off in its mode A).
A changed byte is logged, counted per data bit and direction, and repaired. The host (`tools/heldtest.py`, using teensyrom-rcp's
`trlib`, over TCP) only ever DMAs to `$1200-$17FF`, which HELDTEST does not check. Because the C64 finds a change only when its
sweep (3.4 s) reaches the page, every count below was read after 5.6 s without any DMA.

**Stock 0.9.1, Special IO None, screen on, 10 s of each op, then the quiet wait:**

| op (what one round does) | guard bytes changed |
|---|---|
| none (HELDTEST alone) | 0 |
| read: `ReadC64Mem` 256 bytes | 69 |
| peek: 64 one-byte `ReadC64Mem`s | 44 |
| write: `WriteC64Mem` 256 bytes | 78 |
| verify: write, then read back (the data read back was always right) | 80 |
| pause: pause on, 50 ms, pause off | 661 |

**The same with HELDTEST's screen blanked:** 0 in every op.

**Pause only, 10 s each, by hold length (two runs):** 1 ms: 1304, 1337; 20 ms: 960, 717; 100 ms: 931, 990.

The CPU's own checks (a page of stores read back every loop, 16 pushes/pulls and a JSR chain with SP checked) never failed.

## The pattern
* **The old contents, slightly changed.** Never the host's data, never a random byte: `$4F` became `$5F`, `$C0` became `$D0`, `$34` became `$74`.
* **The same cells, run after run, op after op:** `$7101 $7181 $7304 $7384 $7502 $7582 $7704 $F101 $F304 $F384 $F501 $F704 $F784` turn
  up in the read, write, peek and verify phases alike. In the read and write runs every logged address matched A15..A0 = `x111 0xx1 x000 0xxx`
  (pages `$71 $73 $75 $77 $F1 $F3 $F5 $F7`, low bytes `$01-$06`, `$81-$86`); pauses spread wider (`$77xx`, `$7Fxx`, `$B7xx`).
* **Some data bits much more than others** (932 errors, every bit counted):

  | | D7 | D6 | D5 | D4 | D3 | D2 | D1 | D0 |
  |---|---|---|---|---|---|---|---|---|
  | 0 -> 1 | 142 | 231 | 42 | 250 | 0 | 191 | 6 | 110 |
  | 1 -> 0 | 150 | 187 | 0 | 160 | 0 | 197 | 4 | 114 |

## What it is not
* **Not a snoop or a handler.** Special IO None: `fBusSnoop` is NULL.
* **Not the TR driving R/W or data.** Reads and pause (no transfer at all) do it as well as writes.
* **Not DMA data landing at a wrong address.** The changed bytes hold their old contents with a bit or two flipped.
* **Not the memory losing its contents during a long hold.** 1 ms holds do as much as 100 ms holds.
* **Not the C64 by itself.** HELDTEST alone, screen on, is clean; so is every op with the screen blanked.

## Why the existing DMA tests did not catch it
They test a different thing, and they test it well: whether a DMA transfer itself lands.
* `TestDMAPage`, `TestDMAPattern` and the serial `z` sweep (`StatusFunctions.c`) write a page and read **that page** back by DMA,
  right away. The damage here is in bytes the DMA never addresses. A test can only see it if it watches the rest of memory.
* The `z` sweep and `ExpPortDMA` switch off the Ethernet and PIT interrupts before they start. Remote holds (`trmon`, TCP writes,
  pause) always run with them on. If 0.9.1.904 is clean, that is the whole difference (see below).
* The damage shows up later. A changed byte is noticed only when someone reads it: the CPU, seconds later, in a program that happens
  to use it. A test that reads back immediately, and only its own page, has nothing to notice.
* It is a few dozen bytes per ten seconds of continuous DMA, out of 64 KB, in a handful of cells. In normal use (an occasional remote
  write, a peek with `trmon`, a pause) that is now and then a flipped bit somewhere: a program that crashes once in a while, with nothing
  pointing at the DMA.
* It needs the screen on, and it may depend on the board. Our earlier whole-memory DMA test (DMATEST: 28 KB written by `WriteC64Mem`
  per round and every byte checked from the CPU, under the ROMs too, 250 rounds, screen on) was clean on a C128 in C64 mode. That C128
  was where all of our earlier DMA testing happened. This is the first C64 (250425) we have tested this way. Which C64 boards were the
  upstream DMA tests run on?

## Suspect, and the experiment
Holds start the way "Safely freezing the C64" describes (a read cycle after a write), with one addition in `isrPHI2`: a read seen
with **BA already low** starts the hold at once ("BA was already low during this read, so the CPU is halted on it"), and the remote
pause is documented to start "during the next bad line". The release (`DMA_S_StartDisable`) happens on whatever cycle comes next. So
with the screen on, holds regularly start, and end, in the middle of a badline. With the screen blanked there are no BA-low cycles, and
no damage. A Commodore REU takes the bus only while BA is high. Why a start or release in a badline would disturb RAM cells is not
known (no scope trace yet): the same cells failing each time, with only some data bits, suggests a DRAM cycle cut short or overlapping,
not a stray write.

Experimental builds on `Release_v0.9.1`, one change in `isrPHI2` each (a local branch `exp/dma-ba-high`, not pushed yet):

| build | start | release |
|---|---|---|
| 0.9.1.901 | never on a BA-low cycle (BA-low cycles skipped, the read-after-write and timeout rules unchanged) | as stock |
| 0.9.1.902 | as 901 | only on a cycle with BA high |
| 0.9.1.903 | as stock | only on a cycle with BA high |

Results: **none is better than stock** (901/902/903: read 87/79/49, write 93/81/52, pause 678/925/969 bytes; stock 69/78/661), so it is not where
the hold starts or ends against BA.

The next suspect: every hold above came over **TCP**. With Special IO None the Ethernet stack runs from NativeEthernet's 1 ms PIT
interrupt, which `FnetLoopPollService`'s own comment says makes about 39 phi2 interrupts a second late. The `z` DMA test and `ExpPortDMA`
mask `IRQ_ENET` and `IRQ_PIT` before they start, so they never run in that condition. 0.9.1.904 masks both around every DMA start,
transfer and release (the remote pause included); the same runs over USB serial, with and without Ethernet started, tell the transport
apart from the interrupt. Results: to come.

## To reproduce
Load `heldtest.prg` from the card (TR menu, stock firmware is fine), answer **A**, then **N** to the blank-screen question (screen on; the REU question comes only under a REU handler); then
`tools/heldtest.py -H <TR address> --phases all --seconds 10`. Answer **Y** to the blank-screen question for the control.
