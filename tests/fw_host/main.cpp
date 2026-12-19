#include <fstream>
// Host test for IOH_TDrive.c (the TR tree's IO_Handlers/): drives it exactly like the 6502 would, through the
// IO1/IO2 handlers (the ISR entry points) and the polling handler.
#include "stub.h"
#include <unistd.h>
#include <set>

FS SD, firstPartition;
bool g_sync_fail = false;
SerialStub Serial;
static uint8_t io1_mem[256];
volatile uint8_t *IO1 = io1_mem;
void (*fSpecialBtnChange)(bool Up_nDn) = nullptr;
char DriveDirPath[128];
EEPROMStub EEPROM;
uint8_t g_bus_in, g_bus_out;
static uint32_t g_ms = 0, g_tick = 0;               // g_tick > 0: every millis() call advances the clock (for code that waits)
static void (*g_on_millis)() = nullptr;               // test hook: a busy C64 issuing mailbox commands while the firmware waits
bool g_led = true;                                    // on, as the TR leaves it while a program runs
uint32_t millis() { g_ms += g_tick; if (g_on_millis) g_on_millis(); return g_ms; }
uint32_t micros() { return g_ms * 1000u; }
volatile uint32_t g_td_bc[8], g_td_fault[11];
uint32_t g_td_srsr = 0;
static int g_fs_probes = 0;
bool SDFullInit() { g_fs_probes++; return fs_::exists(SD.root); }
bool USBFileSystemWait() { g_fs_probes++; return fs_::exists(firstPartition.root); }
void InitHndlr_KernalReplace() {}
uint8_t HIRAM_State = 0;
volatile uint8_t KDS_State = 0;
uint8_t KDS_Guess = 0;
bool KDS_Read01Valid = false;
volatile uint8_t BtnPressed = 0;
uint8_t KernalBin[8192];                             // the image IOH_KernalReplace.c serves (TDrive_PreStart writes the banner bytes)
static const int kBannerTag = 0x1BB0;                 // where the tag sits in this fake image (anywhere: the glue searches for it)
static int banner(int unit) { return KernalBin[kBannerTag + 8 + unit]; }

static uint8_t g_c64_kernal[8192];                    // what a DMA read of $E000-$FFFF returns
static uint8_t g_c64_ram[65536];                      // where DMA writes go (the DMA LOAD, VIO_FLOAD_DMA) and reads below $E000 come from
static int g_dma_reads = 0, g_dma_writes = 0, g_dma_ram_reads = 0; static bool g_dma_fail = false, g_dma_wfail = false, g_dma_rfail = false;
// A cycle while /DMA holds the CPU: the floating bus reads as a CPU read of $FFFF, and isrPHI2 offers it to fBusSnoop first.
// KernalCheck must never see one (on a C64 its Skoe sense would drive $BFFF: docs/DESIGN.md 68); the stub counts those it does.
static int g_kc_held = 0;
static void StubHeldCycle() { if (fBusSnoop) fBusSnoop(0xFFFF, true); }
bool PerformDMA(DMA_Trans_RnW RnW, uint16_t StartAddr, uint8_t *Buffer, uint32_t Length, DMA_Addr_Mode FixC64Addr)
{
    DMA_State.v = DMA_S_StartAsynch; StubHeldCycle();   // the CPU still runs while the start waits for a read: the check serves it
    DMA_State.v = DMA_S_TransferReady; StubHeldCycle();   // asserted, before the main loop starts the transfer
    if (RnW == DMA_WRITE) {
        if (g_dma_wfail || FixC64Addr != DMA_ADDR_INCREMENT || StartAddr + Length > 0x10000) return false;
        memcpy(g_c64_ram + StartAddr, Buffer, Length); g_dma_writes++;
        DMA_State.v = DMA_S_TransferComplete; StubHeldCycle();   // as FinishDMA leaves it, until CloseDMA
        return true;
    }
    if (StartAddr < 0xE000) {                         // DMA SAVE / VERIFY (VIO_FSAVE_DMA, VIO_FVERIFY_OPEN): never the KERNAL's range
        if (g_dma_rfail || FixC64Addr != DMA_ADDR_INCREMENT || StartAddr + Length > 0xD000) return false;
        memcpy(Buffer, g_c64_ram + StartAddr, Length); g_dma_ram_reads++;
        return true;
    }
    if (g_dma_fail || FixC64Addr != DMA_ADDR_INCREMENT || StartAddr + Length > 0x10000) return false;
    memcpy(Buffer, g_c64_kernal + (StartAddr - 0xE000), Length); g_dma_reads++;
    DMA_State.v = DMA_S_TransferComplete;
    return true;
}
// The release as isrPHI2 does it: DMA_S_StartDisable is handled only on a cycle fBusSnoop declines. g_blank_bus: every held cycle
// reads as a CPU read of $FFFF (the floating bus, no badline), which KernalCheck takes; 100 cycles stand for the ceilings.
bool g_blank_bus = false; int g_close_fail = 0;
static bool g_kc_takes_kernal = false;
static bool StubRelease()
{
    for (int i = 0; i < 100; i++) {
        if (fBusSnoop && fBusSnoop(g_blank_bus ? 0xFFFF : 0x0000, true)) continue;
        DMA_State = DMA_S_DisableReady;
        return true;
    }
    DMA_State = DMA_S_DisableReady; g_close_fail++;
    return false;
}
// CloseDMA before TeensyROM #106: the blank-screen check below shows that this one fails there
[[maybe_unused]] static bool CloseDMA_pre106() { DMA_State = DMA_S_StartDisable; return StubRelease(); }
// CloseDMA since #106 (DMAControl.c): while the release is pending a stand-in declines the cycle, only when /DMA is known held
static bool (*g_close_held)(uint16_t, bool) = NULL;
static bool StubCloseSnoop(uint16_t Address, bool R_Wn)
{
    if (DMA_State == DMA_S_StartDisable) return false;
    return g_close_held(Address, R_Wn);
}
bool CloseDMA()
{
    bool (*held)(uint16_t, bool) = fBusSnoop;
    const int st = DMA_State;
    const bool swap = (st == DMA_S_TransferComplete || st == DMA_S_TransferReady) && held != NULL && held != &StubCloseSnoop;
    if (swap) { g_close_held = held; fBusSnoop = &StubCloseSnoop; }
    DMA_State = DMA_S_StartDisable;
    const bool ok = StubRelease();
    if (swap && fBusSnoop == &StubCloseSnoop) fBusSnoop = held;
    return ok;
}
// held transfers (the Alt button's border flash): $D020-$D02E behave like the VIC's colour registers (the top nibble reads back set)
DmaStateStub DMA_State;
bool isFrozen = false;
static struct { bool rnw; uint16_t a; uint8_t *b; uint32_t n; } g_held;
static int g_holds = 0, g_held_writes = 0;
void SetUpDMA(DMA_Trans_RnW RnW, uint16_t StartAddr, uint8_t *Buffer, uint32_t Length, DMA_Addr_Mode)
{ g_held.rnw = RnW == DMA_READ; g_held.a = StartAddr; g_held.b = Buffer; g_held.n = Length; }
bool HoldC64() { g_holds++; DMA_State.v = DMA_S_TransferReady; StubHeldCycle(); return true; }
void DmaStubRun()
{
    for (uint32_t i = 0; i < g_held.n; i++) {
        uint16_t a = (uint16_t)(g_held.a + i);
        if (g_held.rnw) g_held.b[i] = g_c64_ram[a];
        else { g_c64_ram[a] = (a >= 0xD020 && a <= 0xD02E) ? (uint8_t)(g_held.b[i] | 0xF0) : g_held.b[i]; g_held_writes++; }
    }
    DMA_State.v = DMA_S_TransferComplete; StubHeldCycle();
}

#include "glue.c"          // = IOH_TDrive.c (the TR tree's IO_Handlers/) (../tdrive/*.c and ../../../DiskImage laid out by run.py)

// stand-ins for IOH_Swiftlink.c: record which entry points the combined handler reaches
static int g_sw_io1 = 0, g_sw_init = 0, g_sw_poll = 0, g_sw_cycle = 0; static uint8_t g_sw_last = 0xEE;
void InitHndlr_SwiftLink() { g_sw_init++; }
void IO1Hndlr_SwiftLink(uint8_t a, bool) { g_sw_io1++; g_sw_last = a; }
void PollingHndlr_SwiftLink() { g_sw_poll++; }
void CycleHndlr_SwiftLink(bool) { g_sw_cycle++; }
#include "IO_Handlers/swift.c"   // = IOH_TDriveSwift.c (the TR tree's IO_Handlers/)

// stand-ins for IOH_REU.c and KernalCheck: the REU's registers (command = offset 1: bit 7 execute, bit 4 "no $FF00 wait") and
// what it does to fBusSnoop, as the real IO2Hndlr_REU / REU_FF00_W_Check do
bool (*fBusSnoop)(uint16_t Address, bool R_Wn) = nullptr;
static std::string g_order;                          // init / poll order across the three handlers
static int g_reu_io2 = 0, g_reu_xfer = 0, g_kc = 0; static uint8_t g_reu_last = 0xEE, g_reu_regs[32];
void SpecialBtn_REU(bool) {}
uint32_t RAM2BytesFree() { return 0; }
void InitHndlr_REU() { g_order += "R"; fSpecialBtnChange = &SpecialBtn_REU; }
void PollingHndlr_REU() { g_order += "r"; }
bool REU_FF00_W_Check(uint16_t Address, bool R_Wn) { if (Address == 0xff00 && !R_Wn) { fBusSnoop = nullptr; g_reu_xfer++; return true; } return false; }
void IO2Hndlr_REU(uint8_t a, bool R_Wn)
{
    g_reu_io2++; g_reu_last = a; a &= 0x1f;
    if (R_Wn) { g_bus_out = g_reu_regs[a]; return; }
    g_reu_regs[a] = g_bus_in;
    if (a == 1 && (g_bus_in & 0x80)) {
        if (g_bus_in & 0x10) { fBusSnoop = nullptr; g_reu_xfer++; }   // immediate
        else fBusSnoop = &REU_FF00_W_Check;                           // wait for a write to $FF00
    }
}
bool KernalCheck(uint16_t a, bool r)
{
    g_kc++;
    const int st = DMA_State;
    if ((st >= DMA_S_ActiveReady && st <= DMA_S_TransferComplete) || st == DMA_S_StartDisable) g_kc_held++;
    return g_kc_takes_kernal && r && a >= 0xE000; }   // takes $E000-$FFFF reads when asked
bool (*KernalCheckArm())(uint16_t, bool) { HIRAM_State = HIRAM_State_Unknown; return &KernalCheck; }   // a C64
#include "IO_Handlers/tdreu.c"      // = IOH_TDriveREU.c (the TR tree's IO_Handlers/)
#include "IO_Handlers/swiftreu.c"   // = IOH_TDriveSwiftREU.c (the TR tree's IO_Handlers/)
#include "IO_Handlers/agent.c"      // = IOH_TDriveAgent.c (the TR tree's IO_Handlers/) ("TDrive Agent" on the TR+; tests/fw_host/plain.cpp drives it)

static int fails = 0;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "PASS" : "FAIL", what); if (!ok) fails++; }

static void w1(uint8_t reg, uint8_t v) { g_bus_in = v; IO1Hndlr_TDrive(TD_MboxBase + reg, false); }     // reg = mailbox offset
static uint8_t r1(uint8_t reg) { IO1Hndlr_TDrive(TD_MboxBase + reg, true); return g_bus_out; }
static void ww(uint8_t off, uint8_t v) { g_bus_in = v; IO2Hndlr_TDrive(VIO_WIN_OFS + off, false); }     // off = window index
static uint8_t wr_(uint8_t off) { IO2Hndlr_TDrive(VIO_WIN_OFS + off, true); return g_bus_out; }

static int g_scans = 0;                                    // bus scans the fake KERNAL did
static std::set<int> g_real_drives;                        // device numbers with a "real drive" on the fake bus

static void raw_call(uint8_t cmd, uint8_t arg, uint8_t len)
{
    w1(VIO_ARG, arg); w1(VIO_LEN, len); w1(VIO_CMD, cmd);
    if (r1(VIO_STAT) != VIO_BUSY) { puts("BUSY not visible"); fails++; }
    int guard = 0;
    while (r1(VIO_STAT) == VIO_BUSY) { PollingHndlr_TDrive(); if (++guard > 10) { puts("poll stuck"); fails++; break; } }
}

// returns (notmine<<8)|data ; st in *st. Like the patched KERNAL: a SCANREQ answer is followed by the bus scan, then the command again.
static int call(uint8_t cmd, uint8_t arg = 0, uint8_t len = 0, uint8_t *st = nullptr)
{
    raw_call(cmd, arg, len);
    if (r1(VIO_STAT) == VIO_SCANREQ) {
        g_scans++;
        raw_call(VIO_SCAN, 0, 0);
        int need = r1(VIO_DATA);
        for (int dev = 8; need > 0 && dev <= 30; dev++)
            if (!g_real_drives.count(dev)) { raw_call(VIO_FREE, (uint8_t)dev, 0); need = r1(VIO_DATA); }
        raw_call(cmd, arg, len);
    }
    if (st) *st = r1(VIO_ST);
    return ((r1(VIO_STAT) == VIO_NOTMINE) ? 0x100 : 0) | r1(VIO_DATA);
}

// KERNALPreStart() as patched (a probe step first, else the PreStart) and then what the menu does after it (MainMenu.asm,
// TDriveProbe): LISTEN + SECOND on 8, 9, ... with the C64's own KERNAL; each number without a real drive is offered
static int g_probes = 0;                                   // probes the fake menu ran
static bool g_reu_free = false;                            // as for TDrive+REU / TDrive+Swift+REU: FreeDriveDirMenu() between the two
static void kernal_prestart()                              // + InitHndlr_KERNALReplace_PreStart()
{
    if (TDrive_ProbeStep()) return;
    TDrive_NoteLaunch();
    if (g_reu_free) { IO1[rWRegCurrMenuWAIT] = rmtTeensy; strcpy(DriveDirPath, "/"); }   // what upstream's FreeDriveDirMenu() leaves (MenuChange)
    fBusSnoop = &KernalCheck; TDrive_PreStart();
}
static void prestart(bool probe = true)
{
    IO1[rwRegScratch] = 0;
    kernal_prestart();
    if (!probe || !IO1[rwRegScratch]) return;
    g_probes++;
    for (int dev = 8; IO1[rwRegScratch]; dev++) {
        if (dev <= 30 && g_real_drives.count(dev)) continue;
        IO1[rwRegScratch] = dev <= 30 ? (uint8_t)dev : TD_ProbeEnd;
        kernal_prestart();
    }
}

static void put_name(const std::string &n) { for (size_t i = 0; i < n.size(); i++) ww((uint8_t)i, (uint8_t)n[i]); }

static std::string fast_load(int dev, const std::string &name, int *rc = nullptr)
{
    put_name(name);
    int r = call(VIO_FLOAD_OPEN, dev, (uint8_t)name.size());
    if (rc) *rc = r;
    std::string out;
    if (r) return out;
    out.push_back((char)wr_(0)); out.push_back((char)wr_(1));
    for (;;) {
        uint8_t st; int n = call(VIO_FLOAD_BLK, 0, 0, &st) & 0xFF;
        if (n > VIO_WIN) { printf("FAIL load block of %d bytes is larger than the window\n", n); fails++; }
        for (int i = 0; i < n; i++) out.push_back((char)wr_((uint8_t)i));
        if (st & 0x40) break;
    }
    return out;
}

// the patched KERNAL's LOAD loop with VIO_FLOAD_DMA: each request carries the address ($AE/$AF); a window block is stored by the
// "CPU", a DMA answer (DATA 0) has written RAM and the pointer itself. at < 0: the file's own load address. Returns the end address
// ($AE/$AF afterwards) or -1 (open failed, rc in *rc) / -2 (a part answered not mine).
static int dma_load(int dev, const std::string &name, int at = -1, int *rc = nullptr)
{
    put_name(name);
    int r = call(VIO_FLOAD_OPEN, dev, (uint8_t)name.size());
    if (rc) *rc = r;
    if (r) return -1;
    unsigned p = at >= 0 ? (unsigned)at : (unsigned)(wr_(0) | wr_(1) << 8);
    g_c64_ram[0xAE] = (uint8_t)p; g_c64_ram[0xAF] = (uint8_t)(p >> 8);
    for (;;) {
        uint8_t st; int n = call(VIO_FLOAD_DMA, (uint8_t)p, (uint8_t)(p >> 8), &st);
        if (n & 0x100) return -2;
        for (int i = 0; i < n; i++) g_c64_ram[(p + i) & 0xFFFF] = wr_((uint8_t)i);
        if (n) { p += n; g_c64_ram[0xAE] = (uint8_t)p; g_c64_ram[0xAF] = (uint8_t)(p >> 8); }
        else p = g_c64_ram[0xAE] | g_c64_ram[0xAF] << 8;
        if (st & 0x40) return (int)p;
    }
}

// the patched KERNAL's SAVE loop with VIO_FSAVE_DMA: g_c64_ram[start, end) with the pointers at $AC-$AF. DATA 0 = a DMA part (ask
// again), else a window block from the pointer. Returns the close's DATA, or -2 (a block answered not mine: DEVICE NOT PRESENT).
static int dma_save(int dev, const std::string &name, unsigned start, unsigned end, int *dma_parts = nullptr)
{
    put_name(name);
    int r = call(VIO_FSAVE_OPEN, dev, (uint8_t)name.size());
    if (r) return r & 0x100 ? -2 : r;
    uint8_t *z = g_c64_ram + 0xAC;
    z[0] = (uint8_t)start; z[1] = (uint8_t)(start >> 8); z[2] = (uint8_t)end; z[3] = (uint8_t)(end >> 8);
    ww(0, z[0]); ww(1, z[1]); call(VIO_FSAVE_BLK, 0, 2);
    if (dma_parts) *dma_parts = 0;
    for (;;) {
        if (call(VIO_FSAVE_DMA, (uint8_t)dev) == 0) { if (dma_parts) ++*dma_parts; continue; }
        unsigned cur = z[0] | z[1] << 8, e = z[2] | z[3] << 8;
        if (e <= cur) break;
        unsigned n = e - cur < VIO_WIN ? e - cur : VIO_WIN;
        for (unsigned i = 0; i < n; i++) ww((uint8_t)i, g_c64_ram[cur + i]);
        if (call(VIO_FSAVE_BLK, 0, (uint8_t)n) & 0x100) return -2;
        cur += n; z[0] = (uint8_t)cur; z[1] = (uint8_t)(cur >> 8);
    }
    return call(VIO_FSAVE_CLOSE) & 0xFF;
}

// the patched KERNAL's VERIFY: VIO_FVERIFY_OPEN, then the LOAD loop, whose parts must all be DMA ones (DATA 0). at < 0: the file's own
// address (secondary address 1), else $C3/$C4 with SA 0. Returns the end address, -1 (open failed, *rc), -3 (open not mine: the stock
// VERIFY), -2 (a part not mine) or -4 (a window block: the KERNAL would have stored it); *sts = the ST bits ORed together.
static int dma_verify(int dev, const std::string &name, int at, int *rc, int *sts)
{
    g_c64_ram[0xA4] = at < 0 ? 1 : 0;
    if (at >= 0) { g_c64_ram[0xC3] = (uint8_t)at; g_c64_ram[0xC4] = (uint8_t)(at >> 8); }
    put_name(name);
    int r = call(VIO_FVERIFY_OPEN, dev, (uint8_t)name.size());
    *rc = r; *sts = 0;
    if (r & 0x100) return -3;
    if (r) return -1;
    unsigned p = at >= 0 ? (unsigned)at : (unsigned)(wr_(0) | wr_(1) << 8);
    g_c64_ram[0xAE] = (uint8_t)p; g_c64_ram[0xAF] = (uint8_t)(p >> 8);
    for (;;) {
        uint8_t st; int n = call(VIO_FLOAD_DMA, (uint8_t)p, (uint8_t)(p >> 8), &st);
        if (n & 0x100) return -2;
        if (n) return -4;
        *sts |= st;
        p = g_c64_ram[0xAE] | g_c64_ram[0xAF] << 8;
        if (st & 0x40) return (int)p;
    }
}

static int fast_save(int dev, const std::string &name, const std::string &data)
{
    put_name(name);
    int r = call(VIO_FSAVE_OPEN, dev, (uint8_t)name.size());
    if (r) return r;
    ww(0, 0x01); ww(1, 0x08); call(VIO_FSAVE_BLK, 0, 2);
    for (size_t i = 0; i < data.size(); i += VIO_WIN) {
        size_t n = std::min<size_t>(VIO_WIN, data.size() - i);
        for (size_t j = 0; j < n; j++) ww((uint8_t)j, (uint8_t)data[i + j]);
        call(VIO_FSAVE_BLK, 0, (uint8_t)n);
    }
    return call(VIO_FSAVE_CLOSE) & 0xFF;
}

static void cmd15(const std::string &text)       // OPEN-less: LISTEN 8, SECOND $6F, bytes, UNLSN
{
    call(TD_LISTEN, 8); call(TD_SECOND, 0x6F);
    for (char c : text) call(TD_CIOUT, (uint8_t)c);
    call(TD_UNLSN);
}

static std::string status15()
{
    std::string s; uint8_t st;
    call(TD_TALK, 8); call(TD_TKSA, 0x6F);
    for (;;) { int d = call(TD_ACPTR, 0, 0, &st) & 0xFF; s.push_back((char)d); if (st & 0x40) break; }
    call(TD_UNTLK);
    return s;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);         // line by line: a crash still shows the last check
    if (argc < 4) { puts("usage: fwhost SD_ROOT USB_ROOT EXPECT_HELLO_FILE"); return 2; }
    SD.root = argv[1]; firstPartition.root = argv[2];
    std::string hello_expect;
    { FILE *f = fopen(argv[3], "rb"); char b[4096]; size_t n; while ((n = fread(b, 1, sizeof b, f)) > 0) hello_expect.append(b, n); fclose(f); }

    memset(EEPROM.m, 0xFF, sizeof EEPROM.m);               // erased flash: no setting stored yet
    memcpy(KernalBin + kBannerTag, "TDUNITS:", 8);          // patches/tdbanner.s: the tag, then the two unit bytes (0 as built)
    prestart();
    check("banner bytes: the menu probe settled both (8, 9)", banner(0) == 8 && banner(1) == 9);
    check("banner registers ($DE3C-$DE3F under the menu's handler): tag, then the settled 8 / 9",
          IO1[60] == 0xD6 && IO1[61] == 0x64 && IO1[62] == 8 && IO1[63] == 9);
    int fs_probes0 = g_fs_probes;
    IO1[rwRegScratch] = 0;
    check("banner registers: an ordinary PreStart step (any Special IO) clears them first",
          !TDrive_ProbeStep() && IO1[60] == 0 && IO1[61] == 0 && IO1[62] == 0 && IO1[63] == 0);
    TDrive_PreStart();
    check("banner registers: a TDrive PreStart writes them again, automatic units unsettled ($FF) until the probe",
          IO1[60] == 0xD6 && IO1[61] == 0x64 && IO1[62] == 0xFF && IO1[63] == 0xFF);
    { int left = 2; for (int dev = 8; left; dev++) { IO1[rwRegScratch] = (uint8_t)dev; TDrive_ProbeStep(); left = IO1[rwRegScratch]; } }
    check("banner registers: and the probe's numbers when it ends", IO1[62] == 8 && IO1[63] == 9);
    g_fs_probes = fs_probes0;                               // (the extra PreStart is not counted by the checks below)
    {
        uint8_t img[64]; memset(img, 0x55, sizeof img); memcpy(img + 20, "TDUNITS:", 8); img[28] = img[29] = 0;
        vio->vd.unit[1].present = 0; TD_BannerUnits(img, sizeof img, false); vio->vd.unit[1].present = 1;
        check("banner bytes: an absent unit is $FE", img[28] == 0xFF && img[29] == 0xFE && img[27] == ':' && img[30] == 0x55);
        uint8_t old[64]; memset(old, 0x55, sizeof old); memcpy(old + 20, "TDUNITS", 7);   // no tag (an older image): untouched
        uint8_t ref[64]; memcpy(ref, old, sizeof ref); TD_BannerUnits(old, sizeof old, false);
        check("banner bytes: an image without the tag is left alone", memcmp(old, ref, sizeof ref) == 0);
        memset(img, 0, sizeof img); memcpy(img + 55, "TDUNITS:", 8); TD_BannerUnits(img, sizeof img, false);   // tag at the very end: no room
        check("banner bytes: a tag with no room for the two bytes is ignored", img[62] == ':' && img[63] == 0);
        vio->vd.unit[0].present = vio->vd.unit[1].present = 0; memset(img, 0, sizeof img); memcpy(img, "TDUNITS:", 8);
        TD_BannerUnits(img, sizeof img, false); vio->vd.unit[0].present = vio->vd.unit[1].present = 1;
        check("banner bytes: neither unit present ($FE $FE: NOSD NOUSB)", img[8] == 0xFE && img[9] == 0xFE);
    }
    check("pre-start probed SD and USB", g_fs_probes == 2);
    InitHndlr_TDrive();
    check("handler start does no storage access", g_fs_probes == 2);
    check("init allocated the mailbox", vio != NULL);
    check("erased EEPROM -> default device numbers 8/9", vio->vd.dev[0] == 8 && vio->vd.dev[1] == 9);
    check("handler table entry named", strcmp(IOHndlr_TDrive.Name, "TDrive KERNAL") == 0 && IOHndlr_TDrive.IO1Hndlr && IOHndlr_TDrive.IO2Hndlr && IOHndlr_TDrive.PollingHndlr);

    // IO1 reads of unmapped registers must not drive the bus
    g_bus_out = 0x77; IO1Hndlr_TDrive(0x40, true);
    check("unmapped IO1 register left alone", g_bus_out == 0x77);

    // the mailbox lives at $DE10; the ACIA range below it is not ours
    g_bus_out = 0x77; IO1Hndlr_TDrive(0x00, true); IO1Hndlr_TDrive(0x03, true); IO1Hndlr_TDrive(0x07, true); IO1Hndlr_TDrive(0x08, true);
    IO1Hndlr_TDrive(TD_MboxBase + 11, true);
    check("mailbox is not mapped at $DE00-$DE07 or past $DE1A", g_bus_out == 0x77);
    g_bus_in = 0x42; IO1Hndlr_TDrive(0x00, false);
    check("a write to $DE00 does not touch the mailbox", vioHot.arg != 0x42 && !vioHot.pending);

    // combined TDrive+SwiftLink handler
    check("combined entry named and fully wired", strcmp(IOHndlr_TDriveSwift.Name, "TDrive+SwiftLink") == 0 && strlen(IOHndlr_TDriveSwift.Name) < IOHNameLength
          && IOHndlr_TDriveSwift.IO2Hndlr == IO2Hndlr_TDrive && IOHndlr_TDriveSwift.CycleHndlr == CycleHndlr_SwiftLink);
    for (int a : {0x00, 0x01, 0x02, 0x03, 0x07, 0x0F}) { g_sw_last = 0xEE; IOHndlr_TDriveSwift.IO1Hndlr(a, true); check("ACIA offset goes to SwiftLink", g_sw_last == a); }
    g_sw_io1 = 0; g_bus_in = 0x31; IOHndlr_TDriveSwift.IO1Hndlr(TD_MboxBase + VIO_ARG, false);
    check("mailbox offset goes to TDrive, not SwiftLink", g_sw_io1 == 0 && vioHot.arg == 0x31);
    IOHndlr_TDriveSwift.InitHndlr(); IOHndlr_TDriveSwift.PollingHndlr();
    check("init and polling run both handlers", g_sw_init == 1 && g_sw_poll == 1);
    EEPROM.write(eepAdNextIOHndlr, IOH_None);
    check("remap: default Special IO not TDrive -> SwiftLink program stays plain", TDriveSwift_Remap(IOH_Swiftlink) == IOH_Swiftlink);
    EEPROM.write(eepAdNextIOHndlr, IOH_TDrive);
    check("remap: default TDrive -> SwiftLink program gets the combined handler", TDriveSwift_Remap(IOH_Swiftlink) == IOH_TDriveSwift);
    EEPROM.write(eepAdNextIOHndlr, IOH_TDriveSwift);
    check("remap: default TDrive+SwiftLink too", TDriveSwift_Remap(IOH_Swiftlink) == IOH_TDriveSwift);
    check("remap: other handlers pass through", TDriveSwift_Remap(IOH_Other) == IOH_Other && TDriveSwift_Remap(IOH_None) == IOH_None);
    check("remap: default TDrive+SwiftLink -> REU programs get TDrive+REU", TDriveSwift_Remap(IOH_REU) == IOH_TDriveREU);
    EEPROM.write(eepAdNextIOHndlr, IOH_TDrive);
    check("remap: default TDrive -> REU programs get TDrive+REU", TDriveSwift_Remap(IOH_REU) == IOH_TDriveREU);
    EEPROM.write(eepAdNextIOHndlr, IOH_TDriveREU);
    check("remap: default TDrive+REU -> REU programs keep it, SwiftLink programs get TDrive+SwiftLink",
          TDriveSwift_Remap(IOH_REU) == IOH_TDriveREU && TDriveSwift_Remap(IOH_Swiftlink) == IOH_TDriveSwift
          && TDriveSwift_Remap(IOH_Other) == IOH_Other);
    EEPROM.write(eepAdNextIOHndlr, IOH_TDriveAgent);
    check("remap: default TDrive Agent -> TDrive Config runs with it, REU / SwiftLink programs keep theirs (no combined agent handlers)",
          TDriveSwift_Remap(IOH_TDrive) == IOH_TDriveAgent && TDriveSwift_Remap(IOH_REU) == IOH_REU
          && TDriveSwift_Remap(IOH_Swiftlink) == IOH_Swiftlink);
    check("the agent is a TDrive handler but serves no KERNAL", TD_IsHandler(IOH_TDriveAgent) && !TD_IsKernalHandler(IOH_TDriveAgent)
          && TD_IsKernalHandler(IOH_TDriveREU));
    check("TDrive Agent named and wired on the TR+", strcmp(IOHndlr_TDriveAgent.Name, "TDrive Agent") == 0
          && IOHndlr_TDriveAgent.IO1Hndlr == IO1Hndlr_TDriveAgent && IOHndlr_TDriveAgent.IO2Hndlr == IO2Hndlr_TDriveAgent);
    EEPROM.write(eepAdNextIOHndlr, IOH_None);
    check("remap: default not TDrive -> REU program stays plain", TDriveSwift_Remap(IOH_REU) == IOH_REU);

    // TDrive+REU: the drive and the full REU, no SwiftLink
    check("TDrive+REU named and wired", strcmp(IOHndlr_TDriveREU.Name, "TDrive+REU") == 0 && strlen(IOHndlr_TDriveREU.Name) < IOHNameLength
          && IOHndlr_TDriveREU.IO1Hndlr == IO1Hndlr_TDrive && IOHndlr_TDriveREU.IO2Hndlr == IO2Hndlr_TDriveREU
          && IOHndlr_TDriveREU.CycleHndlr == nullptr && IOHndlr_TDriveSwiftREU.IO2Hndlr == IO2Hndlr_TDriveREU);
    {
        g_sw_io1 = 0; g_bus_out = 0x77; IOHndlr_TDriveREU.IO1Hndlr(0x02, true);
        g_bus_in = 0x32; IOHndlr_TDriveREU.IO1Hndlr(TD_MboxBase + VIO_ARG, false);
        check("TDrive+REU: $DE00-$DE0F unanswered, the mailbox at $DE10", g_sw_io1 == 0 && g_bus_out == 0x77 && vioHot.arg == 0x32);
        g_order.clear(); g_sw_init = 0; g_sw_poll = 0; fSpecialBtnChange = nullptr;
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnAutoLaunch;
        IOHndlr_TDriveREU.InitHndlr();
        check("TDrive+REU init: REU, no SwiftLink, alt button stays 'save REU'", g_order == "R" && g_sw_init == 0 && fSpecialBtnChange == &SpecialBtn_REU);
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnNone;
        IOHndlr_TDriveREU.InitHndlr();
        check("TDrive+REU init: alt button 'None' -> TDrive disk switching", fSpecialBtnChange == &SpecialBtn_TDrive);
        IO1[rwRegPwrUpDefaults2] = 0;
        g_order.clear(); IOHndlr_TDriveREU.PollingHndlr();
        check("TDrive+REU polls the REU and the drive, not SwiftLink", g_order == "r" && g_sw_poll == 0);
        fBusSnoop = &KernalCheck; g_reu_xfer = 0;
        g_bus_in = 0x80; IOHndlr_TDriveREU.IO2Hndlr(0x01, false);
        check("TDrive+REU: $FF00-armed REU command keeps KernalCheck behind our snoop", fBusSnoop == &TDREU_Snoop);
        check("TDrive+REU: the $FF00 write starts the transfer, KernalCheck back", fBusSnoop(0xff00, false) && g_reu_xfer == 1 && fBusSnoop == &KernalCheck);
        fBusSnoop = nullptr;
    }

    // combined TDrive+Swift+REU handler
    check("REU combo named and wired", strcmp(IOHndlr_TDriveSwiftREU.Name, "TDrive+Swift+REU") == 0 && strlen(IOHndlr_TDriveSwiftREU.Name) < IOHNameLength
          && IOHndlr_TDriveSwiftREU.IO1Hndlr == IO1Hndlr_TDriveSwift && IOHndlr_TDriveSwiftREU.CycleHndlr == CycleHndlr_SwiftLink);
    g_sw_last = 0xEE; IOHndlr_TDriveSwiftREU.IO1Hndlr(0x02, true);
    check("REU combo: ACIA offsets go to SwiftLink", g_sw_last == 0x02);
    {
        int bad = 0;
        for (int a = 0; a < 0x80; a++) { g_reu_last = 0xEE; g_bus_out = 0x77; IOHndlr_TDriveSwiftREU.IO2Hndlr((uint8_t)a, true); if (g_reu_last != a) bad++; }
        check("REU combo: $DF00-$DF7F go to the REU", bad == 0);
        g_reu_io2 = 0;
        for (int a = 0; a < VIO_WIN; a++) { g_bus_in = (uint8_t)(a ^ 0x5A); IOHndlr_TDriveSwiftREU.IO2Hndlr((uint8_t)(VIO_WIN_OFS + a), false); }
        for (int a = 0; a < VIO_WIN; a++) { IOHndlr_TDriveSwiftREU.IO2Hndlr((uint8_t)(VIO_WIN_OFS + a), true); if (g_bus_out != (a ^ 0x5A)) bad++; }
        check("REU combo: $DF80-$DFFF are the TDrive window, the REU never sees them", bad == 0 && g_reu_io2 == 0);
        check("window index 0 is $DF80", wr_(0) == 0x5A && vioHot.window[0] == 0x5A);
        g_bus_out = 0x77; IO2Hndlr_TDrive(0x00, true); IO2Hndlr_TDrive(0x7F, true);
        check("plain TDrive leaves $DF00-$DF7F unanswered", g_bus_out == 0x77);
        g_bus_in = 0x99; IO2Hndlr_TDrive(0x10, false);
        check("a write to $DF10 does not reach the window", vioHot.window[0x10] == (0x10 ^ 0x5A));
    }
    // init order: SwiftLink, REU, TDrive (TDrive re-stages the KERNAL hook and may take the alt button after the REU)
    g_order.clear(); g_sw_init = 0; fSpecialBtnChange = nullptr;
    IO1[rwRegPwrUpDefaults2] = rpud2AltBtnAutoLaunch;
    IOHndlr_TDriveSwiftREU.InitHndlr();
    check("REU combo init: SwiftLink before REU", g_sw_init == 1 && g_order == "R");
    check("REU combo init: alt button stays 'save REU' when the setting is not None", fSpecialBtnChange == &SpecialBtn_REU);
    IO1[rwRegPwrUpDefaults2] = rpud2AltBtnNone;
    IOHndlr_TDriveSwiftREU.InitHndlr();
    check("REU combo init: alt button 'None' -> TDrive disk switching", fSpecialBtnChange == &SpecialBtn_TDrive);
    IO1[rwRegPwrUpDefaults2] = 0;
    g_order.clear(); g_sw_poll = 0; IOHndlr_TDriveSwiftREU.PollingHndlr();
    check("REU combo polls all three", g_sw_poll == 1 && g_order == "r");
    // the bus-snoop hook: KernalCheck must keep serving the KERNAL through every REU command
    {
        fBusSnoop = &KernalCheck; g_reu_xfer = 0;
        auto cmd = [](uint8_t v) { g_bus_in = v; IOHndlr_TDriveSwiftREU.IO2Hndlr(0x01, false); };
        g_bus_in = 0x12; IOHndlr_TDriveSwiftREU.IO2Hndlr(0x02, false);
        check("REU register write that starts nothing leaves KernalCheck", fBusSnoop == &KernalCheck);
        cmd(0x90);
        check("immediate REU command: transfer, KernalCheck back", g_reu_xfer == 1 && fBusSnoop == &KernalCheck);
        cmd(0x80);
        check("$FF00-armed REU command: our snoop, not the REU's", fBusSnoop == &TDREU_Snoop);
        g_kc = 0;
        check("armed: other cycles still go to KernalCheck", !fBusSnoop(0xE000, true) && !fBusSnoop(0xff00, true) && g_kc == 2 && g_reu_xfer == 1);
        check("armed: the $FF00 write starts the transfer", fBusSnoop(0xff00, false) && g_reu_xfer == 2);
        check("after the trigger KernalCheck is back", fBusSnoop == &KernalCheck);
        cmd(0x80); cmd(0x80);
        check("armed twice: still our snoop", fBusSnoop == &TDREU_Snoop);
        cmd(0x90);
        check("armed, then an immediate command: KernalCheck back", fBusSnoop == &KernalCheck && g_reu_xfer == 3);
        cmd(0x80); fBusSnoop(0xff00, false);
        check("re-arm after a trigger works", fBusSnoop == &KernalCheck && g_reu_xfer == 4);
        fBusSnoop = nullptr;
    }
    EEPROM.write(eepAdNextIOHndlr, IOH_TDriveSwiftREU);
    check("remap: default TDrive+Swift+REU -> SwiftLink programs get it, REU programs the full REU of TDrive+REU",
          TDriveSwift_Remap(IOH_Swiftlink) == IOH_TDriveSwiftREU && TDriveSwift_Remap(IOH_REU) == IOH_TDriveREU);
    check("remap: default TDrive+Swift+REU, others pass through", TDriveSwift_Remap(IOH_Other) == IOH_Other && TDriveSwift_Remap(IOH_None) == IOH_None);
    check("TD_IsHandler covers the four TDrive Special IOs", TD_IsHandler(IOH_TDrive) && TD_IsHandler(IOH_TDriveSwift) && TD_IsHandler(IOH_TDriveSwiftREU)
          && TD_IsHandler(IOH_TDriveREU)
          && !TD_IsHandler(IOH_REU) && !TD_IsHandler(IOH_Swiftlink));
    EEPROM.write(eepAdNextIOHndlr, 0xFF);
    memset(EEPROM.m + eepAdTDriveDevs, 0xFF, 2);

    // nothing mounted: LOAD"$" lists the SD card
    int rc; std::string d = fast_load(8, "$", &rc);
    check("host directory listing (SD, nothing mounted)", rc == 0 && d.find("\"GAME.D64\"") != std::string::npos
          && d.find("\"SUB\"") != std::string::npos && d.find("\"SD:/") != std::string::npos);
    check("dot files hidden", d.find(".HIDDEN") == std::string::npos);
    check("over-long names listed by their alias", d.find("AVERYLONGFILENAME") == std::string::npos && d.find("\"AVERYLON^AME.PRG\"") != std::string::npos);

    // ---- aliases for host names the C64 can't use as they are (docs/DESIGN.md 44) ----
    check("alias of a long folder name", d.find("\"LONG FOLDER^NAME\"") != std::string::npos);
    cmd15("CD:LONG FOLDER^NAME");
    check("CD: by the folder's alias", status15() == "00, OK,00,00\r" && std::string(tdUnit[0].cwd) == "/Long Folder With A Long Name");
    d = fast_load(8, "$");
    auto count = [](const std::string &s, const std::string &w) { int n = 0; for (size_t p = s.find(w); p != std::string::npos; p = s.find(w, p + 1)) n++; return n; };
    check("listing shows both sides by alias", d.find("\"THE-PU^SIDE1.D64\"") != std::string::npos && d.find("\"THE-PU^SIDE2.D64\"") != std::string::npos);
    check("... a name with a comma as A^B.PRG", d.find("\"A^B.PRG\"") != std::string::npos);
    check("... two long names with the same alias: neither is listed", d.find("COLLID^SIDE1") == std::string::npos);
    check("... an alias equal to a real name: only the real file is listed", count(d, "\"SHORTNAM^ONE.PRG\"") == 1);
    check("LOAD by alias reads the host file", fast_load(8, "A^B.PRG", &rc) == std::string("\x01\x08") + "comma" && rc == 0);
    check("... a pattern finds it by alias", fast_load(8, "A^B*", &rc) == std::string("\x01\x08") + "comma" && rc == 0);
    check("... the real name wins over an alias", fast_load(8, "SHORTNAM^ONE.PRG", &rc) == std::string("\x01\x08") + "real" && rc == 0);
    fast_load(8, "COLLID^SIDE1.PRG", &rc); check("... a dropped alias is not found (62)", rc == 4 && status15().rfind("62,", 0) == 0);
    cmd15("MD:A^B.PRG"); check("MD: on an alias is 63", status15().rfind("63,", 0) == 0);
    cmd15("S:DELETE-ME-^X.D64"); check("S: deletes an image file by its alias", status15().rfind("01,", 0) == 0
          && !fs_::exists(SD.root / "Long Folder With A Long Name" / "Delete-Me-Long-Image-Name-x.d64"));
    cmd15("CD:THE-PU^SIDE1.D64");
    check("CD: mounts an image by its alias", status15() == "00, OK,00,00\r" && tdUnit[0].mounted
          && std::string(tdUnit[0].imgName) == "The-Pumpkins-Breadbin-of-Horror-side1.D64");
    check("... its listing", fast_load(8, "$").find("PUMPKINS1") != std::string::npos);
    { std::ifstream f(SD.root / ".tdrive"); std::string s((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
      check("... the sidecar holds the host path", s == "/Long Folder With A Long Name/The-Pumpkins-Breadbin-of-Horror-side1.D64"); }
    d = fast_load(8, "$/LONG FOLDER^NAME/THE-PU^SIDE2.D64");
    check("listing by an alias path", d.find("PUMPKINS2") != std::string::npos && d.find("\"SIDE2\"") != std::string::npos);
    check("... and the selection is back (side 1, by its host name)", tdUnit[0].mounted && std::string(tdUnit[0].imgName) == "The-Pumpkins-Breadbin-of-Horror-side1.D64"
          && fast_load(8, "$").find("PUMPKINS1") != std::string::npos);
    check("LOAD through an alias path", fast_load(8, "/LONG FOLDER^NAME/THE-PU^SIDE2.D64/SIDE2", &rc) == std::string("\x01\x08") + "side two" && rc == 0);
    cmd15("CD:/"); status15();
    d = fast_load(8, "$");

    // mount via CD: through the byte-level bus
    cmd15("CD:GAME.D64");
    check("CD:GAME.D64 ok", status15() == "00, OK,00,00\r");
    d = fast_load(8, "$");
    check("mounted image listing", d.find("GAMEDISK") != std::string::npos && d.find("\"HELLO\"") != std::string::npos);
    std::string h = fast_load(8, "HELLO", &rc);
    check("fast load from the mounted image matches", rc == 0 && h == hello_expect);

    // save, then let the idle flush run
    std::string payload(3000, 'Q');
    check("fast save ok", fast_save(8, "NEWFILE", payload) == 0);
    std::string back = fast_load(8, "NEWFILE", &rc);
    check("saved file reads back", rc == 0 && back.size() == payload.size() + 2 && back.substr(2) == payload);

    // ---- DMA LOAD (VIO_FLOAD_DMA, docs/DESIGN.md 49): the same bytes, written into C64 RAM by DMA in parts ----
    {
        std::string big(5000, 0); for (size_t i = 0; i < big.size(); i++) big[i] = (char)(i * 7 + i / 251);
        check("DMA LOAD: a 5000-byte file saved", fast_save(8, "DMAFILE", big) == 0);
#ifndef Fab04_TDriveDMALoad
        memset(g_c64_ram, 0x55, sizeof g_c64_ram); g_dma_writes = 0;
        int end0 = dma_load(8, "DMAFILE", -1, &rc);
        check("DMA LOAD off (no Fab04_TDriveDMALoad): the KERNAL's FLOAD_DMA requests get window blocks, no DMA",
              rc == 0 && end0 == 0x0801 + 5000 && memcmp(g_c64_ram + 0x0801, big.data(), big.size()) == 0 && g_dma_writes == 0);
        g_dma_ram_reads = 0; int parts = -1, sts;
        memcpy(g_c64_ram + 0x3000, big.data(), big.size());
        check("DMA SAVE off: every VIO_FSAVE_DMA answered 1 (window blocks), the file right, no DMA",
              dma_save(8, "DMASAVE", 0x3000, 0x3000 + 5000, &parts) == 0 && parts == 0 && g_dma_ram_reads == 0 && g_dma_writes == 0
              && fast_load(8, "DMASAVE", &rc).substr(2) == big);
        check("DMA VERIFY off: VIO_FVERIFY_OPEN not mine (the KERNAL's stock VERIFY)", dma_verify(8, "DMAFILE", -1, &rc, &sts) == -3);
        check("... and the drive still answers", fast_load(8, "DMAFILE", &rc).substr(2) == big);
        cmd15("S:DMASAVE"); status15();
#else
        memset(g_c64_ram, 0x55, sizeof g_c64_ram); g_dma_writes = 0;
        int end = dma_load(8, "DMAFILE", -1, &rc);
        check("DMA LOAD: $0801 + 5000, the end pointer written by DMA", rc == 0 && end == 0x0801 + 5000);
        check("... every byte in RAM, nothing after it", memcmp(g_c64_ram + 0x0801, big.data(), big.size()) == 0 && g_c64_ram[0x0801 + 5000] == 0x55);
        check("... in 2 KB parts: three data writes and three pointer writes", g_dma_writes == 6);
        memset(g_c64_ram, 0x55, sizeof g_c64_ram); g_dma_writes = 0;
        end = dma_load(8, "DMAFILE", 0xCE00, &rc);                     // over $D000-$DFFF: DMA up to $CFFF, the window there, DMA from $E000
        bool same = true; for (size_t i = 0; i < big.size(); i++) same = same && g_c64_ram[0xCE00 + i] == (uint8_t)big[i];
        check("... loaded at $CE00 across I/O: all bytes, end right", end == 0xCE00 + 5000 && same);
        check("... DMA below $D000 and from $E000 only (2 parts + pointers)", g_dma_writes == 4);
        memset(g_c64_ram, 0x55, sizeof g_c64_ram); g_dma_writes = 0;
        end = dma_load(8, "DMAFILE", 0x0100, &rc);                     // the stack page: the window first, DMA from $0200
        same = true; for (size_t i = 0; i < big.size(); i++) same = same && g_c64_ram[0x0100 + i] == (uint8_t)big[i];
        check("... loaded at $0100: the window below $0200, then DMA", end == 0x0100 + 5000 && same && g_dma_writes == 6);
        {   // the screen blanked, sprites off (q4k): the held bus reads as $FFFF and KernalCheck takes every cycle (DESIGN 62)
            bool (*was)(uint16_t, bool) = fBusSnoop;
            fBusSnoop = &KernalCheck; g_kc_takes_kernal = true; g_blank_bus = true; g_close_fail = 0;
            memset(g_c64_ram, 0x55, sizeof g_c64_ram);
            int e = dma_load(8, "DMAFILE", -1, &rc);
            check("DMA LOAD with a blank screen: the release is not held up by KernalCheck",
                  rc == 0 && e == 0x0801 + 5000 && g_close_fail == 0 && memcmp(g_c64_ram + 0x0801, big.data(), big.size()) == 0);
            check("... and KernalCheck is hooked again afterwards", fBusSnoop == &KernalCheck);
            check("... the stub's CloseDMA before #106 fails there (the test can see the bug)", !CloseDMA_pre106() && g_close_fail == 1);
            g_blank_bus = false; g_kc_held = 0; g_kc = 0;
            memset(g_c64_ram, 0x55, sizeof g_c64_ram);
            e = dma_load(8, "DMAFILE", -1, &rc);
            check("DMA LOAD: KernalCheck sees none of the held cycles (no Skoe sense on the floating bus, DESIGN 68)",
                  rc == 0 && e == 0x0801 + 5000 && g_kc_held == 0 && g_kc > 0 && fBusSnoop == &KernalCheck);
            check("... nothing written past the file (the guard byte stays $55)", g_c64_ram[0x0801 + 5000] == 0x55 && g_c64_ram[0xBFFF] == 0x55);
            g_kc_held = 0;
            PerformDMA(DMA_WRITE, 0x4000, (uint8_t *)big.data(), 16, DMA_ADDR_INCREMENT); CloseDMA();
            check("... a DMA without the glue's snoop does hand them to KernalCheck (the test can see the bug)", g_kc_held > 0);
            g_kc_takes_kernal = false; g_blank_bus = false; fBusSnoop = was;
        }
        g_dma_wfail = true;
        check("... a failed DMA answers not mine (the KERNAL reports an error)", dma_load(8, "DMAFILE", -1, &rc) == -2);
        g_dma_wfail = false;
        check("... and the channel is closed: the next LOAD works", dma_load(8, "DMAFILE", -1, &rc) == 0x0801 + 5000);
        std::string w = fast_load(8, "DMAFILE", &rc);
        check("... the window LOAD (VIO_FLOAD_BLK) is unchanged", rc == 0 && w.substr(2) == big);

        // ---- DMA SAVE and VERIFY (VIO_FSAVE_DMA, VIO_FVERIFY_OPEN, docs/DESIGN.md 51): PerformDMA reads of C64 RAM ----
        int parts = -1, sts = 0;
        memset(g_c64_ram, 0x55, sizeof g_c64_ram); memcpy(g_c64_ram + 0x3000, big.data(), big.size());
        g_dma_ram_reads = 0; g_dma_writes = 0;
        check("DMA SAVE: $3000 + 5000 saved", dma_save(8, "DMASAVE", 0x3000, 0x3000 + 5000, &parts) == 0);
        check("... in three 2 KB DMA parts, each reading the pointers and the bytes and writing $AC/$AD",
              parts == 3 && g_dma_ram_reads == 3 * 2 + 1 && g_dma_writes == 3);
        std::string s = fast_load(8, "DMASAVE", &rc);
        check("... the file reads back (address and bytes)", rc == 0 && s.size() == 5002 && s[0] == 0x00 && s[1] == 0x30 && s.substr(2) == big);
        memcpy(g_c64_ram + 0xCE00, big.data(), 0x200);
        check("DMA SAVE from $CE00 over $D000: DMA below, the window from $D000",
              dma_save(8, "DMASAVE2", 0xCE00, 0xD100, &parts) == 0 && parts == 1);
        cmd15("S:DMASAVE2"); status15();
        g_dma_rfail = true;
        check("DMA SAVE with failing DMA reads: the window instead, the file right",
              dma_save(8, "DMASAVE3", 0x3000, 0x3000 + 5000, &parts) == 0 && parts == 0 && fast_load(8, "DMASAVE3", &rc).substr(2) == big);
        g_dma_rfail = false;
        cmd15("S:DMASAVE3"); status15();
        g_dma_wfail = true;
        check("DMA SAVE whose pointer write fails: abandoned, not mine (DEVICE NOT PRESENT)", dma_save(8, "DMASAVE4", 0x3000, 0x3000 + 5000) == -2);
        g_dma_wfail = false;
        check("... and the next SAVE works", dma_save(8, "DMASAVE5", 0x3000, 0x3000 + 5000) == 0 && fast_load(8, "DMASAVE5", &rc).substr(2) == big);
        cmd15("S:DMASAVE4,DMASAVE5"); status15();

        g_dma_writes = 0;
        check("DMA VERIFY: same bytes, end right, no VERIFY ERROR", dma_verify(8, "DMASAVE", -1, &rc, &sts) == 0x3000 + 5000 && !(sts & 0x10));
        check("... RAM is not written, only the pointer ($AE/$AF) per part", g_dma_writes == 3 && memcmp(g_c64_ram + 0x3000, big.data(), big.size()) == 0);
        g_c64_ram[0x3000 + 4321] ^= 0x80;
        check("... one byte changed: ST $10 (VERIFY ERROR), still to the end", dma_verify(8, "DMASAVE", -1, &rc, &sts) == 0x3000 + 5000 && (sts & 0x10));
        g_c64_ram[0x3000 + 4321] ^= 0x80;
        memcpy(g_c64_ram + 0x5000, big.data(), big.size());
        check("... secondary address 0: compared at $C3/$C4", dma_verify(8, "DMASAVE", 0x5000, &rc, &sts) == 0x5000 + 5000 && !(sts & 0x10));
        check("... a file reaching $D000 or more: not mine (the stock VERIFY)", dma_verify(8, "DMASAVE", 0xD000 - 4999, &rc, &sts) == -3);
        check("... from $0100: not mine", dma_verify(8, "DMASAVE", 0x0100, &rc, &sts) == -3);
        check("... not found: 4 (FILE NOT FOUND, as for a LOAD)", dma_verify(8, "NOFILE", -1, &rc, &sts) == -1 && rc == 4);
        g_dma_wfail = true;
        check("... a failed pointer write: not mine mid-way (the KERNAL reports an error)", dma_verify(8, "DMASAVE", -1, &rc, &sts) == -2);
        g_dma_wfail = false;
        check("... and LOAD afterwards stores again", dma_load(8, "DMASAVE", 0x7000, &rc) == 0x7000 + 5000 && memcmp(g_c64_ram + 0x7000, big.data(), big.size()) == 0);
        cmd15("S:DMASAVE"); status15();
#endif
        cmd15("S:DMAFILE"); status15();
    }
    g_ms += 1000; PollingHndlr_TDrive();                       // > IMAGE_WRITEBACK_IDLE_MS since last write
    check("dirty flag flushed", !tdUnit[0].wb.Dirty);
    {   // a sync the card fails stays dirty and is tried again after the next idle period (DiskImage/WriteBack.h)
        std::string pay(300, 'w'); int r2;
        check("write-back: a save to retry", fast_save(8, "WBFILE", pay) == 0 && tdUnit[0].wb.Dirty);
        g_sync_fail = true;
        g_ms += 100; PollingHndlr_TDrive();
        check("write-back: nothing synced before the idle period", tdUnit[0].wb.Dirty && !tdUnit[0].wb.FailureReported);
        g_ms += 1000; PollingHndlr_TDrive();
        check("write-back: a failed sync stays dirty and is reported once", tdUnit[0].wb.Dirty && tdUnit[0].wb.FailureReported);
        g_ms += 1000; PollingHndlr_TDrive();
        check("write-back: ... and tried again", tdUnit[0].wb.Dirty && tdUnit[0].wb.FailureReported);
        g_sync_fail = false;
        g_ms += 1000; PollingHndlr_TDrive();
        check("write-back: the card back: synced, the failure cleared", !tdUnit[0].wb.Dirty && !tdUnit[0].wb.FailureReported);
        check("write-back: the file reads back", fast_load(8, "WBFILE", &r2).substr(2) == pay && r2 == 0);
        cmd15("S:WBFILE"); status15();
        g_ms += 1000; PollingHndlr_TDrive();
    }

    // unmount, directory navigation
    cmd15("CD:_");
    d = fast_load(8, "$");
    check("unmounted: back to host listing", d.find("\"SD:/") != std::string::npos);
    cmd15("CD:SUB");  check("CD into SUB", status15() == "00, OK,00,00\r");
    d = fast_load(8, "$");
    check("listing of SUB", d.find("\"SD:/SUB ") != std::string::npos && d.find("\"INNER.D64\"") != std::string::npos);
    cmd15("CD:INNER.D64"); check("mount from subdirectory", status15() == "00, OK,00,00\r");
    cmd15("CD:/"); check("CD:/ unmounts and returns to the root", status15() == "00, OK,00,00\r" && !tdUnit[0].mounted && tdUnit[0].cwd[0] == 0);
    cmd15("CD:SUB"); cmd15("CD:INNER.D64"); status15();
    cmd15("CD:_"); cmd15("CD:.."); d = fast_load(8, "$");
    check("CD:.. returns to root", d.find("\"GAME.D64\"") != std::string::npos);
    cmd15("CD:NOPE.D64"); check("missing image -> 62", status15().rfind("62,FILE NOT FOUND", 0) == 0);
    check("a failed mount creates no file on the card", !fs_::exists(SD.root / "nope.d64") && !fs_::exists(SD.root / "NOPE.D64"));
    { FILE *f = fopen((SD.root / "TINY.D64").c_str(), "wb"); fputs("not an image", f); fclose(f); }
    cmd15("CD:TINY.D64"); check("undersized file -> 74 DRIVE NOT READY", status15().rfind("74,DRIVE NOT READY", 0) == 0);
    check("... and it is left untouched", fs_::file_size(SD.root / "TINY.D64") == 12);

    // USB unit (device 9) is independent
    int nm = call(TD_LISTEN, 9); call(TD_UNLSN);
    check("device 9 present", !(nm & 0x100));
    put_name("$"); int r9 = call(VIO_FLOAD_OPEN, 9, 1);
    check("device 9 lists the USB root", r9 == 0 && wr_(0) == 0x01 && wr_(1) == 0x04);
    while (!(call(VIO_FLOAD_BLK) , r1(VIO_ST) & 0x40)) {}
    call(TD_LISTEN, 9); call(TD_SECOND, 0x6F);
    for (char c : std::string("CD:USB.D64")) call(TD_CIOUT, (uint8_t)c);
    call(TD_UNLSN);
    d = fast_load(9, "$");
    check("device 9 mounted its own image", d.find("USBDISK") != std::string::npos && tdUnit[1].mounted && !tdUnit[0].mounted);

    // foreign device is not ours
    nm = call(TD_LISTEN, 4);
    check("device 4 -> not mine", (nm & 0x100) != 0);

    // ---- device numbers persisted in EEPROM, changeable from BASIC (U0>+CHR$(n)) ----
    cmd15(std::string("U0>") + char(10));                   // OPEN15,8,15,"U0>"+CHR$(10)
    check("U0> wrote unit 0 to EEPROM (10), unit 1 default (0)", EEPROM.m[eepAdTDriveDevs] == 10 && EEPROM.m[eepAdTDriveDevs + 1] == 0);
    nm = call(TD_LISTEN, 8);                                // 8 is now a real-bus device
    check("device 8 -> not mine after renumbering", (nm & 0x100) != 0);
    nm = call(TD_LISTEN, 10); call(TD_UNLSN);
    check("device 10 is the SD unit", !(nm & 0x100));
    prestart();                                     // 'power cycle'
    check("numbers survive a restart (10; USB automatic, the probe gives it 8)", vio->vd.dev[0] == 10 && vio->vd.dev[1] == 8);
    EEPROM.m[eepAdTDriveDevs] = 7; EEPROM.m[eepAdTDriveDevs + 1] = 7;
    prestart();
    check("out-of-range/duplicate stored values fall back to defaults", vio->vd.dev[0] == 8 && vio->vd.dev[1] == 9);
    EEPROM.m[eepAdTDriveDevs] = 12; EEPROM.m[eepAdTDriveDevs + 1] = 12;
    prestart();
    check("duplicate stored values: the first is kept, the second becomes automatic (8)", vio->vd.dev[0] == 12 && vio->vd.dev[1] == 8);

    // ---- image opened in the TR menu is mounted at launch (DriveDirPath ends in '*') ----
    EEPROM.m[eepAdTDriveDevs] = 0xFF; EEPROM.m[eepAdTDriveDevs + 1] = 0xFF;
    fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");     // forget everything remembered so far
    IO1[rWRegCurrMenuWAIT] = rmtSD; strcpy(DriveDirPath, "/SUB/INNER.D64*");
    prestart();
    check("menu image on SD auto-mounted on unit 0 in its folder", tdUnit[0].mounted && !tdUnit[1].mounted && strcmp(tdUnit[0].cwd, "/SUB") == 0 && vio->vd.unit[0].disk);
    check("auto-mounted image is listed", fast_load(8, "$").find("\"") != std::string::npos);
    cmd15("CD:/"); check("CD:/ then unmounts it", status15() == "00, OK,00,00\r" && !tdUnit[0].mounted && tdUnit[0].cwd[0] == 0);
    IO1[rWRegCurrMenuWAIT] = rmtUSBDrive; strcpy(DriveDirPath, "/USB.D64*");
    prestart();
    check("menu image on USB auto-mounted on unit 1", tdUnit[1].mounted && !tdUnit[0].mounted && fast_load(9, "$").find("USBDISK") != std::string::npos);
    IO1[rWRegCurrMenuWAIT] = rmtSD; strcpy(DriveDirPath, "/GONE.D64*");
    prestart();
    check("missing image: no mount, no stray cwd, no file created", !tdUnit[0].mounted && tdUnit[0].cwd[0] == 0 && !fs_::exists(SD.root / "GONE.D64"));
    check("... the USB unit still restores its own remembered image", tdUnit[1].mounted);

    // ---- remembered mounts (/.tdrive sidecar on each unit's own card) ----
    fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");
    IO1[rWRegCurrMenuWAIT] = rmtTeensy; strcpy(DriveDirPath, "/");
    cmd15("CD:SUB"); cmd15("CD:INNER.D64"); status15();                               // fresh unit 0 state after the last PreStart
    check("a mount writes the dot-file sidecar", fs_::exists(SD.root / ".tdrive"));
    { std::ifstream f(SD.root / ".tdrive"); std::string t((std::istreambuf_iterator<char>(f)), {}); check("sidecar holds the image path", t == "/sub/inner.d64"); }
    check("sidecar is not in the host listing", (cmd15("CD:_"), fast_load(8, "$").find(".TDRIVE") == std::string::npos));
    check("unmounting removes the sidecar", !fs_::exists(SD.root / ".tdrive"));
    cmd15("CD:/"); cmd15("CD:GAME.D64"); status15();
    prestart();                                                                  // power cycle, launched from a non-disk menu
    check("restart re-mounts the remembered SD image", tdUnit[0].mounted && tdUnit[0].cwd[0] == 0 && fast_load(8, "$").find("GAMEDISK") != std::string::npos);
    check("... and the USB unit has none (never mounted since reset)", !tdUnit[1].mounted);
    IO1[rWRegCurrMenuWAIT] = rmtSD; strcpy(DriveDirPath, "/SUB/INNER.D64*");
    prestart();
    check("a menu image beats the remembered one, and becomes the remembered one", strcmp(tdUnit[0].cwd, "/SUB") == 0 && tdUnit[0].mounted);
    IO1[rWRegCurrMenuWAIT] = rmtTeensy;
    prestart();
    check("... on the following restart too", strcmp(tdUnit[0].cwd, "/SUB") == 0 && tdUnit[0].mounted);
    // an REU Special IO frees the menu's listing ahead of TDrive's PreStart, which resets the menu source and DriveDirPath
    // (0.9.0.55-0.9.0.57 then mounted the remembered image instead of the one launched from)
    cmd15("CD:/"); cmd15("CD:GAME.D64"); status15();                             // remembered: GAME.D64 in the root
    IO1[rWRegCurrMenuWAIT] = rmtSD; strcpy(DriveDirPath, "/SUB/INNER.D64*");
    g_reu_free = true; prestart(); g_reu_free = false;
    check("REU Special IO: the menu image is mounted although the listing was freed first", strcmp(tdUnit[0].cwd, "/SUB") == 0 && tdUnit[0].mounted
          && fast_load(8, "$").find("GAMEDISK") == std::string::npos);
    IO1[rWRegCurrMenuWAIT] = rmtTeensy; strcpy(DriveDirPath, "/");
    fs_::remove(SD.root / "SUB" / "INNER.D64");
    prestart();
    check("remembered image deleted: starts unmounted, cwd reset", !tdUnit[0].mounted && tdUnit[0].cwd[0] == 0 && !fs_::exists(SD.root / ".tdrive"));

    // ---- D71 / D81 images and paths in names ----
    EEPROM.m[eepAdTDriveDevs] = 0xFF; EEPROM.m[eepAdTDriveDevs + 1] = 0xFF;
    IO1[rWRegCurrMenuWAIT] = rmtTeensy; strcpy(DriveDirPath, "/");
    prestart();
    cmd15("CD:/"); status15();
    cmd15("CD:BIG.D81"); check("D81 mounts", status15() == "00, OK,00,00\r" && tdUnit[0].mounted && tdUnit[0].d.fmt == D64_FMT_D81 && tdUnit[0].d.tracks == 80);
    check("D81 listing", fast_load(8, "$").find("BIGDISK") != std::string::npos);
    check("fast load from a D81", fast_load(8, "H81", &rc) == std::string("\x01\x08") + "d81!" && rc == 0);
    check("fast save to a D81", fast_save(8, "SAVED81", std::string(5000, 'R')) == 0);
    g_ms += 1000; PollingHndlr_TDrive();
    cmd15("CD:/");
    d = fast_load(8, "$/TWO.D71");
    check("LOAD\"$/TWO.D71\" lists the D71 and leaves nothing mounted", d.find("TWODISK") != std::string::npos && !tdUnit[0].mounted && tdUnit[0].cwd[0] == 0);
    check("... and the sidecar was not touched by the temporary mount", !fs_::exists(SD.root / ".tdrive"));
    d = fast_load(8, "$==/TWO.D71");
    check("LOAD\"$==/TWO.D71\" mounts it for good", d.find("TWODISK") != std::string::npos && tdUnit[0].mounted && tdUnit[0].d.fmt == D64_FMT_D71 && fs_::exists(SD.root / ".tdrive"));
    cmd15("CD:/");
    check("... 1328 blocks free on a blank 1571 side-by-side count", d.find("BLOCKS FREE") != std::string::npos);
    check("path through an image: LOAD\"/BIG.D81/H81\"", fast_load(8, "/BIG.D81/H81", &rc) == std::string("\x01\x08") + "d81!" && rc == 0 && tdUnit[0].d.fmt == D64_FMT_D81);
    check("a saved D81 file is on the image after the flush (reopen)", (cmd15("CD:/"), cmd15("CD:BIG.D81"), fast_load(8, "SAVED81", &rc).size() == 5002));
    cmd15("CD:/"); status15();
    cmd15("CD:BAD.D64"); check("an image with an error table mounts, the table is kept (it marks a sector bad)", status15() == "00, OK,00,00\r" && tdUnit[0].errTab && tdUnit[0].d.errtab);
    check("LOAD of a file starting on a bad sector fails", fast_load(8, "BADF", &rc).empty() && rc == 4);
    check("... the error channel names the code and sector", status15() == "23,READ ERROR,17,00\r");
    check("a file on good sectors of the same image loads", fast_load(8, "GOODF", &rc) == std::string("\x01\x08") + "good" && rc == 0 && status15() == "00, OK,00,00\r");
    cmd15("CD:/"); check("unmount drops the table", status15() == "00, OK,00,00\r" && !tdUnit[0].errTab);
    cmd15("CD:OKTAB.D64"); check("an all-OK error table is not kept", status15() == "00, OK,00,00\r" && tdUnit[0].mounted && !tdUnit[0].errTab);
    check("... and the image lists", fast_load(8, "$").find("OKTAB") != std::string::npos);
    cmd15("CD:/"); status15();
    cmd15("UI"); check("UI answers 73", status15().rfind("73,", 0) == 0);
    cmd15("CD:/"); status15();

    // ---- plain files on the card with nothing mounted ----
    { FILE *f = fopen((SD.root / "plain.prg").c_str(), "wb"); fputs("\x01\x08" "plain program", f); fclose(f); }
    check("LOAD\"PLAIN.PRG\" reads a plain file from the card", fast_load(8, "PLAIN.PRG", &rc) == std::string("\x01\x08") + "plain program" && rc == 0 && !tdUnit[0].mounted);
    check("... LOAD\"PLAIN\" finds it too, and the file is closed afterwards", fast_load(8, "PLAIN", &rc).size() == 15 && rc == 0 && !tdUnit[0].plain);
    fast_load(8, "NOSUCH", &rc); check("... a missing plain file is 62", rc == 4 && status15().rfind("62,", 0) == 0);

    // ---- MD: / RD: folders on the card ----
    cmd15("MD:NEWDIR"); check("MD:NEWDIR makes a folder on the card", status15() == "00, OK,00,00\r" && fs_::is_directory(SD.root / "newdir"));
    cmd15("MD:NEWDIR"); check("... MD on an existing name is 63", status15().rfind("63,", 0) == 0);
    { FILE *f = fopen((SD.root / "newdir" / "x.prg").c_str(), "wb"); fputs("x", f); fclose(f); }
    cmd15("RD:NEWDIR"); check("... RD leaves a folder that is not empty alone (63)", status15().rfind("63,", 0) == 0 && fs_::exists(SD.root / "newdir" / "x.prg"));
    fs_::remove(SD.root / "newdir" / "x.prg");
    cmd15("RD:NEWDIR"); check("... RD removes it once empty", status15() == "00, OK,00,00\r" && !fs_::exists(SD.root / "newdir"));

    // ---- N:NAME.D64,ID with nothing mounted: a new image on the card, mounted and formatted ----
    cmd15("N:MADE.D81,MD");
    check("N:MADE.D81 creates, mounts and formats a new image", status15() == "00, OK,00,00\r" && tdUnit[0].mounted && tdUnit[0].d.fmt == D64_FMT_D81
          && fs_::file_size(SD.root / "made.d81") == 819200);
    d = fast_load(8, "$");
    check("... its listing: disk name MADE, ID MD, 3160 blocks free", d.find("MADE") != std::string::npos && d.find(" MD 3D") != std::string::npos
          && d.find("\x58\x0c" "BLOCKS FREE") != std::string::npos);
    check("... the sidecar remembers it", (TD_Flush(&tdUnit[0]), fs_::exists(SD.root / ".tdrive")));
    cmd15("CD:/"); status15();
    cmd15("N:MADE.D81,XX"); check("... and N: never replaces an existing file", status15().rfind("63,FILE EXISTS", 0) == 0 && !tdUnit[0].mounted);
    cmd15("N:/SUB/NEW2.D64"); check("N: with a folder path creates the image there", status15() == "00, OK,00,00\r" && fs_::file_size(SD.resolve("/sub/new2.d64")) == 174848);
    cmd15("CD:/"); status15();

    // ---- S:NAME.D64 with nothing mounted: image files deleted from the card ----
    cmd15("N:GONE.D71"); status15(); cmd15("CD:/"); status15();
    cmd15("S:GONE.D71,NOSUCH.D64"); check("S:GONE.D71 deletes the image (a missing name counts 0)", status15() == "01,FILES SCRATCHED,01,00\r" && !fs_::exists(SD.root / "gone.d71"));
    cmd15("S:SUB/NEW2.D64"); check("... with a folder path, and the folder stays as it was", status15() == "01,FILES SCRATCHED,01,00\r"
          && !fs_::exists(SD.resolve("/sub/new2.d64")) && tdUnit[0].cwd[0] == 0);
    cmd15("S:PLAIN.PRG"); check("... anything but an image name is 64, the file stays", status15().rfind("64,", 0) == 0 && fs_::exists(SD.root / "plain.prg"));
    cmd15("N:KEEP.D64"); status15(); cmd15("CD:/"); status15();
    fs_::permissions(SD.root / "keep.d64", fs_::perms::owner_write | fs_::perms::group_write | fs_::perms::others_write, fs_::perm_options::remove);
    cmd15("S:KEEP.D64"); check("... a read-only image on the card stays (26)", status15().rfind("26,", 0) == 0 && fs_::exists(SD.root / "keep.d64"));
    fs_::permissions(SD.root / "keep.d64", fs_::perms::owner_write, fs_::perm_options::add);
    cmd15("S:KEEP.D64"); check("... and goes once it is writable", status15() == "01,FILES SCRATCHED,01,00\r" && !fs_::exists(SD.root / "keep.d64"));

    // ---- the menu's bus probe before launch: numbers right from the first instruction, no scan by the KERNAL ----
    {
        g_real_drives = {8, 10};
        IO1[rwRegScratch] = 0;
        kernal_prestart();
        check("probe: PreStart asks the menu for a probe (2 units wait)", IO1[rwRegScratch] == 2);
        check("probe: the C64's own KERNAL while it runs", fBusSnoop == nullptr);
        check("probe: automatic numbers released", r1(VIO_DEV0) == 0 && r1(VIO_DEV1) == 0);
        IO1[rwRegScratch] = 9; kernal_prestart();
        check("probe: 9 free -> SD, one still waits", IO1[rwRegScratch] == 1 && r1(VIO_DEV0) == 9 && fBusSnoop == nullptr);
        IO1[rwRegScratch] = 11; kernal_prestart();
        check("probe: 11 free -> USB, done, the replacement KERNAL is back", IO1[rwRegScratch] == 0 && r1(VIO_DEV1) == 11 && fBusSnoop == &KernalCheck);
        InitHndlr_TDrive();
        g_scans = 0; nm = call(TD_LISTEN, 9); call(TD_UNLSN);
        check("probe: no KERNAL scan afterwards, 9 is the SD unit", g_scans == 0 && !(nm & 0x100));
        IO1[rwRegScratch] = 0; kernal_prestart();                       // the next launch: an ordinary PreStart again
        check("probe: the next launch asks again", IO1[rwRegScratch] == 2 && fBusSnoop == nullptr);
        IO1[rwRegScratch] = TD_ProbeEnd; kernal_prestart();              // the menu found no free number
        check("probe: the menu's end marker hooks the KERNAL back in", IO1[rwRegScratch] == 0 && fBusSnoop == &KernalCheck);
        IO1[rwRegScratch] = 0; kernal_prestart();
        IO1[rwRegScratch] = 0; kernal_prestart();                       // a reset in mid-probe: the next launch starts afresh
        check("probe: a launch after an unfinished probe asks again", IO1[rwRegScratch] == 2);
        IO1[rwRegScratch] = 8 | TD_ProbeStuck; kernal_prestart();       // DATA stuck low: the menu offers numbers without a LISTEN
        check("probe: a number offered as stuck (+$40) -> SD 8, one still waits", IO1[rwRegScratch] == 1 && r1(VIO_DEV0) == 8);
        IO1[rwRegScratch] = 9 | TD_ProbeStuck; kernal_prestart();
        check("probe: ... USB 9, done, the replacement KERNAL is back", IO1[rwRegScratch] == 0 && r1(VIO_DEV1) == 9 && fBusSnoop == &KernalCheck);
        IO1[rwRegScratch] = 0; kernal_prestart();
        IO1[rwRegScratch] = TD_ProbeEnd; kernal_prestart();
        g_real_drives.clear(); g_probes = 0;
        prestart();
        check("probe: empty bus -> 8 / 9, one probe", g_probes == 1 && r1(VIO_DEV0) == 8 && r1(VIO_DEV1) == 9 && fBusSnoop == &KernalCheck);
        EEPROM.m[eepAdTDriveDevs] = 12; EEPROM.m[eepAdTDriveDevs + 1] = 13;
        g_probes = 0; prestart();
        check("probe: both numbers fixed -> no probe, KERNAL left hooked", g_probes == 0 && IO1[rwRegScratch] == 0 && fBusSnoop == &KernalCheck);
        EEPROM.m[eepAdTDriveDevs] = 0xFF; EEPROM.m[eepAdTDriveDevs + 1] = 0xFF;
        fBusSnoop = nullptr;
    }

    // ---- VIO_MENU (TDrive Config's Q): answered, then the main loop is told to reset into the TR menu ----
    BtnPressed = 0;
    raw_call(VIO_MENU, 0, 0);
    check("menu command answered OK and the button flag set", r1(VIO_STAT) == VIO_OK && BtnPressed);
    BtnPressed = 0; PollingHndlr_TDrive();
    check("... once", !BtnPressed);

    // ---- bus scan (fallback when the menu did not probe): the fake KERNAL finds real drives at 8 and 9 and the glue hands out
    //      10 / 11 on the first transaction ----
    g_real_drives = {8, 9};
    prestart(false); InitHndlr_TDrive();
    check("scan pending after start-up", vio->scan_state == 1 && r1(VIO_DEV0) == 8 && r1(VIO_DEV1) == 9);
    g_scans = 0;
    nm = call(TD_LISTEN, 8);
    check("first transaction triggered exactly one scan", g_scans == 1);
    check("real drive 8 is not ours any more", (nm & 0x100) != 0);
    call(TD_UNLSN);
    check("SD drive now 10, USB drive 11 (registers and unit numbers)", r1(VIO_DEV0) == 10 && r1(VIO_DEV1) == 11 && vio->vd.dev[0] == 10 && vio->vd.dev[1] == 11);
    check("the automatic numbers were not written to EEPROM", EEPROM.m[eepAdTDriveDevs] == 0xFF && EEPROM.m[eepAdTDriveDevs + 1] == 0xFF);
    check("device 10 serves the SD card", fast_load(10, "$").find("\"SD:/") != std::string::npos);
    g_real_drives.clear();
    prestart(false); InitHndlr_TDrive(); call(TD_LISTEN, 8); call(TD_UNLSN);
    check("empty bus again: back to 8 / 9", r1(VIO_DEV0) == 8 && r1(VIO_DEV1) == 9);
    EEPROM.m[eepAdTDriveDevs] = 12; EEPROM.m[eepAdTDriveDevs + 1] = 0;           // SD fixed to 12, USB automatic
    g_real_drives = {8};
    prestart(false); InitHndlr_TDrive(); g_scans = 0; call(TD_LISTEN, 12); call(TD_UNLSN);
    check("fixed SD number is kept, USB takes the first free one (9)", g_scans == 1 && r1(VIO_DEV0) == 12 && r1(VIO_DEV1) == 9);
    check("banner bytes: SD fixed 12, USB automatic", banner(0) == 12 && banner(1) == 0xFF);
    EEPROM.m[eepAdTDriveDevs] = 12; EEPROM.m[eepAdTDriveDevs + 1] = 13;
    prestart(false); InitHndlr_TDrive(); g_scans = 0; call(TD_LISTEN, 12); call(TD_UNLSN);
    check("both fixed: no scan at all", g_scans == 0 && r1(VIO_DEV0) == 12 && r1(VIO_DEV1) == 13);
    check("banner bytes: both fixed (12, 13)", banner(0) == 12 && banner(1) == 13);
    EEPROM.m[eepAdTDriveDevs] = 12; EEPROM.m[eepAdTDriveDevs + 1] = 0;
    TDrive_PreStart(); IO1[rwRegScratch] = 0;   // (a PreStart on its own, the probe not run yet: rwRegScratch asks for it)
    check("banner bytes before the menu probe: SD fixed 12, USB automatic ($FF)", banner(0) == 12 && banner(1) == 0xFF);
    prestart(); InitHndlr_TDrive();
    check("banner bytes after the menu probe: 12 and the probed 9 (8 is a real drive)", banner(0) == 12 && banner(1) == 9);
    for (int d = 8; d <= 30; d++) g_real_drives.insert(d);
    prestart(); InitHndlr_TDrive();
    check("banner bytes: the menu ran out of numbers: USB has none ($FE, NOUSB)", banner(0) == 12 && banner(1) == 0xFE);
    g_real_drives.clear();

    // ---- remote control: TDrive_RemoteStatus / TDrive_RemoteSet (the TCP 2112 get / set commands) ----
    {
        g_real_drives.clear();
        EEPROM.m[eepAdTDriveDevs] = 0xFF; EEPROM.m[eepAdTDriveDevs + 1] = 0xFF;
        fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");
        IO1[rWRegCurrMenuWAIT] = rmtTeensy; DriveDirPath[0] = 0;
        prestart();
        fs_::copy_file(SD.root / "TWO.D71", SD.root / "SUB" / "COPY.D64", fs_::copy_options::overwrite_existing);   // a 1571 image under a .D64 name: the size decides
        char js[300], msg[64];
        auto has = [&](int unit, const char *needle) { return TDrive_RemoteStatus(unit, js, sizeof js) > 0 && strstr(js, needle) != nullptr; };
        check("remote get: SD unit, nothing mounted", has(0, "\"unit\":0,\"storage\":\"sd\",\"device\":8,\"fixed\":0,\"mounted\":false"));
        check("remote get: USB unit is device 9", has(1, "\"storage\":\"usb\",\"device\":9"));
        check("remote get: no unit 2", TDrive_RemoteStatus(2, js, sizeof js) == 0 && TDrive_RemoteStatus(-1, js, sizeof js) == 0);
        check("remote get: output too small is refused, not truncated", TDrive_RemoteStatus(0, js, 20) == 0);
        check("remote get: the border flash counters close the object", has(0, ",\"dbg\":{\"brd\":[") && has(0, "\"}}"));

        g_tick = 1;                                           // let the waiting code see time pass
        check("remote set: mounts an image on SD", TDrive_RemoteSet(0, "/GAME.D64", msg, sizeof msg) == 0 && tdUnit[0].mounted);
        check("remote get: shows it", has(0, "\"mounted\":true,\"writable\":true,\"path\":\"/GAME.D64\",\"cwd\":\"/\""));
        g_tick = 0;
        int rc = -1;
        check("... and the C64 can read from it", fast_load(8, "HELLO", &rc) == hello_expect && rc == 0);
        g_tick = 1;

        check("remote set: unknown image fails with 62 and keeps the current disk", TDrive_RemoteSet(0, "/NOPE.D64", msg, sizeof msg) == 62 && strstr(msg, "not found") && has(0, "/GAME.D64"));
        check("remote set: a directory is not an image (74)", TDrive_RemoteSet(0, "/SUB", msg, sizeof msg) == 74 && has(0, "/GAME.D64"));
        check("remote set: relative path refused (33)", TDrive_RemoteSet(0, "GAME.D64", msg, sizeof msg) == 33 && has(0, "/GAME.D64"));
        check("remote set: no such unit", TDrive_RemoteSet(2, "/GAME.D64", msg, sizeof msg) == 1);
        check("remote set: no file was created by the failed attempts", !fs_::exists(SD.root / "NOPE.D64"));

        check("remote set: other image in a folder", TDrive_RemoteSet(0, "/SUB/COPY.D64", msg, sizeof msg) == 0 && has(0, "\"path\":\"/SUB/COPY.D64\",\"cwd\":\"/SUB\""));
        check("... the C64 sees the new disk", (g_tick = 0, fast_load(8, "$").find("TWODISK") != std::string::npos));
        g_tick = 1;
        { std::ifstream f(SD.root / ".tdrive"); std::string t((std::istreambuf_iterator<char>(f)), {}); check("... and it is the remembered one", t == "/SUB/COPY.D64"); }
        check("remote set: D81 works too", TDrive_RemoteSet(0, "/BIG.D81", msg, sizeof msg) == 0 && tdUnit[0].d.fmt == D64_FMT_D81);

        check("remote set: USB unit", TDrive_RemoteSet(1, "/USB.D64", msg, sizeof msg) == 0 && has(1, "\"path\":\"/USB.D64\"") && has(0, "/BIG.D81"));

        // quiet point: a mailbox command just happened, so the swap waits at least TD_QuietMs
        g_tick = 0; call(TD_LISTEN, 8); call(TD_SECOND, 0x6F); call(TD_UNLSN); lastActivityMs = millis();
        g_tick = 1; uint32_t t0 = g_ms;
        check("remote set: waits for a quiet moment after C64 activity", TDrive_RemoteSet(0, "/GAME.D64", msg, sizeof msg) == 0 && g_ms - t0 >= TD_QuietMs);

        // a LOAD in progress holds the swap off until it is abandoned (TD_StaleMs), then the open transfer is dropped
        g_tick = 0; put_name("HELLO"); call(VIO_FLOAD_OPEN, 8, 5); lastActivityMs = millis();
        check("fast LOAD is open", vio->fl_active);
        g_tick = 1; t0 = g_ms;
        check("remote set: a LOAD in progress delays it until the transfer is stale", TDrive_RemoteSet(0, "/SUB/COPY.D64", msg, sizeof msg) == 0 && g_ms - t0 >= TD_StaleMs);

        // an open file channel does not block the swap but is closed by it
        g_tick = 0; cmd15("CD:/"); cmd15("CD:GAME.D64"); status15();
        call(TD_LISTEN, 8); call(TD_SECOND, 0xF2); for (char c : std::string("HELLO")) call(TD_CIOUT, (uint8_t)c); call(TD_UNLSN);
        check("a file channel is open", tdrive_chan_mode(&vio->vd, 0, 2) == 1);
        g_tick = 1;
        check("remote set closes the channels on the unit", TDrive_RemoteSet(0, "/SUB/COPY.D64", msg, sizeof msg) == 0 && tdrive_chan_mode(&vio->vd, 0, 2) == 0);

        // a write channel left open by a program: the swap closes it on the old image (as CD: does), never on the new one
        {
            auto slurp = [](const fs_::path &p) { std::ifstream f(p, std::ios::binary); return std::string((std::istreambuf_iterator<char>(f)), {}); };
            g_tick = 0; cmd15("CD:/"); cmd15("CD:GAME.D64"); status15();
            call(TD_LISTEN, 8); call(TD_SECOND, 0xF3); for (char c : std::string("LOG,S,W")) call(TD_CIOUT, (uint8_t)c); call(TD_UNLSN);
            call(TD_LISTEN, 8); call(TD_SECOND, 0x63); for (char c : std::string("LINE ONE\r")) call(TD_CIOUT, (uint8_t)c); call(TD_UNLSN);
            check("a write channel is open", tdrive_chan_mode(&vio->vd, 0, 3) == 3);
            std::string before = slurp(SD.root / "SUB" / "COPY.D64");
            g_tick = 1;
            check("remote set with a write channel open", TDrive_RemoteSet(0, "/SUB/COPY.D64", msg, sizeof msg) == 0 && tdrive_chan_mode(&vio->vd, 0, 3) == 0);
            check("... the new image is not touched by the old image's open file", slurp(SD.root / "SUB" / "COPY.D64") == before);
            check("... the open file was closed on the old image", TDrive_RemoteSet(0, "/GAME.D64", msg, sizeof msg) == 0 &&
                  (g_tick = 0, [] { std::string d = fast_load(8, "$"); size_t a = d.find("\"LOG\"");   // SEQ, not *SEQ (a splat: never closed)
                                    return a != std::string::npos && d.substr(d.find_first_not_of(' ', a + 5), 3) == "SEQ"; }()));
            g_tick = 0; cmd15("S:LOG"); g_tick = 1;
            TDrive_RemoteSet(0, "/SUB/COPY.D64", msg, sizeof msg);   // back to where the checks below expect the unit
        }

        g_tick = 0; check("the drive status channel is clean after a swap", status15() == "00, OK,00,00\r"); g_tick = 1;
        check("remote set: empty path unmounts, folder stays, sidecar gone", TDrive_RemoteSet(0, "", msg, sizeof msg) == 0 && !tdUnit[0].mounted && !fs_::exists(SD.root / ".tdrive") && has(0, "\"mounted\":false,\"writable\":false,\"path\":\"\",\"cwd\":\"/SUB\""));
        g_tick = 0;
        check("... the C64 lists the host folder again", fast_load(8, "$").find("\"SD:/SUB") != std::string::npos);

        // the remote directory listing (and the swap) wait for the drive to be quiet; a C64 that never lets go gets a refusal
        g_tick = 0; call(TD_LISTEN, 8); call(TD_UNLSN); lastActivityMs = millis();
        g_tick = 1; t0 = g_ms;
        check("quiet wait: returns 0 after the C64's last command has aged", TDrive_RemoteQuiet(msg, sizeof msg) == 0 && g_ms - t0 >= TD_QuietMs && msg[0] == 0);
        t0 = g_ms;
        check("quiet wait: already quiet returns at once", TDrive_RemoteQuiet(msg, sizeof msg) == 0 && g_ms - t0 < 5);
        TDrive_RemoteSet(0, "/GAME.D64", msg, sizeof msg);
        g_on_millis = [] { if (!vioHot.pending) { w1(VIO_LEN, 0); w1(VIO_ARG, 0); w1(VIO_CMD, TD_UNLSN); } };   // never lets go
        t0 = g_ms;
        check("quiet wait: a C64 that keeps talking is refused after the limit", TDrive_RemoteQuiet(msg, sizeof msg) == 2 && strstr(msg, "busy") && g_ms - t0 >= TD_SwapWaitMs);
        check("remote set in the same situation fails (2) and leaves the disk alone", TDrive_RemoteSet(0, "/BIG.D81", msg, sizeof msg) == 2 && has(0, "/GAME.D64"));
        g_on_millis = nullptr; g_tick = 0;
        vioReady = false;
        check("quiet wait: TDrive not running is refused", TDrive_RemoteQuiet(msg, sizeof msg) == 1);
        vioReady = true;
    }

    // ---- remote control with the TR menu showing (TDrive not running): the remembered image in /.tdrive ----
    {
        char js[400], msg[64];
        EEPROM.m[eepAdTDriveDevs] = 0xFF; EEPROM.m[eepAdTDriveDevs + 1] = 12;
        fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");
        auto idle = [&](int unit, const char *needle) { return TDrive_RemoteIdleStatus(unit, js, sizeof js) > 0 && strstr(js, needle) != nullptr; };
        check("idle get: nothing remembered", idle(0, "\"running\":false,\"device\":0,\"fixed\":0,\"mounted\":false,\"writable\":true,\"path\":\"\",\"cwd\":\"/\""));
        check("idle get: a fixed device number is reported", idle(1, "\"storage\":\"usb\",\"running\":false,\"device\":12,\"fixed\":12"));
        check("idle get: no unit 2", TDrive_RemoteIdleStatus(2, js, sizeof js) == 0 && TDrive_RemoteIdleStatus(-1, js, sizeof js) == 0);
        check("idle set: remembers an image on SD", TDrive_RemoteIdleSet(0, "/SUB/COPY.D64", msg, sizeof msg) == 0 && idle(0, "\"mounted\":true,\"writable\":true,\"path\":\"/SUB/COPY.D64\",\"cwd\":\"/SUB\""));
        { std::ifstream f(SD.root / ".tdrive"); std::string t((std::istreambuf_iterator<char>(f)), {}); check("... the sidecar holds exactly that path", t == "/SUB/COPY.D64"); }
        check("idle set: a doubled slash is squeezed", TDrive_RemoteIdleSet(1, "//USB.D64", msg, sizeof msg) == 0 && idle(1, "\"path\":\"/USB.D64\",\"cwd\":\"/\""));
        check("idle set: unknown image 62, sidecar untouched", TDrive_RemoteIdleSet(0, "/NOPE.D64", msg, sizeof msg) == 62 && idle(0, "/SUB/COPY.D64"));
        check("idle set: a folder is not an image (74)", TDrive_RemoteIdleSet(0, "/SUB", msg, sizeof msg) == 74 && idle(0, "/SUB/COPY.D64"));
        check("idle set: relative path refused (33)", TDrive_RemoteIdleSet(0, "GAME.D64", msg, sizeof msg) == 33 && idle(0, "/SUB/COPY.D64"));
        check("idle set: no such unit", TDrive_RemoteIdleSet(2, "/GAME.D64", msg, sizeof msg) == 1);
        fs_::remove(SD.root / "SUB" / "COPY.D64");
        check("idle get: a remembered image that is gone shows as unmounted", idle(0, "\"mounted\":false"));
        fs_::copy_file(SD.root / "TWO.D71", SD.root / "SUB" / "COPY.D64", fs_::copy_options::overwrite_existing);
        check("idle set: empty path forgets the image", TDrive_RemoteIdleSet(0, "", msg, sizeof msg) == 0 && !fs_::exists(SD.root / ".tdrive") && idle(0, "\"mounted\":false"));
        // the next start mounts what was set, and a doubled slash in a remembered path no longer leaks into the display
        TDrive_RemoteIdleSet(0, "/GAME.D64", msg, sizeof msg);
        IO1[rWRegCurrMenuWAIT] = rmtTeensy; DriveDirPath[0] = 0;
        prestart();
        check("idle set then start: the image is mounted", tdUnit[0].mounted && fast_load(8, "$").find("GAMEDISK") != std::string::npos);
        { std::ofstream f(firstPartition.root / ".tdrive", std::ios::trunc); f << "//USB.D64"; }
        prestart();
        check("a sidecar with a doubled slash mounts with cwd root, not //", tdUnit[1].mounted && tdUnit[1].cwd[0] == 0);
        check("... and the status path has a single slash", TDrive_RemoteStatus(1, js, sizeof js) > 0 && strstr(js, "\"path\":\"/USB.D64\"") && !strstr(js, "//"));
        fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");
    }

    // ---- alt button: cycle through /tdrive-config.txt, flash the border ----
    {
        auto put = [&](FS &fs, const char *name, const std::string &text) { std::ofstream(fs.root / name, std::ios::binary) << text; };
        auto cur = [&](int unit) { char js[300]; TDrive_RemoteStatus(unit, js, sizeof js); std::string j = js; size_t a = j.find("\"path\":\""); std::string r = j.substr(a + 8, j.find('"', a + 8) - a - 8); for (auto &c : r) c = (char)tolower((unsigned char)c); return r; };
        typedef std::vector<std::pair<uint32_t, uint8_t>> Trace;
        // the Alt button wiring: only when the setting is "None"
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnPause; fSpecialBtnChange = nullptr;
        InitHndlr_TDrive();
        check("alt: a chosen action (Pause) is left alone", fSpecialBtnChange == nullptr);
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnAutoLaunch;
        InitHndlr_TDrive();
        check("alt: AutoLaunch is left alone too", fSpecialBtnChange == nullptr);
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnNone;
        InitHndlr_TDrive();
        check("alt: setting None -> TDrive takes the button", fSpecialBtnChange == &SpecialBtn_TDrive);

        fs_::create_directories(SD.root / "SUB");
        fs_::copy_file(SD.root / "GAME.D64", SD.root / "SUB" / "INNER.D64", fs_::copy_options::overwrite_existing);   // earlier tests removed it
        // fresh state: nothing mounted, sidecars gone
        fs_::remove(SD.root / ".tdrive"); fs_::remove(firstPartition.root / ".tdrive");
        IO1[rWRegCurrMenuWAIT] = rmtTeensy; DriveDirPath[0] = 0;
        prestart(); InitHndlr_TDrive();
        check("offset 8 (the old BORDER register) is unused: reads 0", r1(8) == 0);
        check("border request idle", tdBorderReq == VIO_BRD_IDLE);
        g_ms += 5000;

        auto run = [&](uint32_t ms) { Trace t; uint8_t last = tdBorderReq; uint32_t t0 = g_ms;
                                      for (uint32_t i = 0; i < ms; i += 5) { g_ms += 5; PollingHndlr_TDrive(); if (tdBorderReq != last) { last = tdBorderReq; t.push_back({g_ms - t0, last}); } }
                                      return t; };
        auto near = [](uint32_t a, uint32_t b) { return a + 20 >= b && a <= b + 20; };
        auto tap = [&](int n) { for (int i = 0; i < n; i++) { SpecialBtn_TDrive(false); g_ms += 50; SpecialBtn_TDrive(true); g_ms += 100; } };
        // a full sequence = SAVE, then (SET c, RESTORE) per flash, then IDLE
        auto seq_ok = [&](const Trace &t, uint8_t c, int flashes) {
            if ((int)t.size() != 2 + 2 * flashes + 1 - 1 + 0 && (int)t.size() != 2 * flashes + 2) return false;
            if (t[0].second != VIO_BRD_SAVE) return false;
            for (int i = 0; i < flashes; i++) {
                if (t[1 + 2 * i].second != (VIO_BRD_SET | c) || t[2 + 2 * i].second != VIO_BRD_RESTORE) return false;
            }
            return t.back().second == VIO_BRD_IDLE;
        };
        auto flash_trace = [&](uint32_t wait) { Trace t = run(wait); return t; };
        (void)flash_trace;

        put(SD, "tdrive-config.txt",
            "# my disks\r\n"
            "/GAME.D64, 3, 2\r\n"
            "/MISSING.D64, 4, 1\r\n"
            "not a path\r\n"
            "/SUB/INNER.D64,5\r\n"
            "\r\n"
            "  /BIG.D81 , 6 , 3  \r\n"
            "/TWO.D71\r\n");
        check("alt: nothing mounted yet", cur(0) == "");

        // single tap: waits out the 1 s double-tap window, then picks the first entry
        tap(1);
        Trace t = run(500);
        check("alt: one tap does nothing before the window closes", t.empty() && cur(0) == "");
        t = run(6000);
        check("alt: first entry mounted (nothing was mounted)", cur(0) == "/game.d64");
        check("alt: 2 flashes in colour 3 (save, set, restore, set, restore, idle)", seq_ok(t, 3, 2) && t.size() == 6);
        check("alt: flash timing 100 ms settle, 250 on, 750 off, 250 on, 100 settle",
              t.size() == 6 && near(t[1].first - t[0].first, 100) && near(t[2].first - t[1].first, 250) && near(t[3].first - t[2].first, 750) &&
              near(t[4].first - t[3].first, 250) && near(t[5].first - t[4].first, 100));
        check("alt: USB untouched", cur(1) == "");

        tap(1); t = run(3000);
        check("alt: next entry skips the missing image and the junk line (INNER, colour 5, default 1 flash)", cur(0) == "/sub/inner.d64" && seq_ok(t, 5, 1));
        check("alt: the folder became the cwd", [&] { char js[300]; TDrive_RemoteStatus(0, js, sizeof js); return strstr(js, "\"cwd\":\"/SUB\"") != nullptr; }());
        tap(1); t = run(5000);
        check("alt: next: the padded line (BIG.D81, colour 6, 3 flashes)", cur(0) == "/big.d81" && seq_ok(t, 6, 3));
        tap(1); t = run(3000);
        check("alt: next: last line without numbers (TWO.D71, colour 1, 1 flash)", cur(0) == "/two.d71" && seq_ok(t, 1, 1));
        tap(1); t = run(5000);
        check("alt: wraps around to the first entry", cur(0) == "/game.d64" && seq_ok(t, 3, 2));

        // a list written by TDrive Config holds the names its browser showed: aliases of long host names, folders included
        put(SD, "tdrive-config.txt", "/long folder^name/the-pu^side1.d64,4,1\n/long folder^name/the-pu^side2.d64,5,1\n");
        const std::string side = "/long folder with a long name/the-pumpkins-breadbin-of-horror-side";
        tap(1); t = run(3000);
        check("alt: an alias path mounts the host image (side 1)", cur(0) == side + "1.d64" && seq_ok(t, 4, 1));
        tap(1); t = run(3000);
        check("alt: the mounted image is found in the list by its alias: next is side 2", cur(0) == side + "2.d64" && seq_ok(t, 5, 1));
        tap(1); t = run(3000);
        check("alt: ... and back to side 1", cur(0) == side + "1.d64" && seq_ok(t, 4, 1));
        put(SD, "tdrive-config.txt", "/LONG FOLDER^NAME/COLLID^SIDE1.PRG,4,1\n");
        tap(1); t = run(5000);
        check("alt: a dropped (colliding) alias is not mounted", cur(0) == side + "1.d64");
        { char m[64]; check("remote set by an alias path", TDrive_RemoteSet(0, "/LONG FOLDER^NAME/THE-PU^SIDE2.D64", m, sizeof m) == 0 && cur(0) == side + "2.d64"); }

        // the mounted image is not in the list: start again at the first entry
        put(SD, "tdrive-config.txt", "/SUB/INNER.D64,7,1\n/BIG.D81,8,1\n");
        tap(1); t = run(3000);
        check("alt: mounted image not in the list -> first entry", cur(0) == "/sub/inner.d64" && seq_ok(t, 7, 1));
        // a vanished image is skipped, also when it is the one after the current
        fs_::rename(SD.root / "BIG.D81", SD.root / "BIG.OFF");
        tap(1); t = run(3000);
        check("alt: only the current image is left: it is selected again", cur(0) == "/sub/inner.d64" && seq_ok(t, 7, 1));
        fs_::rename(SD.root / "BIG.OFF", SD.root / "BIG.D81");


        // errors flash red, quickly, for 2 s
        auto red_ok = [&](const Trace &t) {
            if (t.size() != 2 * TD_ErrFlashes + 2 - 1 + 0 && t.size() != 2 * TD_ErrFlashes + 2) return false;
            if (t[0].second != VIO_BRD_SAVE || t.back().second != VIO_BRD_IDLE) return false;
            for (int i = 0; i < TD_ErrFlashes; i++) if (t[1 + 2 * i].second != (VIO_BRD_SET | TD_ColorRed) || t[2 + 2 * i].second != VIO_BRD_RESTORE) return false;
            return t.back().first - t[0].first >= 1800 && t.back().first - t[0].first <= 2300;
        };
        put(SD, "tdrive-config.txt", "/MISSING.D64,4,1\n/ALSO/GONE.D64\n");
        tap(1); t = run(5000);
        check("alt: every image missing -> red flash for 2 s, current disk stays", red_ok(t) && cur(0) == "/sub/inner.d64");
        put(SD, "tdrive-config.txt", "nothing useful\n# here\n");
        tap(1); t = run(5000);
        check("alt: no usable line -> red", red_ok(t));
        put(SD, "tdrive-config.txt", "");
        tap(1); t = run(5000);
        check("alt: empty config -> red", red_ok(t));
        fs_::remove(SD.root / "tdrive-config.txt");
        tap(1); t = run(5000);
        check("alt: no config file -> red", red_ok(t));
        // USB: double tap, own list
        put(firstPartition, "tdrive-config.txt", "/USB.D64, 9, 1\n");
        put(SD, "tdrive-config.txt", "/GAME.D64,3,1\n");
        tap(2); t = run(3000);
        check("alt: two taps within 1 s act at once on the USB list", cur(1) == "/usb.d64" && seq_ok(t, 9, 1) && cur(0) == "/sub/inner.d64");
        // a tap while a long flash is still running: the colour is given back first (saving mid-flash would remember the flash colour)
        put(SD, "tdrive-config.txt", "/SUB/INNER.D64,7,1\n/GAME.D64,3,3\n");
        tap(1); run(1000);
        check("alt: the long sequence (GAME, 3 flashes) is under way", cur(0) == "/game.d64" && tdBorderReq != VIO_BRD_IDLE);
        tap(1); t = run(8000);
        int lastSave = -1; for (int i = 0; i < (int)t.size(); i++) if (t[i].second == VIO_BRD_SAVE) lastSave = i;
        bool restoredBeforeSave = lastSave >= 1 && t[lastSave - 1].second == VIO_BRD_RESTORE && t[lastSave].first - t[lastSave - 1].first >= 100;
        Trace tail(t.begin() + (lastSave < 0 ? 0 : lastSave), t.end());
        check("alt: new tap during a flash: restore (held 100 ms), then the new sequence (INNER, 7)", restoredBeforeSave && seq_ok(tail, 7, 1) && cur(0) == "/sub/inner.d64");
        // missing stick: red
        tdrive_attach(&vio->vd, 1, NULL, 0);
        tap(2); t = run(5000);
        check("alt: no USB stick -> red", red_ok(t));
        tdrive_attach(&vio->vd, 1, NULL, 1);
        // C64 busy with the drive for good: red, nothing changes
        put(firstPartition, "tdrive-config.txt", "/USB.D64,9,1\n");

        // ---- host text files for TDrive Config: !CONFIG / !STATE ----
        {
            auto open_ch = [&](int ch, const std::string &name) { call(TD_LISTEN, 8); call(TD_SECOND, (uint8_t)(0xF0 | ch)); for (char c : name) call(TD_CIOUT, (uint8_t)c); call(TD_UNLSN); };
            auto close_ch = [&](int ch) { call(TD_LISTEN, 8); call(TD_SECOND, (uint8_t)(0xE0 | ch)); call(TD_UNLSN); };
            auto write_ch = [&](int ch, const std::string &text) { call(TD_LISTEN, 8); call(TD_SECOND, (uint8_t)(0x60 | ch)); for (char c : text) call(TD_CIOUT, (uint8_t)c); call(TD_UNLSN); };
            auto read_ch = [&](int ch, bool *eoi_at_end = nullptr) {
                std::string out; uint8_t st = 0; int guard = 0;
                call(TD_TALK, 8); call(TD_TKSA, (uint8_t)(0x60 | ch));
                for (; guard < 5000; guard++) { int d = call(TD_ACPTR, 0, 0, &st) & 0xFF; if (st & 0x02) break; out.push_back((char)d); if (st & 0x40) { if (eoi_at_end) *eoi_at_end = true; break; } }
                call(TD_UNTLK);
                return out;
            };
            auto slurp = [&](const fs_::path &q) { std::ifstream f(q, std::ios::binary); return std::string((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>()); };

            fs_::remove(SD.root / "tdrive-config.txt");
            open_ch(2, "!CONFIG"); check("host file: reading a missing list gives 62", status15().rfind("62,", 0) == 0);
            open_ch(2, "!CONFIG,W");
            write_ch(2, "# MY DISKS\r/GAME.D64, 3, 2\r/SUB/INNER.D64,5\r");
            close_ch(2);
            check("host file: written list lands as ASCII with LF line ends, paths lower case", slurp(SD.root / "tdrive-config.txt") == "# my disks\n/game.d64, 3, 2\n/sub/inner.d64,5\n");
            check("host file: write ended with an OK status", status15().rfind("00,", 0) == 0);
            open_ch(2, "!CONFIG");
            bool eoi = false;
            std::string back = read_ch(2, &eoi);
            check("host file: read back as PETSCII with CR line ends, EOI on the last byte", back == "# MY DISKS\r/GAME.D64, 3, 2\r/SUB/INNER.D64,5\r" && eoi);
            close_ch(2);
            std::string big; for (int i = 0; i < 12; i++) big += "/GAMES/NUMBER" + std::to_string(i) + ".D64, " + std::to_string(i) + ", 2\r";   // > 64 bytes: several chunks
            open_ch(3, "!CONFIG,W"); write_ch(3, big); close_ch(3);
            open_ch(3, "!CONFIG"); eoi = false; back = read_ch(3, &eoi); close_ch(3);
            std::string expect = big; for (auto &c : expect) if (c >= 'a' && c <= 'z') c = (char)(c - 32);
            check("host file: a list of several chunks survives the round trip", back == expect && eoi && big.size() > 64 * 3);
            put(SD, "tdrive-config.txt", "/A.D64,1,1\r\n/B.D64\r\n");
            open_ch(2, "!CONFIG"); back = read_ch(2); close_ch(2);
            check("host file: a CRLF file reads with single CRs", back == "/A.D64,1,1\r/B.D64\r");
            put(SD, "tdrive-config.txt", "");
            open_ch(2, "!CONFIG"); back = read_ch(2); close_ch(2);
            check("host file: an empty list reads as nothing", back.empty());

            const uint8_t menuCols[NumColorRefs] = {0, 4, 4, 10, 7, 14, 0xFD};      // the TR defaults, the last one with junk above bit 3
            for (int i = 0; i < NumColorRefs; i++) IO1[rwRegColorRefStart + i] = menuCols[i];
            cmd15("CD:/"); status15();
            open_ch(2, "!STATE"); back = read_ch(2); close_ch(2);
            check("host file: !STATE with nothing mounted = empty path line + folder + the menu colours", back == "\r/\r044A7ED\r");
            cmd15("CD:/SUB/INNER.D64"); status15();
            open_ch(2, "!STATE"); back = read_ch(2); close_ch(2);
            check("host file: !STATE shows the mounted image and its folder", back == "/SUB/INNER.D64\r/SUB\r044A7ED\r");
            cmd15("CD:/LONG FOLDER^NAME/THE-PU^SIDE1.D64"); status15();
            open_ch(2, "!STATE"); back = read_ch(2); close_ch(2);
            check("host file: !STATE gives the image path in aliases, as TDrive Config's list holds it",
                  back.rfind("/LONG FOLDER^NAME/THE-PU^SIDE1.D64\r/LONG FOLDER WITH A LONG NAME\r", 0) == 0);
            open_ch(2, "!STATE,W"); check("host file: !STATE is write protected (26)", status15().rfind("26,", 0) == 0);
            open_ch(2, "!NOPE"); check("host file: unknown name gives 62", status15().rfind("62,", 0) == 0);
            // a second host file replaces the first one
            put(SD, "tdrive-config.txt", "/A.D64\n");
            open_ch(2, "!CONFIG"); open_ch(3, "!STATE");
            check("host file: opening the second closes the first (one at a time)", tdrive_chan_mode(&vio->vd, 0, 2) == 0 && tdrive_chan_mode(&vio->vd, 0, 3) == 6);
            close_ch(3);
            check("host file: closing releases the channel", tdrive_chan_mode(&vio->vd, 0, 3) == 0);
            cmd15("CD:/"); status15();
        }

    }

    // ---- the ID registers the KERNAL's reset hook reads ----
    check("ID registers read $D6 $64 (the reset hook's VIO_MENU gate)", r1(VIO_ID0) == 0xD6 && r1(VIO_ID1) == 0x64);
    w1(VIO_ID0, 0); check("ID registers ignore writes", r1(VIO_ID0) == 0xD6);
    g_bus_out = 0x77; IO1Hndlr_TDrive(TD_MboxBase + VIO_NREGS, true);
    check("the register after ID1 is not driven", g_bus_out == 0x77);

    // ---- the KERNAL image (TD_KernalImage): /TDrive/kernal.bin, else the C64's own ROM patched in memory ----
    {
        check("CRC-32 of \"123456789\" is the standard check value", TD_Crc32((const uint8_t *)"123456789", 9) == 0xCBF43926);
        std::string stock, patched;
        if (argc > 5) {
            std::ifstream a(argv[4], std::ios::binary), b(argv[5], std::ios::binary);
            stock.assign(std::istreambuf_iterator<char>(a), {}); patched.assign(std::istreambuf_iterator<char>(b), {});
        }
        static uint8_t img[8192];
        auto put = [&](FS &fs, const char *name, const std::string &data) { std::ofstream(fs.root / name, std::ios::binary) << data; };
        fs_::remove_all(SD.root / "TDrive");
        bool known = false;
        // the PreStart after the image: does it ask the menu for its bus probe? (automatic numbers, so it would; the fake menu then runs it,
        // and without it one transaction settles the numbers through the KERNAL's scan, so later checks find them settled either way)
        auto probe_asked = [&]() {
            IO1[rwRegScratch] = 0; TDrive_PreStart();
            bool asked = IO1[rwRegScratch] != 0;
            for (int dev = 8; IO1[rwRegScratch]; dev++) {
                if (dev <= 30 && g_real_drives.count(dev)) continue;
                IO1[rwRegScratch] = dev <= 30 ? (uint8_t)dev : TD_ProbeEnd;
                TDrive_ProbeStep();
            }
            if (!asked) { call(TD_LISTEN, 31); call(TD_UNLSN); }
            return asked;
        };
        if (stock.size() == 8192 && patched.size() == 8192) {
            uint32_t crc = TD_Crc32((const uint8_t *)stock.data(), 8192);
            for (const stcVDKnownKernal &k : TD_KnownKernals) known |= k.crc == crc;
        }
        if (known) {
            memcpy(g_c64_kernal, stock.data(), 8192); g_dma_reads = 0; memset(img, 0xEE, sizeof img);
            bool ok = TD_KernalImage(img);
            check("no /TDrive/kernal.bin: the C64's KERNAL read by DMA, patched == tools/build.py's kernal-tr.bin",
                  ok && g_dma_reads == 8 && memcmp(img, patched.data(), 8192) == 0);
            g_c64_kernal[0x123] ^= 1;                                       // one byte off: a ROM the patch does not know
            check("a ROM not on the list (one byte changed) serves nothing", !TD_KernalImage(img));
            g_c64_kernal[0x123] ^= 1;
            check("... and the menu probes the bus", TD_KernalImage(img) && probe_asked());
            memcpy(g_c64_kernal, patched.data(), 8192);                     // this build's TDrive KERNAL in the machine itself (a ROM, a MEGA65 core)
            check("the C64's own KERNAL is this build's TDrive one: nothing served (the mailbox answers it)",
                  !TD_KernalImage(img) && TD_KernalPatchPresent(img));
            check("... and the menu probes the bus through it (its mailbox gate keeps the menu's registers safe)", probe_asked());
            g_c64_kernal[0x1CE3] ^= 1;                                      // another build's TDrive KERNAL (one byte of a run differs; the banner tag is there)
            check("another build's TDrive KERNAL: nothing served", !TD_KernalImage(img) && !TD_KernalPatchPresent(img));
            check("... and no bus probe in the menu (an older one would write the menu's EEPROM registers)", !probe_asked());
            memcpy(g_c64_kernal, stock.data(), 8192);
        } else {
            puts("SKIP the patched-ROM comparison: no known stock KERNAL given (run.py STOCK.bin)");
        }
        memset(g_c64_kernal, 0xAA, sizeof g_c64_kernal);
        check("unknown ROM: nothing served", !TD_KernalImage(img));
        check("... and no bus probe in the menu", !probe_asked());
        memcpy(g_c64_kernal + 0x1500, "TDUNITS:", 8);
        check("an unknown ROM with the banner tag (a TDrive KERNAL of another build): nothing served, no probe", !TD_KernalImage(img) && !probe_asked());
        memset(g_c64_kernal, 0xAA, sizeof g_c64_kernal);
        g_dma_fail = true;
        check("DMA read fails: nothing served", !TD_KernalImage(img));
        fs_::create_directories(SD.root / "TDrive");
        std::string mine(8192, '\0'); for (int i = 0; i < 8192; i++) mine[i] = (char)(i * 7);
        put(SD, "TDrive/kernal.bin", mine);
        g_dma_reads = 0; memset(img, 0, sizeof img);
        check("/TDrive/kernal.bin is served as it is, no DMA read", TD_KernalImage(img) && memcmp(img, mine.data(), 8192) == 0 && g_dma_reads == 0);
        put(SD, "TDrive/kernal.bin", mine.substr(0, 8000));
        check("a kernal.bin of the wrong size is not used (and the failed DMA read then serves nothing)", !TD_KernalImage(img));
        g_dma_fail = false;
        if (known) {
            memcpy(g_c64_kernal, stock.data(), 8192);
            check("... with DMA working, the C64's own ROM patched instead", TD_KernalImage(img) && memcmp(img, patched.data(), 8192) == 0);
        }
        fs_::remove_all(SD.root / "TDrive");
        uint8_t z[8192]; memset(z, 0, sizeof z);
        check("the patch table lays its runs inside $E000-$FFFF (the reset hook's JMP at $FCE2)",
              TD_KernalPatchApply(z) && z[0x1CE2] == 0x4C && z[0x1CE3] == 0x75 && z[0x1CE4] == 0xF8);
    }

    // ---- drive LED: blinks against its previous state while the drive is busy, then gets that state back ----
    {
        g_tick = 0; g_on_millis = nullptr;
        for (int i = 0; i < 100; i++) { g_ms += 5; PollingHndlr_TDrive(); }    // let any earlier blink run out
        check("LED: idle state kept by the polling handler", g_led);
        check("LED: a command for another device (a real drive) leaves it alone", (call(TD_LISTEN, 20) & 0x100) && g_led);
        call(TD_UNLSN);
        for (int i = 0; i < 100; i++) { g_ms += 5; PollingHndlr_TDrive(); }
        check("LED: still on", g_led);
        uint32_t t0 = g_ms;
        check("LED: a command for our drive turns it the other way at once", !(call(TD_LISTEN, 8) & 0x100) && !g_led);
        call(TD_UNLSN);
        std::vector<std::pair<uint32_t, bool>> t;
        for (bool last = g_led; g_ms - t0 < 400; ) { g_ms += 5; PollingHndlr_TDrive(); if (g_led != last) { last = g_led; t.push_back({g_ms - t0, last}); } }
        check("LED: blinks every 75 ms and is back on 180 ms after the last command",
              t.size() == 3 && t[0] == std::make_pair(75u, true) && t[1] == std::make_pair(150u, false) && t[2] == std::make_pair(180u, true));
        g_led = false;                                                          // a pause or a cartridge turned it off
        call(TD_LISTEN, 8); call(TD_UNLSN);
        check("LED: from off, a command turns it on", g_led);
        for (int i = 0; i < 40; i++) { g_ms += 5; PollingHndlr_TDrive(); }
        check("LED: ... and back off after the hold", !g_led);
        g_led = true;
    }

    // a launch into C128 mode (upstream's C128Prg.ino, docs/DESIGN.md 55): the MMU never maps a cartridge's KERNAL in there, so any
    // TDrive default runs as the agent; Kernal Replace (upstream drops it itself) and the rest are left alone
    for (uint8_t def : {IOH_TDrive, IOH_TDriveSwift, IOH_TDriveSwiftREU, IOH_TDriveREU, IOH_TDriveAgent}) {
        EEPROM.write(eepAdNextIOHndlr, def); IO1[rwRegNextIOHndlr] = def; vioReady = false;
        memset(KernalBin, 0x5A, 64);
        bool agent = TDrive_C128Launch();
        char what[120];
        snprintf(what, sizeof what, "C128 launch, default %d: the agent, after the drive's PreStart (no KERNAL banner bytes)", def);
        check(what, agent && IO1[rwRegNextIOHndlr] == IOH_TDriveAgent && vioReady && KernalBin[0] == 0x5A && IO1[rwRegScratch] == 0);
    }
    EEPROM.write(eepAdNextIOHndlr, IOH_Other); IO1[rwRegNextIOHndlr] = IOH_Other; vioReady = false;
    check("C128 launch, default not TDrive: untouched, no PreStart (an empty program: upstream's plain reset)",
          !TDrive_C128Launch() && IO1[rwRegNextIOHndlr] == IOH_Other && !vioReady);
    EEPROM.write(eepAdNextIOHndlr, IOH_None);

    // ---- the border flash by DMA ($D020), under the KERNAL handlers and the agent alike (TR+; DESIGN.md 57-58) ----
    {
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnNone; fSpecialBtnChange = nullptr;
        for (int pass = 0; pass < 2; pass++) {
            const bool agent = pass == 1;
            const char *who = agent ? "agent" : "KERNAL handler";
            char what[160];
            fSpecialBtnChange = nullptr;
            if (agent) InitHndlr_TDriveAgent(); else InitHndlr_TDrive();
            snprintf(what, sizeof what, "%s: the Alt button switches disks", who);
            check(what, fSpecialBtnChange == &SpecialBtn_TDrive);
            auto vic = [](uint8_t border) {                         // what DMA reads at $D020-$D03F with I/O mapped in
                for (int i = 0; i < 0x20; i++) g_c64_ram[0xD020 + i] = 0xFF;
                for (int i = 0; i <= 0x0E; i++) g_c64_ram[0xD020 + i] = (uint8_t)(0xF0 | i);
                g_c64_ram[0xD020] = border;
            };
            vic(0xF6);
            std::vector<uint8_t> seen;
            auto run = [&](int ms) { for (int t = 0; t < ms; t += 5) { g_ms += 5; if (agent) PollingHndlr_TDriveAgent(); else PollingHndlr_TDrive();
                                     if (seen.empty() || seen.back() != g_c64_ram[0xD020]) seen.push_back(g_c64_ram[0xD020]); } };
            g_holds = 0; g_held_writes = 0;
            bool (*was)(uint16_t, bool) = fBusSnoop;
            if (!agent) { fBusSnoop = &KernalCheck; g_kc_held = 0; }        // the KERNAL handlers run with KernalCheck hooked
            TD_Flash(5, 2, 250, 750);
            run(2500);
            snprintf(what, sizeof what, "%s flash: blue border -> green, back, green, back (two flashes), one hold per change", who); check(what,
                  seen == std::vector<uint8_t>({0xF6, 0xF5, 0xF6, 0xF5, 0xF6}) && g_held_writes == 4 && g_holds == 5);
            if (!agent) {
                check("KERNAL handler flash: KernalCheck sees none of the held cycles, and is hooked again after (DESIGN 68)",
                      g_kc_held == 0 && fBusSnoop == &KernalCheck);
                fBusSnoop = was;
            }
            g_c64_ram[0xD031] = 0x00;                               // I/O banked out: RAM (or the character ROM) at $D000
            g_held_writes = 0; seen.clear();
            TD_Flash(2, 1, 250, 750);
            run(400);
            snprintf(what, sizeof what, "%s flash: I/O not mapped in: nothing written", who); check(what, g_held_writes == 0 && g_c64_ram[0xD020] == 0xF6);
            vic(0xF6);
            run(2000);
            snprintf(what, sizeof what, "%s: once I/O is back, the flash still happens and ends on the saved colour", who); check(what, g_held_writes >= 1 && g_c64_ram[0xD020] == 0xF6);
            isFrozen = true; g_holds = 0;
            TD_Flash(2, 1, 250, 750); run(2000);
            snprintf(what, sizeof what, "%s flash: never while the host holds the C64", who); check(what, g_holds == 0);
            isFrozen = false; run(2000);
        }
        // the Alt-button trace (experimental, DESIGN.md 60): breadcrumbs kept across a reboot, printed at the next PreStart
        IO1[rwRegPwrUpDefaults2] = rpud2AltBtnNone; InitHndlr_TDrive();
        for (int i = 0; i < 0x20; i++) g_c64_ram[0xD020 + i] = i <= 0x0E ? (uint8_t)(0xF0 | i) : 0xFF;   // the VIC, I/O mapped in
        g_c64_ram[0xD020] = 0xF6;
        memset((void *)g_td_bc, 0, sizeof g_td_bc); memset((void *)g_td_fault, 0, sizeof g_td_fault);
        TD_TraceButton(false);
        check("trace: the button press is a crumb (TDrive owns it, setting None)",
              (g_td_bc[0] & 0xF) == 0xF && g_td_bc[1] >> 24 == TDT_Button && (g_td_bc[1] & 0x4) && (g_td_bc[4] & 0xFF) == rpud2AltBtnNone && (g_td_bc[4] >> 8 & 1));
        TD_Flash(5, 1, 250, 750);
        for (int t = 0; t < 2000; t += 5) { g_ms += 5; PollingHndlr_TDrive(); }
        check("trace: a flash leaves 'released' last, holds and writes counted", g_td_bc[1] >> 24 == TDT_Released && (g_td_bc[0] & 0x3F) == 0x3F &&
              (g_td_bc[5] >> 16) >= 3 && (g_td_bc[5] & 0xFFFF) == 2 && g_td_bc[6] == 0);
        uint32_t keep[8]; for (int i = 0; i < 8; i++) keep[i] = g_td_bc[i];
        TD_TraceBoot();
        check("trace: the boot copy takes the crumbs and clears them", tdTraceBoot.valid && !tdTraceBoot.fault && tdTraceBoot.bc[0] == keep[1] && g_td_bc[0] == 0);
        prestart();
        check("trace: printed once, at the next PreStart", !tdTraceBoot.valid);
        // a CPU fault record as the core leaves it: len 11, CRC-32 over the first 10 words
        g_td_fault[0] = 11; g_td_fault[2] = 0x8200; g_td_fault[6] = 0x60001234;
        { uint32_t crc = 0xFFFFFFFF; for (int w = 0; w < 10; w++) { crc ^= g_td_fault[w]; for (int i = 0; i < 32; i++) crc = (crc >> 1) ^ (crc & 1) * 0xEDB88320; } g_td_fault[10] = crc; }
        TD_TraceBoot();
        check("trace: a CPU fault record is recognised", tdTraceBoot.valid && tdTraceBoot.fault && tdTraceBoot.ret == 0x60001234);
        g_td_fault[10] ^= 1; TD_TraceBoot();
        check("trace: ... and a bad CRC is not", !tdTraceBoot.fault);
        tdTraceBoot.valid = false;
        // "!nodma" in the list: the disk switches, the border is never touched
        InitHndlr_TDrive();
        std::ofstream(SD.root / "tdrive-config.txt", std::ios::binary) << "!nodma\n/GAME.D64,3,2\n/SUB/INNER.D64,7,1\n";
        g_holds = 0; g_held_writes = 0;
        SpecialBtn_TDrive(false); g_ms += 50; SpecialBtn_TDrive(true);
        for (int t = 0; t < 4000; t += 5) { g_ms += 5; PollingHndlr_TDrive(); }
        check("!nodma: the disk switched without a single hold", tdUnit[0].mounted && g_holds == 0 && g_held_writes == 0 && tdNoDma);
        std::ofstream(SD.root / "tdrive-config.txt", std::ios::binary) << "/GAME.D64,3,1\n";
        SpecialBtn_TDrive(false); g_ms += 50; SpecialBtn_TDrive(true);
        for (int t = 0; t < 4000; t += 5) { g_ms += 5; PollingHndlr_TDrive(); }
        check("... and without the line the flash holds again", !tdNoDma && g_holds > 0);
        IO1[rwRegPwrUpDefaults2] = 0; fSpecialBtnChange = nullptr;
    }

    printf("%s\n", fails ? "FAILED" : "ALL OK");
    return fails ? 1 : 0;
}
