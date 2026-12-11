; HELDTEST: does C64 RAM stay intact while the TeensyROM+ holds the CPU by DMA? Stand-alone: no TDrive needed (docs/DESIGN.md 69).
; Runs on stock TeensyROM firmware under any Special IO (None, Kernal Replace, the REU, a TDrive handler); the host drives the
; DMAs with tools/heldtest.py (remote memory writes/reads, peeks, pause). While /DMA is held the CPU's address bus and R/W float,
; and every held cycle still reaches the firmware's bus snoop (fBusSnoop) and the C64's own RAM decode. What could go wrong there:
;   (1) Kernal Replace on a C64: KernalCheck's Skoe sense of the floating $FFFF read drives A14 low ($BFFF) with /EXROM+/GAME;
;       when R/W is low then, RAM $BFFF is written (the TDrive bug fixed in 0.9.0.80). Needs HIRAM "unknown" (a $01 write and no
;       $E000+ read since): mode A keeps it so all the time, mode B almost never (a misread held cycle would have to set it).
;   (2) Any handler: R/W left low or floating low in a held cycle writes RAM at the floating address ($FFFF) by the C64 itself.
;   (3) A snoop that watches for a write misreading a held cycle as one (the REU's $FF00 trigger: option "arm REU").
;   (4) The DMA start (safe freeze) landing inside the CPU's own writes: a lost store or stack push (own stores / stack checks; a
;       lost JSR push crashes the loop, which the host sees as a stopped loop counter).
; The program fills guard pages $1800-$CFFF and $E000-$FFFF (RAM under BASIC and the KERNAL too) and sweeps them one page per
; loop, banking the ROMs out ($01 = $35). The host's DMA target $1200-$17FF is not checked here (the host reads it back).
; Status for the host at $1100-$11FF (layout below), the same on screen; a changed guard byte is logged (the first 16 and a ring of
; the last 16), counted per data bit and direction, and repaired.
; Pattern: byte at hi:lo = lo EOR (hi * $3B + $C3); $FFFA-$FFFF hold vectors to an RTI.
CHROUT   = $FFD2
GETIN    = $FFE4
STOP     = $FFE1
SCR      = $0400

WBUF     = $1000            ; the CPU's own stores, rewritten and checked every loop
ST       = $1100            ; status block, read by tools/heldtest.py
S_MAGIC  = ST               ; "HT" while running, "QU" after RUN/STOP, 0 while starting
S_FLAGS  = ST+2             ; F_B, F_REU, F_BLANK, F_HASREU
S_LOOPS  = ST+3             ; 24-bit
S_SWEEP  = ST+6             ; 16-bit: full guard sweeps
S_GERR   = ST+8             ; 16-bit: guard bytes found changed
S_WERR   = ST+10            ; 16-bit: own stores / stack / SP wrong
S_REU    = ST+12            ; 16-bit: the armed REU command fired
S_NLOG   = ST+14            ; entries in S_LOG
S_VER    = ST+15
S_LAST   = ST+16            ; the last error: addr lo, hi, got, expected, kind
S_RIDX   = ST+21            ; next S_RING entry (0-15)
S_LOG    = ST+$20           ; NLOG x 5 bytes, the first errors
GP       = ST+$70           ; guard page being checked
HK       = ST+$71           ; its pattern key
TSP      = ST+$72
TX       = ST+$73
ELO      = ST+$74
EHI      = ST+$75
TD       = ST+$76           ; logerr: the changed bits
TM       = ST+$77           ; logerr: the bit looked at
S_RING   = ST+$80           ; NLOG x 5 bytes, the last errors (a ring; S_RIDX = the oldest once full)
S_UP     = ST+$D0           ; 8 x 16-bit: per data bit, how often it went 0 -> 1 (kinds 1-3)
S_DN     = ST+$E0           ; 8 x 16-bit: per data bit, how often it went 1 -> 0
REUSRC   = ST+$FF           ; the armed REU command's (stash) source byte
NLOG     = 16
VERSION  = 2

F_B      = 1                ; mode B: IRQ and KERNAL run (else mode A: $01 written every loop, SEI, no KERNAL reads)
F_REU    = 2                ; a REU stash waits for a write to $FF00
F_BLANK  = 4                ; screen blanked: only held cycles, no badlines
F_HASREU = 8

K_GUARD  = 1
K_STORE  = 2
K_STACK  = 3
K_SP     = 4
K_REU    = 5

tgot     = $F7
texp     = $F8
sptr     = $F9              ; $F9/$FA
ptr      = $FB              ; $FB/$FC
seedv    = $FD
ekind    = $FE

.macro INC16 addr               ; no label: a macro's label would end the caller's @ scope
        inc addr
        bne *+5                 ; past the 3-byte INC below
        inc addr+1
.endmacro

.macro PRINT s
        lda #<s
        ldx #>s
        jsr puts
.endmacro

; the bytes at src (n, most significant last) as hex at screen address scr
.macro SHOWN scr, src, n
        lda #<(scr)
        sta sptr
        lda #>(scr)
        sta sptr+1
        ldy #0
        .repeat n, i
        lda src+n-1-i
        jsr shx
        .endrep
.endmacro

.segment "LOADADDR"
        .word $0801
.segment "CODE"
        .word @next
        .word 10
        .byte $9E, "2061", 0
@next:  .word 0
        ldx #0
        txa
:       sta ST,x
        inx
        bne :-
        lda #VERSION
        sta S_VER
        lda #$93
        jsr CHROUT
        PRINT menun
@m:     jsr GETIN
        cmp #'A'
        beq @a
        cmp #'B'
        bne @m
        lda #F_B
        sta S_FLAGS
@a:     jsr CHROUT
        lda #13
        jsr CHROUT
        jsr reuprobe
        bcc @nreu
        lda S_FLAGS
        ora #F_HASREU
        sta S_FLAGS
        PRINT reuq
        jsr yesno
        bcc @nreu
        lda S_FLAGS
        ora #F_REU
        sta S_FLAGS
@nreu:  PRINT blankq
        jsr yesno
        bcc :+
        lda S_FLAGS
        ora #F_BLANK
        sta S_FLAGS
:       PRINT filln
        jsr gfill
        jsr layout
        tsx
        stx TSP
        lda S_FLAGS
        and #F_B
        bne :+
        sei                     ; mode A
        lda #$35
        sta $01
:       lda S_FLAGS
        and #F_BLANK
        beq :+
        lda $D011
        and #$EF
        sta $D011
:       lda S_FLAGS
        and #F_REU
        beq :+
        jsr reuarm
:       lda #$18
        sta GP
        lda #'H'
        sta S_MAGIC
        lda #'T'
        sta S_MAGIC+1

loop:   jsr forcea
        jsr stopk
        bcs quit
        lda S_FLAGS
        and #F_B
        beq :+
        jsr GETIN               ; mode B: a KERNAL call every loop (key ignored)
:       jsr stores
        jsr stack
        jsr gpage
        jsr forcea
        lda S_FLAGS
        and #F_REU
        beq :+
        jsr reuchk
:       inc S_LOOPS
        bne :+
        inc S_LOOPS+1
        bne :+
        inc S_LOOPS+2
:       jsr show
        jmp loop

quit:   lda #$37
        sta $01
        lda $D011
        ora #$10
        sta $D011
        cli
        lda #'Q'
        sta S_MAGIC
        lda #'U'
        sta S_MAGIC+1
        PRINT byen
        rts

nmirti: rti

; mode A: write $01 again, so a Kernal Replace check has HIRAM "unknown" until the next $E000+ read
forcea: lda S_FLAGS
        and #F_B
        bne :+
        lda #$35
        sta $01
:       rts

; carry set: RUN/STOP is down
stopk:  lda S_FLAGS
        and #F_B
        beq @a
        jsr STOP
        beq @y
@n:     clc
        rts
@a:     lda #$7F                ; mode A, no IRQ: the keyboard matrix itself (row 7, column 7)
        sta $DC00
        lda $DC01
        and #$80
        bne @n
@y:     sec
        rts

; ---- the CPU's own stores and stack ---------------------------------------------------------------------------------------
stores: lda S_LOOPS
        sta seedv
        ldy #0
@w:     tya
        eor seedv
        sta WBUF,y
        iny
        bne @w
@c:     tya
        eor seedv
        cmp WBUF,y
        beq @ok
        sta texp
        lda WBUF,y
        sta tgot
        sty ELO
        lda #>WBUF
        sta EHI
        lda #K_STORE
        sta ekind
        jsr logerr
        INC16 S_WERR
@ok:    iny
        bne @c
        rts

stack:  tsx
        stx TSP
        ldx #0
@p:     txa
        eor seedv
        pha
        inx
        cpx #16
        bne @p
        ldx #15
@q:     pla
        sta tgot
        txa
        eor seedv
        cmp tgot
        beq @o
        sta texp
        stx TX
        tsx
        stx ELO
        lda #1
        sta EHI
        lda #K_STACK
        sta ekind
        jsr logerr
        INC16 S_WERR
        ldx TX
@o:     dex
        bpl @q
        jsr j1                  ; a JSR chain: a lost push sends an RTS astray
        tsx
        cpx TSP
        beq @r
        stx tgot
        stx ELO
        lda TSP
        sta texp
        lda #1
        sta EHI
        lda #K_SP
        sta ekind
        jsr logerr
        INC16 S_WERR
        ldx TSP
        txs
@r:     rts
j1:     jsr j2
        rts
j2:     jsr j3
        rts
j3:     php
        plp
        rts

; ---- guard pages ----------------------------------------------------------------------------------------------------------
; HK = GP * $3B + $C3
hkcalc: ldx GP
        lda #$C3
:       clc
        adc #$3B
        dex
        bne :-
        sta HK
        rts

gfill:  lda #$18
        sta GP
@p:     lda GP
        sta ptr+1
        lda #0
        sta ptr
        jsr hkcalc
        ldy #0
:       tya
        eor HK
        sta (ptr),y
        iny
        bne :-
        jsr nextgp
        bcc @p
        ldy #5
:       lda vecs,y
        sta $FFFA,y
        dey
        bpl :-
        rts

; the next guard page; carry set after the last (GP back at $18)
nextgp: inc GP
        lda GP
        beq @w
        cmp #$D0
        bne @n
        lda #$E0
        sta GP
@n:     clc
        rts
@w:     lda #$18
        sta GP
        sec
        rts

gpage:  lda GP
        sta ptr+1
        lda #0
        sta ptr
        jsr hkcalc
        lda S_FLAGS
        and #F_B
        beq @nob                ; mode A: $35 all along
        lda GP
        cmp #$A0
        bcc @nob
        cmp #$C0
        bcc @bank
        cmp #$E0
        bcc @nob
@bank:  sei                     ; mode B: the ROMs out for this page only, each $01 write followed by a KERNAL-area read
        lda #$35
        sta $01
        lda $E000
        jsr vpage
        lda #$37
        sta $01
        lda $E000
        cli
        jmp @next
@nob:   jsr vpage
@next:  jsr nextgp
        bcc :+
        INC16 S_SWEEP
:       rts

vpage:  ldy #0
@l:     tya
        eor HK
        cmp (ptr),y
        bne @bad
@n:     iny
        bne @l
        rts
@bad:   sta texp
        lda GP
        cmp #$FF
        bne @real
        cpy #$FA
        bcc @real
        lda vecs-$FA,y
        sta texp
        cmp (ptr),y
        beq @n
@real:  lda (ptr),y
        sta tgot
        sty ELO
        lda GP
        sta EHI
        lda #K_GUARD
        sta ekind
        jsr logerr
        INC16 S_GERR
        lda GP                  ; repair, but never write $FF00 while a REU command waits for it
        cmp #$FF
        bne :+
        cpy #0
        bne :+
        lda S_FLAGS
        and #F_REU
        bne @n
:       lda texp
        sta (ptr),y
        jmp @n

; ELO/EHI, tgot, texp, ekind -> S_LAST and, while there is room, S_LOG. Keeps Y.
logerr: lda ELO
        sta S_LAST
        lda EHI
        sta S_LAST+1
        lda tgot
        sta S_LAST+2
        lda texp
        sta S_LAST+3
        lda ekind
        sta S_LAST+4
        lda S_NLOG
        cmp #NLOG
        bcs @full
        asl
        asl
        adc S_NLOG
        tax
        lda ELO
        sta S_LOG,x
        lda EHI
        sta S_LOG+1,x
        lda tgot
        sta S_LOG+2,x
        lda texp
        sta S_LOG+3,x
        lda ekind
        sta S_LOG+4,x
        inc S_NLOG
@full:  lda S_RIDX              ; the ring of the last NLOG
        asl
        asl
        adc S_RIDX              ; carry clear: S_RIDX < 16
        tax
        lda ELO
        sta S_RING,x
        lda EHI
        sta S_RING+1,x
        lda tgot
        sta S_RING+2,x
        lda texp
        sta S_RING+3,x
        lda ekind
        sta S_RING+4,x
        lda S_RIDX
        clc
        adc #1
        and #NLOG-1
        sta S_RIDX
        lda ekind               ; per-bit tally of data bytes (not SP or REU entries)
        cmp #K_SP
        bcs @nt
        lda tgot
        eor texp
        sta TD
        lda #1
        sta TM
        ldx #0
@b:     lda TD
        and TM
        beq @nx
        lda tgot
        and TM
        beq @dn
        inc S_UP,x
        bne @nx
        inc S_UP+1,x
        jmp @nx
@dn:    inc S_DN,x
        bne @nx
        inc S_DN+1,x
@nx:    inx
        inx
        asl TM
        bne @b
@nt:    lda #2                  ; border red from the first error on
        sta $D020
        rts

; ---- REU ------------------------------------------------------------------------------------------------------------------
; carry set: REU registers answer (the C64 base address reads back)
reuprobe:
        lda #$55
        sta $DF02
        lda #$AA
        sta $DF03
        lda $DF02
        cmp #$55
        bne @n
        lda $DF03
        cmp #$AA
        bne @n
        sec
        rts
@n:     clc
        rts

; one byte from REUSRC to REU 0, executed on a write to $FF00 (command $80: execute, $FF00 trigger, stash)
reuarm: lda #<REUSRC
        sta $DF02
        lda #>REUSRC
        sta $DF03
        lda #0
        sta $DF04
        sta $DF05
        sta $DF06
        sta $DF08
        sta $DF09
        sta $DF0A
        lda #1
        sta $DF07
        lda #$80
        sta $DF01
        lda $DF00               ; clear the status
        rts

reuchk: lda $DF00
        sta tgot
        and #$40                ; end of block: it ran
        beq @r
        INC16 S_REU
        lda #0
        sta ELO
        sta texp
        lda #$FF
        sta EHI
        lda #K_REU
        sta ekind
        jsr logerr
        jsr reuarm
@r:     rts

; ---- screen ---------------------------------------------------------------------------------------------------------------
show:   SHOWN SCR+5*40+10, S_LOOPS, 3
        SHOWN SCR+6*40+10, S_SWEEP, 2
        SHOWN SCR+7*40+10, S_GERR, 2
        SHOWN SCR+8*40+10, S_WERR, 2
        SHOWN SCR+9*40+10, S_REU, 2
        lda S_NLOG
        beq @r
        SHOWN SCR+12*40+10, S_LAST, 2
        SHOWN SCR+12*40+15, S_LAST+2, 1
        SHOWN SCR+12*40+19, S_LAST+3, 1
        SHOWN SCR+12*40+23, S_LAST+4, 1
@r:     rts

; A as two hex screen codes at (sptr),y; Y += 2
shx:    pha
        lsr
        lsr
        lsr
        lsr
        jsr @n
        pla
        and #$0F
@n:     cmp #10
        bcc @d
        sbc #9                  ; carry set: 10-15 -> screen codes 1-6 (A-F)
        bne @s
@d:     ora #$30
@s:     sta (sptr),y
        iny
        rts

layout: lda #$93
        jsr CHROUT
        PRINT hdr
        lda S_FLAGS
        and #F_B
        bne :+
        PRINT modean
        jmp :++
:       PRINT modebn
:       lda S_FLAGS
        and #F_REU
        beq :+
        PRINT reun
        jmp :++
:       PRINT noreun
:       PRINT bodyn
        rts

; Y or N from the keyboard, echoed; carry set for Y
yesno:  jsr GETIN
        cmp #'Y'
        beq @y
        cmp #'N'
        bne yesno
        jsr CHROUT
        lda #13
        jsr CHROUT
        clc
        rts
@y:     jsr CHROUT
        lda #13
        jsr CHROUT
        sec
        rts

puts:   sta sptr
        stx sptr+1
        ldy #0
:       lda (sptr),y
        beq :+
        jsr CHROUT
        iny
        bne :-
:       rts

.segment "RODATA"
vecs:   .word nmirti, nmirti, nmirti   ; $FFFA NMI, $FFFC reset, $FFFE IRQ/BRK (RAM, seen with $01 = $35)
menun:  .byte "HELDTEST: C64 RAM WHILE THE TR+ HOLDS", 13
        .byte "THE CPU BY DMA (NO TDRIVE NEEDED)", 13, 13
        .byte "A = $01 WRITTEN EVERY LOOP, IRQ OFF,", 13
        .byte "    NO KERNAL READS (HIRAM SENSE OPEN)", 13
        .byte "B = NORMAL: IRQ ON, KERNAL CALLED", 13, 13
        .byte "MODE (A/B)? ", 0
reuq:   .byte "ARM A REU $FF00 TRIGGER (Y/N)? ", 0
blankq: .byte "BLANK THE SCREEN (Y/N)? ", 0
filln:  .byte "FILLING GUARDS...", 13, 0
hdr:    .byte "HELDTEST V2: RAM WHILE THE TR+ HOLDS", 13, 13, 0
modean: .byte "MODE A: $01 FORCED, IRQ OFF, NO KERNAL", 13, 0
modebn: .byte "MODE B: NORMAL, IRQ AND KERNAL RUN", 13, 0
reun:   .byte "REU $FF00 TRIGGER ARMED", 13, 0
noreun: .byte "NO REU TRIGGER", 13, 0
bodyn:  .byte 13, "LOOPS", 13
        .byte "SWEEPS", 13
        .byte "GUARD ERR", 13
        .byte "CPU ERR", 13
        .byte "REU FIRED", 13, 13
        .byte "LAST:     ADDR GOT EXP KIND", 13, 13, 13
        .byte "GUARDS $1800-$CFFF, $E000-$FFFF", 13
        .byte "HOST: TOOLS/HELDTEST.PY (DMA AT $1200)", 13
        .byte "RUN/STOP QUITS", 13, 0
byen:   .byte 13, "BYE", 13, 0
