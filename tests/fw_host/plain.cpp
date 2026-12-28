// Host test for the plain TeensyROM's TDrive (built with -DPLAIN_TR: no Fab04_* at all): IOH_TDrive.c (the TR tree's IO_Handlers/) without its KERNAL
// parts plus IOH_TDriveAgent.c (the TR tree's IO_Handlers/), driven through the IO1 / IO2 handlers as the 6502 agent would (docs/DESIGN.md 53).
#include "stub.h"
#include <unistd.h>

FS SD, firstPartition;
bool g_sync_fail = false;
SerialStub Serial;
static uint8_t io1_mem[256];
volatile uint8_t *IO1 = io1_mem;
void (*fSpecialBtnChange)(bool Up_nDn) = nullptr;
char DriveDirPath[128];
EEPROMStub EEPROM;
uint8_t g_bus_in, g_bus_out;
bool g_led = true;
static uint32_t g_ms = 0;
uint32_t millis() { return g_ms; }
bool SDFullInit() { return fs_::exists(SD.root); }
bool USBFileSystemWait() { return fs_::exists(firstPartition.root); }
volatile uint8_t BtnPressed = 0;
bool (*fBusSnoop)(uint16_t Address, bool R_Wn) = nullptr;
// Multi IO (IOServices.h / IOH_MultiIO.c in the tree): on the plain TR, TDrive runs as the agent in the Multi IO set (stub.h)
volatile IOSMask MultiIOMask = 0;
volatile IOSCfg MultiIOLaunchCfg = 0;
static IOSMask g_mio_saved = 0;
uint8_t IOSDesc[IOS_DescRegs] = { 'T', 'R', 0x20, 0, 0, 0 };
uint8_t MultiIO_Remap(uint8_t ioh) { if (ioh == IOH_MultiIO) MultiIOMask = g_mio_saved; return ioh; }

#include "IO_Handlers/glue.c"   // = IOH_TDrive.c (the TR tree's IO_Handlers/)
#include "IO_Handlers/agent.c"  // = IOH_TDriveAgent.c (the TR tree's IO_Handlers/)

static int fails = 0;
static void check(const char *what, bool ok) { printf("%s %s\n", ok ? "PASS" : "FAIL", what); if (!ok) fails++; }

static uint8_t rd1(uint8_t a) { g_bus_out = 0x77; IO1Hndlr_TDriveAgent(a, true); return g_bus_out; }
static void wr1(uint8_t a, uint8_t v) { g_bus_in = v; IO1Hndlr_TDriveAgent(a, false); }
static uint8_t rd2(uint8_t a) { g_bus_out = 0x77; IO2Hndlr_TDriveAgent(a, true); return g_bus_out; }
static void wr2(uint8_t a, uint8_t v) { g_bus_in = v; IO2Hndlr_TDriveAgent(a, false); }

int main(int argc, char **argv)
{
    if (argc < 2) { puts("usage: plain SDROOT"); return 2; }
    SD.root = argv[1]; firstPartition.root = "/nonexistent-usb";
    IO1[rWRegCurrMenuWAIT] = rmtSD;

    g_mio_saved = iosTDriveAgent;
    MultiIOMask = iosTDriveAgent;
    check("plain TR: Multi IO with TDrive is the agent, never a KERNAL handler (no Fab04_TDrive)",
          TD_IsHandler(IOH_MultiIO) && !TD_IsKernalHandler(IOH_MultiIO) && !TD_IsHandler(IOH_Swiftlink));
    check("PreStart is not the agent's for another handler", !TDrive_AgentPreStart(IOH_Swiftlink));
    g_mio_saved = 0;
    check("... nor for Multi IO without TDrive", !TDrive_AgentPreStart(IOH_MultiIO));
    g_mio_saved = iosTDriveAgent;
    check("PreStart for the agent: the drive's PreStart runs", TDrive_AgentPreStart(IOH_MultiIO) && vio && vioReady && vio->vd.unit[0].present);
    check("... and asks the menu for no bus probe (rwRegScratch stays 0)", IO1[rwRegScratch] == 0);
    InitHndlr_TDriveAgent();

    bool same = true;
    for (unsigned i = 0; i < sizeof TD_Agent; i++) same = same && rd1((uint8_t)(TD_AgentOfs + i)) == TD_Agent[i];
    check("IO1 $DE0A..: the agent's bytes", same && TD_AgentOfs == 0x0A);
    check("IO1 $DE00-$DE09: open bus (the SwiftLink ACIA's and the MIDI interfaces' place)", rd1(0x00) == 0x77 && rd1(0x07) == 0x77 && rd1(0x09) == 0x77);
    wr1(0x80, 0x5C);
    check("IO1: the 6502's writes into the agent stay (its self-patched operands)", rd1(0x80) == 0x5C);
    InitHndlr_TDriveAgent();
    check("... and a new launch serves a fresh copy", rd1(0x80) == TD_Agent[0x80 - TD_AgentOfs]);

    check("IO2 $DF38/$DF39: Multi IO's descriptor, which the menu's loader checks before calling INSTALL",
          rd2(IOS_DescBase) == 'T' && rd2(IOS_DescBase + 1) == 'R' && rd2(IOS_DescBase + 2) == 0x20);
    check("IO2 $DF40: the mailbox registers", TD_AgentRegs == 0x40);
    check("IO2 $DF00-$DF37, $DF3E-$DF3F, $DF48-$DF7F: open bus (the REU and the mouse under Multi IO)",
          rd2(0x00) == 0x77 && rd2(0x37) == 0x77 && rd2(0x3E) == 0x77 && rd2(TD_AgentRegs + VIO_NREGS) == 0x77 && rd2(0x7F) == 0x77);
    check("IO2 $DF46: DEV0 (the SD unit, automatic: 8 until the first scan)", rd2(TD_AgentRegs + VIO_DEV0) == 8);

    // an INSTALL frame (entry 0) as the agent writes it: Y X A P, the return address low byte, ST, open files, DFLTN, DFLTO
    const uint8_t frame[] = { 0, 0, 0, 0x20, (uint8_t)(TD_AgentBase + 12 + 2), 0, 0, 0, 3 };
    for (unsigned i = 0; i < sizeof frame; i++) wr2((uint8_t)(VIO_WIN_OFS + i), frame[i]);
    wr2(TD_AgentRegs + VIO_CMD, VV_C_VEC);
    check("CMD: BUSY at once", rd2(TD_AgentRegs + VIO_STAT) == VIO_BUSY);
    PollingHndlr_TDriveAgent();
    check("after a poll: OK, and the answer starts with PEEK $FFD5 (INSTALL first reads the jump table's LOAD: which KERNAL)",
          rd2(TD_AgentRegs + VIO_STAT) == VIO_OK && rd2(VIO_WIN_OFS + 0) == VV_OP_PEEK && rd2(VIO_WIN_OFS + 1) == 0xD5 && rd2(VIO_WIN_OFS + 2) == 0xFF
          && rd2(VIO_WIN_OFS + 3) == 3);

    // a launch into C128 mode (upstream's C128Prg.ino calls TDrive_C128Launch, docs/DESIGN.md 55)
    EEPROM.write(eepAdNextIOHndlr, IOH_Swiftlink); IO1[rwRegNextIOHndlr] = IOH_Swiftlink; vioReady = false;
    check("C128 launch, default not TDrive: the Special IO stays, no PreStart", !TDrive_C128Launch() && IO1[rwRegNextIOHndlr] == IOH_Swiftlink && !vioReady);
    EEPROM.write(eepAdNextIOHndlr, IOH_MultiIO); IO1[rwRegNextIOHndlr] = IOH_MultiIO;
    check("C128 launch, Multi IO with TDrive: the agent, after the drive's PreStart", TDrive_C128Launch() && IO1[rwRegNextIOHndlr] == IOH_MultiIO
          && MultiIOLaunchCfg == miocTDriveAgent && vioReady && vio->vd.unit[0].present);

    printf("%s: %d failure(s)\n", fails ? "FAIL" : "PASS", fails);
    return fails ? 1 : 0;
}
