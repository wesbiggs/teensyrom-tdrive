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
.PHONY: tr-tree test test-agent test-d64 test-devcfg test-fw test-dmatest test-menuprobe test-variants test-hash shot testdisk util

# The 6502 sources are the tree's (ACME): the KERNAL patch in Source/C64/TDriveKernal, the agent in Source/C64/TDriveAgent, TDCOPY
# in Source/C64/TDriveCopy. The tree's own tests cover them on its in-repo 6502; this repository runs them in VICE and on stock ROMs.
KPATCH = build/tr.stamp $(wildcard $(TR)/Source/C64/TDriveKernal/*.asm) tools/build.py
AGENT = $(TR)/Source/C64/TDriveAgent/tdagent.asm

# Hardware image: mailbox at IO1 ($DE0A, the Multi IO layout: above the SwiftLink ACIA and MIDI at $DE00-$DE09)
build/kernal-tr.bin: $(KPATCH)
	python3 -I tools/build.py $(STOCK) $@

# the README publishes kernal-tr.bin's SHA-256 for the 901227-03 stock ROM (skipped with any other ROM)
test-hash: build/kernal-tr.bin README.md
	python3 -I tools/check_kernal_hash.py $(STOCK) build/kernal-tr.bin

# VICE mock image: mailbox in RAM at $C800 (VICE has no IO1 device to hook)
build/kernal-td.bin: $(KPATCH)
	python3 -I tools/build.py $(STOCK) $@ -D 'MBX=$$C800' -D 'WIN=$$CA00' -D 'MIO_ID=$$C838'

# without the DMA LOAD request (TD_DMA_LOAD=0: window blocks only, the upstream TeensyROM build; docs/DESIGN.md 49). The VICE scan run uses it.
build/kernal-tr-nodma.bin: $(KPATCH)
	python3 -I tools/build.py $(STOCK) $@ -D TD_DMA_LOAD=0
build/kernal-td-nodma.bin: $(KPATCH)
	python3 -I tools/build.py $(STOCK) $@ -D 'MBX=$$C800' -D 'WIN=$$CA00' -D 'MIO_ID=$$C838' -D TD_DMA_LOAD=0
# The agent (docs/DESIGN.md 53), VICE flavour: served from GeoRAM's page at $DE0A, mailbox as above
build/tdagent-vice.prg: build/tr.stamp $(AGENT)
	mkdir -p build
	cd $(dir $(AGENT)) && acme -f cbm -DMBX='$$C800' -DWIN='$$CA00' -o $(CURDIR)/$@ tdagent.asm

# ... and for x128 in 128 mode (docs/DESIGN.md 56): the same agent bytes, the mailbox below $4000 (RAM in the system bank)
build/tdagent128-vice.prg: build/tr.stamp $(AGENT)
	mkdir -p build
	cd $(dir $(AGENT)) && acme -f cbm -DMBX='$$3F00' -DWIN='$$3F80' -o $(CURDIR)/$@ tdagent.asm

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

test-d64: build/libd64.dylib   # the tree's disk and drive code against c1541 (the vector engine's own test is the tree's)
	python3 -I tests/test_d64.py
	python3 -I tests/test_d64_write.py
	python3 -I tests/test_d71_d81.py
	python3 -I tests/test_tdrive.py
	python3 -I tests/test_rel.py
	python3 -I tests/test_vio.py

test-devcfg: build/tr.stamp
	cc -std=c99 -Wall -Wextra -Werror -DTD_DEV0=10 -DTD_DEV1=11 -I $(TRC)/tdrive -o build/devcfg tests/devcfg.c \
	   $(TR)/Source/Teensy/DiskImage/d64.c $(TRC)/tdrive/tdrive.c && ./build/devcfg

test-fw: build/tr.stamp build/kernal-tr.bin
	python3 -I tests/fw_host/run.py $(STOCK) build/kernal-tr.bin   # the tree's glue test with the stock ROM: its in-memory patch == kernal-tr.bin

test-dmatest:   # DMATEST (tests/asm/dmatest.s, the TR+ DMA-write check) in py65, the host's writes played by the test (skipped without py65)
	python3 -I tests/test_dmatest.py

test-menuprobe: build/libd64.dylib   # the TR menu's launch-time bus probe (TDriveProbe in the tree's MainMenu.asm) in VICE, 1541s at 8 and 10 (skipped without acme)
	python3 -I tests/menuprobe_vice.py

test-variants: build/libd64.dylib   # the patch on each ROM the firmware patches in memory (TD_KnownKernals), in VICE; ROMs found next to STOCK
	python3 -I tests/variants_vice.py $(STOCK)

test: build/kernal-td.bin build/kernal-td-nodma.bin build/kernal-tr-nodma.bin build/libd64.dylib test-d64 test-devcfg test-fw test-dmatest test-hash test-menuprobe test-variants test-agent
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

# TDCOPY (the TDrive Copy Utility in the TR menu) and TDrive Config, from the tree: build/util/ (for the test disk)
util: build/tr.stamp
	python3 -I tools/make_util.py
