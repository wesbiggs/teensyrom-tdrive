# HELDTEST kit: does a TeensyROM+ DMA hold change C64 RAM?

On one C64 (board 250425, PAL), a TeensyROM+ running **stock firmware 0.9.1** with **Special IO None** changes a few
bytes of C64 RAM whenever it holds the CPU by DMA with the screen on. Remote reads, remote writes, one-byte peeks and the
remote pause all do it. The DMA'd data itself is always right; the damage lands elsewhere in RAM and only shows when
something reads it later. With the screen blanked, nothing changes. This kit checks whether your machine does the same.
It changes nothing on the TeensyROM and needs no special firmware.

## What is in the kit
* `heldtest.prg`: the C64 side. It fills `$1800-$CFFF` and `$E000-$FFFF` with a pattern and checks one page per
  loop (a full pass, a "sweep", takes about 3.5 s), plus its own stores and stack. It leaves `$1200-$17FF` alone; that
  is where the host's DMA goes.
* `heldtest.py`: the host side (Python 3.8+, no packages to install). It holds the C64 again and again with the
  TeensyROM's remote commands and reads HELDTEST's counts.
* `trlib.py`: the TeensyROM remote-control library it uses, from
  [teensyrom-rcp](https://github.com/wesbiggs/teensyrom-rcp) (Apache 2.0, `LICENSE-trlib`).

## Running it
1. Copy `heldtest.prg` to the TeensyROM's SD card or USB stick. Set **Special IO to None** (TR menu settings) so the
   result does not depend on any handler.
2. Launch `heldtest.prg` from the TR menu. Answer **A** to `MODE (A/B)?`, then **N** to `BLANK THE SCREEN (Y/N)?`.
   (A REU question only comes up under a REU handler; answer N.) The screen shows a loop counter, sweeps and
   `GUARD ERR`; leave it running.
3. On the computer, over Ethernet (the TR's IP address) or USB serial (the TR's serial device):

   ```
   python3 heldtest.py -H 192.168.1.50 --phases all --seconds 10 | tee heldtest-screen-on.txt
   python3 heldtest.py -H /dev/cu.usbmodem12301 --phases all --seconds 10 | tee heldtest-serial.txt
   ```

   One run takes about two minutes: no DMA at all, then 10 s each of reads, peeks, writes, write-and-verify and
   pauses, each followed by 6 s without DMA so that HELDTEST's sweep finds what changed.
4. **The control:** press RUN/STOP on the C64, `RUN`, answer **A** and **Y** (screen blanked), and run the same
   command again (`| tee heldtest-screen-off.txt`).

A clean run prints `clean` at the end. A failing one prints, for each op, how many guard bytes changed, plus a list of
addresses with the old and new byte, which data bits flipped, and which address bits the logged errors share.
The `none` phase (no DMA but the script's own short status reads) should stay at or near 0. Run HELDTEST for a minute
with no host at all first: if `GUARD ERR` moves then, the machine has a RAM problem of its own, and the rest says nothing.

## What we saw (C64 250425, PAL, TR+ on stock 0.9.1, Special IO None, mode A)
| op, 10 s each | screen on | screen blanked |
|---|---|---|
| none (no DMA) | 0 | 0 |
| read (256-byte `ReadC64Mem`) | 69 | 0 |
| peek (one-byte reads) | 44 | 0 |
| write (256-byte `WriteC64Mem`) | 78 | 0 |
| verify (write, read back) | 80 | 0 |
| pause (pause 50 ms, resume) | 661 | 0 |

Always one to three bits of the old byte, the same few cells run after run: all 192 distinct addresses logged over
seven runs have A12 = A13 = 1 (pages `$70-$77 $7F $B7 $F0-$F7 $FF`), though HELDTEST checks `$1800-$CFFF` and `$E000-$FFFF`.
D3 almost never changes, D1 rarely, D5 only from 0 to 1.
Over USB serial, and in mode B (IRQs and the KERNAL on), the same kind. Mode A is enough for a first run.

## Please send back
The three `.txt` files, and:
* the machine: C64 (breadbin / C64C) or C128 in C64 mode, the **board number** printed on the mainboard (e.g. 250407,
  250425, 250466, 250469), PAL or NTSC, the RAM chips (4164 x8 or 41464 x2) if you know them;
* the TeensyROM+: PCB revision and firmware version (TR menu title);
* the power supply (original brick or a modern one) and anything else on the expansion or user port.

A clean result is as useful as a failing one: we need to know which machines do it.
