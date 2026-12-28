# make STOCK=/path/to/kernal-901227-03.bin   (your own dump; not stored here)
STOCK ?= /opt/homebrew/Cellar/vice/3.10/share/vice/C64/kernal-901227-03.bin

# The firmware's sources live in the TeensyROM tree, on the fork's tdrive branch. Default: build/teensyrom, fetched at the commit in
# firmware/UPSTREAM (tools/tr_tree.sh). make TR=~/TeensyROM tests your own checkout of that branch, uncommitted edits included.
TR ?= build/teensyrom
override TR := $(abspath $(TR))
export TR
TRC = $(TR)/Source/Teensy/MinimalBoot/Common
# rewritten only when the tree changes (another commit, another TR), so what is built from it is rebuilt only then
build/tr.stamp: FORCE
	@tools/tr_tree.sh "$(TR)" $@
FORCE:
tr-tree: build/tr.stamp

# util/ is also a directory: without .PHONY `make util` is always "up to date"
.PHONY: tr-tree tr-headers test-tr-headers test test-agent test-d64 test-devcfg test-fw test-tdconfig test-tdcopy test-dmatest test-reset test-gate test-banner test-busscan test-menuprobe test-variants test-hash shot testdisk util

# Hardware image: mailbox at IO1 ($DE0A, the Multi IO layout: above the SwiftLink ACIA and MIDI at $DE00-$DE09)
build/kernal-tr.bin: $(wildcard patches/*.s) tools/build.py
	python3 -I tools/build.py $(STOCK) $@

# the README publishes kernal-tr.bin's SHA-256 for the 901227-03 stock ROM (skipped with any other ROM)
test-hash: build/kernal-tr.bin README.md
	python3 -I tools/check_kernal_hash.py $(STOCK) build/kernal-tr.bin

# VICE mock image: mailbox in RAM at $C800 (VICE has no IO1 device to hook)
build/kernal-td.bin: $(wildcard patches/*.s) tools/build.py
	python3 -I tools/build.py $(STOCK) $@ -D 'MBX=$$C800' -D 'WIN=$$CA00' -D 'MIO_ID=$$C838'

# without the DMA LOAD request (TD_DMA_LOAD=0: window blocks only, the upstream TeensyROM build; docs/DESIGN.md 49). The VICE scan run uses it.
build/kernal-tr-nodma.bin: $(wildcard patches/*.s) tools/build.py
	python3 -I tools/build.py $(STOCK) $@ -D TD_DMA_LOAD=0
build/kernal-td-nodma.bin: $(wildcard patches/*.s) tools/build.py
	python3 -I tools/build.py $(STOCK) $@ -D 'MBX=$$C800' -D 'WIN=$$CA00' -D 'MIO_ID=$$C838' -D TD_DMA_LOAD=0
# The agent (docs/DESIGN.md 53), VICE flavour: served from GeoRAM's page at $DE0A, mailbox as above
build/tdagent-vice.prg: vector/tdagent.s vector/agent.cfg patches/mailbox.inc
	mkdir -p build
	ca65 -I patches -D 'MBX=$$C800' -D 'WIN=$$CA00' -D 'MIO_ID=$$C838' -o build/tdagent-vice.o vector/tdagent.s
	ld65 -C vector/agent.cfg -S 0xDE0A -o $@ build/tdagent-vice.o

# ... and for x128 in 128 mode (docs/DESIGN.md 56): the same agent bytes, the mailbox below $4000 (RAM in the system bank)
build/tdagent128-vice.prg: vector/tdagent.s vector/agent.cfg patches/mailbox.inc
	mkdir -p build
	ca65 -I patches -D 'MBX=$$3F00' -D 'WIN=$$3F80' -o build/tdagent128-vice.o vector/tdagent.s
	ld65 -C vector/agent.cfg -S 0xDE0A -o $@ build/tdagent128-vice.o

test-agent: build/tdagent-vice.prg build/tdagent128-vice.prg build/libd64.dylib   # the agent + the tree's tdrive/tdrive_vec.c in VICE: the stock C64 KERNAL (mock `agent`, `agentscan`) and a C128 in 128 mode (`agent128`, `agent128scan`; skipped without x128)
	python3 -I tools/tdrive_mock.py $(STOCK) agent build/tdagent-vice.prg
	python3 -I tools/tdrive_mock.py $(STOCK) agentscan build/tdagent-vice.prg
	if command -v x128 >/dev/null; then python3 -I tools/tdrive_mock.py - agent128 build/tdagent128-vice.prg && \
	   python3 -I tools/tdrive_mock.py - agent128scan build/tdagent128-vice.prg; else echo "x128 not found: agent128 skipped"; fi

D64SRC = $(TR)/Source/Teensy/DiskImage/d64.c $(TRC)/tdrive/tdrive.c $(TRC)/tdrive/tdrive_io.c $(TRC)/tdrive/tdrive_vec.c
build/libd64.dylib: build/tr.stamp $(D64SRC) $(wildcard $(TR)/Source/Teensy/DiskImage/*.h $(TRC)/tdrive/*.h)
	mkdir -p build
	cc -std=c99 -Wall -Wextra -Werror -fPIC -shared -o $@ $(D64SRC)
	c++ -x c++ -std=gnu++17 -Wall -Wextra -Werror -fsyntax-only $(D64SRC)   # firmware compiles these as C++

test-d64: build/libd64.dylib
	python3 -I tests/test_d64.py
	python3 -I tests/test_d64_write.py
	python3 -I tests/test_d71_d81.py
	python3 -I tests/test_tdrive.py
	python3 -I tests/test_rel.py
	python3 -I tests/test_vio.py
	python3 -I tests/test_vvec.py

test-devcfg: build/tr.stamp
	cc -std=c99 -Wall -Wextra -Werror -DTD_DEV0=10 -DTD_DEV1=11 -I $(TRC)/tdrive -o build/devcfg tests/devcfg.c \
	   $(TR)/Source/Teensy/DiskImage/d64.c $(TRC)/tdrive/tdrive.c && ./build/devcfg

test-fw: build/tr.stamp
	python3 -I tests/fw_host/run.py $(STOCK)   # with the stock ROM: the firmware's in-memory patch (the tree's td_kpatch.h) == kernal-tr.bin

# The tree's generated headers against what this repository's 6502 sources build: td_kpatch.h (patches/*.s, tools/build.py --table,
# DMA LOAD on as the tree defines Fab04_TDriveDMALoad) and td_agent.h (vector/tdagent.s, tools/build_agent.py)
test-tr-headers: build/tr.stamp
	mkdir -p build/tr-headers
	python3 -I tools/build.py --table build/tr-headers/td_kpatch.h
	python3 -I tools/build_agent.py build/tr-headers/td_agent.h
	cmp build/tr-headers/td_kpatch.h $(TRC)/tdrive/td_kpatch.h || { echo "td_kpatch.h: the tree's is not patches/*.s; make tr-headers TR=<checkout>" >&2; exit 1; }
	cmp build/tr-headers/td_agent.h $(TRC)/tdrive/td_agent.h || { echo "td_agent.h: the tree's is not vector/tdagent.s; make tr-headers TR=<checkout>" >&2; exit 1; }

# After a change to patches/ or vector/: write both headers into the checkout named by TR, then commit them on the tdrive branch
tr-headers: build/tr.stamp
	python3 -I tools/build.py --table $(TRC)/tdrive/td_kpatch.h
	python3 -I tools/build_agent.py $(TRC)/tdrive/td_agent.h

test-tdconfig: build/tr.stamp   # TDrive Config.prg (the tree's Source/C64/TDriveConfig/tdconfig.asm) in py65 with its KERNAL calls answered by a drive model (skipped without py65)
	python3 -I tests/test_tdconfig.py

test-tdcopy: build/libd64.dylib   # TDCOPY (util/tdcopy.s) in py65 against the real drive code on both units: whole-disk and file copies (skipped without py65)
	python3 -I tests/test_tdcopy.py

test-dmatest:   # DMATEST (tests/asm/dmatest.s, the TR+ DMA-write check) in py65, the host's writes played by the test (skipped without py65)
	python3 -I tests/test_dmatest.py

test-reset:   # the cold-start hook (SYS64738 back to the TR menu) in a 6502 simulator (skipped without py65)
	python3 -I tests/test_reset_hook.py

test-gate:   # the mailbox gate (no TDrive handler: no mailbox writes, the real bus at once) in a 6502 simulator (skipped without py65)
	python3 -I tests/test_vcall_gate.py

test-banner:   # the power-on banner's drive numbers in a 6502 simulator with a fake serial bus (skipped without py65)
	python3 -I tests/test_banner.py

test-busscan:   # the KERNAL's bus scan and the TR menu's probe in a 6502 simulator, a stuck DATA line included (skipped without py65 / acme)
	python3 -I tests/test_bus_scan.py
	python3 -I tests/test_menuprobe.py

test-menuprobe: build/libd64.dylib   # the TR menu's launch-time bus probe (TDriveProbe in the tree's MainMenu.asm) in VICE, 1541s at 8 and 10 (skipped without acme)
	python3 -I tests/menuprobe_vice.py

test-variants: build/libd64.dylib   # the patch on each ROM the firmware patches in memory (TD_KnownKernals), in VICE; ROMs found next to STOCK
	python3 -I tests/variants_vice.py $(STOCK)

test: build/kernal-td.bin build/kernal-td-nodma.bin build/kernal-tr-nodma.bin build/libd64.dylib test-d64 test-devcfg test-fw test-tr-headers test-reset test-gate test-banner test-busscan test-tdconfig test-tdcopy test-dmatest test-hash test-menuprobe test-variants test-agent
	python3 -I tools/tdrive_mock.py build/kernal-td.bin
	python3 -I tools/tdrive_mock.py build/kernal-td-nodma.bin scan

shot: build/kernal-tr.bin
	x64sc -warp -kernal $(CURDIR)/build/kernal-tr.bin -limitcycles 5000000 -exitscreenshot $(CURDIR)/build/banner.png

# Bring-up images: stock = control, banner = proves the TR+ serves the image
build/kernal-stock.bin:
	cp $(STOCK) $@

build/banner-only/banner.s: bringup/banner.s
	mkdir -p build/banner-only && cp $< $@

build/kernal-banner.bin: build/banner-only/banner.s tools/build.py
	python3 -I tools/build.py $(STOCK) $@ --patches build/banner-only

# Test disk for the real hardware: copy build/testdisk/tdtest.d64 to the SD card, then OPEN15,8,15,"CD:TDTEST.D64"
testdisk: build/tr.stamp
	python3 -I tools/make_testdisk.py

# TDCOPY, the file and whole-disk copy utility (machine code) between any two units (real drive, SD, USB): build/util/tdcopy.prg (copy it to the card; see the README)
util: build/tr.stamp
	python3 -I tools/make_util.py
