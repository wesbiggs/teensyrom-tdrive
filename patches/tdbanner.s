; Power-on banner with the virtual drives' device numbers. The top line stays stock; the second becomes
;      64K RAM  38911 FREE  TDRIVE SD 8 USB 9
; one leading space and 38 characters, like the stock " 64K RAM SYSTEM  38911 BASIC BYTES FREE". The drive field is always 10 wide:
; "SD 8" / "SD10" / "NOSD", a space, "USB 9" / "USB11" / "NOUSB". Without the TDrive firmware the line is the stock one.
;
; BASIC's start-up message routine (INITMS, $E422, in the KERNAL chip) prints the banner string at $E473 (`JSR STROUT` at $E42D),
; the free bytes ($BDCD, no leading space), then " BASIC BYTES FREE" + CR ($E460, from $E43D) and ends in `JMP $A644` (NEW). The banner
; string now ends after the top line and its two CRs; its `JSR` goes to td_head, which prints it and then the start of the second line
; (stock or ours), and $E43D jumps to td_banner, which prints the rest of the line, the CR, and goes on to NEW.
;
; The mailbox is not live yet when this runs (the TR's menu handler owns IO1 until the program has been loaded), so the numbers
; travel in the KERNAL image: td_units, the two bytes after the tag "TDUNITS:" (not printed; TD_BannerUnits in firmware/IOH_TDrive.c
; searches the image for it), are written by the firmware into the image it serves, before the C64 starts: per unit (SD, USB)
; $FE = absent, 8-30 = a fixed number (U0>), $FF = automatic. An automatic unit gets the first number from 8 up that nobody answers on
; the real serial bus and that the other unit has not fixed, SD first, which is what the bus scan of the run's first disk access
; (bus_scan in tdrive.s) will give it: the probe is the same LISTEN + SECOND $6F, but through the stock routines without the mailbox
; hooks (iec_listen through chk_listen, which skips a stuck DATA line, / iec_second / iec_unlsn). A unit with no number (absent, or every number taken) shows as "NOSD" / "NOUSB".
; The image as built says 0 / 0 (no TDrive firmware wrote it: plain Kernal Replace, an older firmware, or this KERNAL is in the
; machine itself, an EPROM or a MEGA65 core): then the same two bytes are taken from the TR menu's IO1 at $DE3C-$DE3F when the tag
; $D6 $64 reads there (TD_BannerRegs; the menu prints the banner itself, under its own handler); else the stock line.
;
; Code in reclaimed tape space $FB97-$FCD0 (tape-only routines: called only from tape code at $F8A1-$F8D6 and from the tape
; code tdrive.s already reclaimed). Zero page $FB-$FE: no program is running yet.

.import chk_listen, iec_second, iec_unlsn

ST    = $90
N     = $FB                 ; the number being tried for an automatic unit
RES   = $FC                 ; $FC SD, $FD USB: the number to show (8-30), anything else = none
UNIT  = $FE                 ; 0 SD, 1 USB
STROUT = $AB1E              ; BASIC: print the 0-terminated string at A/Y
CHROUT = $FFD2
NEW    = $A644
S_FREE = $E460              ; stock " BASIC BYTES FREE", CR
S_RAM_STOCK = $E49A         ; stock " 64K RAM SYSTEM  ", 0 (its first byte is now the 0 that ends the top lines; tools/build.py checks the rest)
MENU_REGS = $DE3C           ; the TR menu's IO1 offsets 60-63 (TD_BannerRegs in firmware/IOH_TDrive.c)

.segment "P_E42D"
        jsr td_head             ; was JSR STROUT (the banner string at $E473)
.segment "P_E43D"
        jmp td_banner           ; was LDA #<S_FREE / LDY #>S_FREE / JSR STROUT / JMP NEW
.segment "P_E49A"
        .byte 0                 ; the banner string at $E473 ends after the top line and its two CRs (was " 64K RAM SYSTEM  ", 0)

.segment "P_FB97"
; the top lines (A/Y = the string at $E473), then the start of the second line
td_head:
        jsr STROUT
        ldx #1                  ; the unit bytes the firmware wrote into the image it serves...
@img:   lda td_units,x
        sta RES,x
        dex
        bpl @img
        jsr have_fw
        bne @vd
        lda MENU_REGS           ; ...else, for a TDrive KERNAL the C64 holds itself (an EPROM, a MEGA65 core), the copy the firmware
        cmp #$D6                ; puts in the TR menu's IO1 ($DE3C-$DE3F: the tag $D6 $64, then SD, USB; docs/DESIGN.md 46), whose
        bne @stock              ; handler still answers there: the menu prints this banner itself, before the program is loaded
        lda MENU_REGS+1
        cmp #$64
        bne @stock
        ldx #1
@reg:   lda MENU_REGS+2,x        ; (with the tag the firmware always writes both: $FE, $FF or a number, never 0)
        sta RES,x
        dex
        bpl @reg
@vd:    lda #<s_ram
        ldy #>s_ram
        jmp STROUT
@stock: lda #' '                ; the stock " 64K RAM SYSTEM  ": the ROM's own text after the cut at $E49A (RES is 0 0)
        jsr CHROUT
        lda #<(S_RAM_STOCK+1)
        ldy #>(S_RAM_STOCK+1)
        jmp STROUT

; Z=1 when no TDrive firmware wrote the unit bytes (RES = 0 0: the stock line)
have_fw:
        lda RES
        ora RES+1
        rts

; after the free bytes: the rest of the second line, CR, NEW
td_banner:
        jsr have_fw
        bne @vd
        lda #<S_FREE            ; the stock ending, CR included
        ldy #>S_FREE
        jsr STROUT
        jmp NEW
@vd:    lda #7
        sta N
        ldx #0
@unit:  stx UNIT
        lda RES,x               ; the unit's byte (td_head copied them here); replaced by its result below
        cmp #$FF
        bne @keep               ; fixed, or absent ($FE / 0: not 8-30, shown as "NO..")
@try:   inc N                   ; automatic: the next number that is free
        lda N
        cmp #31
        bcs @none               ; none left
        cmp RES                 ; fixed by a unit (comparing with our own $FF, or with SD's result while USB is tried, is harmless)
        beq @try
        cmp RES+1
        beq @try
        jsr probe
        bcs @try                ; a real device answers there
        lda N
        bne @keep               ; (always: N >= 8)
@none:  lda #0
@keep:  ldx UNIT
        sta RES,x
        inx
        cpx #2
        bcc @unit

        lda #<s_tdrive
        ldy #>s_tdrive
        jsr STROUT              ; " FREE  TDRIVE "
        ldx #0
@field: stx UNIT
        lda RES,x
        cmp #8
        bcc @no
        cmp #31
        bcs @no
        pha
        jsr name
        pla
        jsr prdec2              ; "SD 8", "SD10", "USB 9", "USB11"
        jmp @sep
@no:    lda #'N'
        jsr CHROUT
        lda #'O'
        jsr CHROUT
        jsr name                ; "NOSD", "NOUSB"
@sep:   ldx UNIT
        bne @cr
        lda #' '
        jsr CHROUT
        ldx #1
        bne @field
@cr:    lda #$0D
        jsr CHROUT
        jmp NEW

; print "SD" or "USB" for UNIT
name:   ldx UNIT
        lda names,x
        ldy #>s_sd
        jmp STROUT

; C=1 when a device on the real serial bus answers at N (LISTEN N, SECOND $6F, UNLSN, as OPEN15,N,15 starts), C=0 when not.
probe:  lda #0
        sta ST
        lda N
        jsr chk_listen          ; (iec_listen, unless DATA is stuck low: then DEVICE NOT PRESENT at once, tdrive.s)
        lda ST
        bmi @none               ; nothing on the bus at all
        lda #$6F
        jsr iec_second
        lda ST
        bmi @none
        jsr iec_unlsn
        sec
        rts
@none:  lda #0
        sta ST                  ; forget the DEVICE NOT PRESENT of the probe
        clc
        rts

; print A (8-30) in decimal, two wide: a space instead of a leading zero
prdec2: ldx #'0'
        sec
@ten:   sbc #10
        bcc @ones
        inx
        bcs @ten
@ones:  adc #10 + '0'           ; C=0 here
        pha
        txa
        cmp #'0'
        bne @tens
        lda #' '
@tens:  jsr CHROUT
        pla
        jmp CHROUT

s_ram:  .byte " 64K RAM  ", 0
s_tdrive:
        .byte " FREE  TDRIVE ", 0
s_sd:   .byte "SD", 0
s_usb:  .byte "USB", 0
names:  .byte <s_sd, <s_usb
.assert >s_sd = >s_usb, error, "name expects SD and USB in one page"
        .byte "TDUNITS:"        ; the tag the firmware finds td_units by
td_units:
        .byte 0, 0              ; written by the firmware: SD, USB ($FE absent, 8-30 fixed, $FF automatic; 0 0 = not written)
td_banner_end:
.assert td_banner_end <= $FCD1, lderror, "banner code overflows the reclaimed tape routines into $FCD1 (used by serial SAVE)"
