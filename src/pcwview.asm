;; CPC Slideshow -- the viewer for the Amstrad PCW 8256/8512 (the Schneider
;; Joyce).  GPL-3.
;;
;; PCWVIEW.BIN: 512 bytes of boot sector, then the viewer (4 KB at most).
;; tools/mkpcwdisk.py puts them on track 0 -- sector 1, sectors 2-9 -- of a
;; 180K PCW disc whose pictures are ordinary CP/M files, NAME.SPC: the
;; screen's 23040 bytes as the PCW keeps them (32 character rows of 720
;; bytes; in a row, 90 columns of 8 bytes, one for each of its lines; bit 7
;; the leftmost dot).  tools/build.py --pcw assembles it once for each disc,
;; with that disc's playlist (playlist.inc).
;;
;; THE BOOT SECTOR is CPC Lisp's (its mach/pcw/boot.asm): the PCW's boot
;; program reads track 0's sector 1 to &F000 and, if its 512 bytes add up
;; to &FF, starts it at &F010 -- blocks 0-3 at &0000-&FFFF, the interrupts
;; off, the motor on, the head on track 0.  It reads sectors 2-9 to &2000
;; and starts the viewer; its uPD765 routines (polled, no interrupts) are
;; the viewer's too.
;;
;; THE VIEWER reads the directory, loads every picture into RAM (block 5
;; up: seven pictures take 161 KB, so an 8256 has room), stops the motor,
;; and from then on never touches the disc.  The screen hardware reads
;; each of its 256 lines from wherever the roller RAM says, in blocks 0-7:
;; two screens are kept, the one shown and the one behind, and a
;; transition rewrites the roller a line at a time (wipes, blinds, a
;; dissolve, opening from the middle) or scrolls the new picture in with
;; the origin register (&F6).  Then the next picture is copied behind.
;;
;;   block 0  this code (&2000), the directory (&1000), the roller tables,
;;            the stack
;;   block 1  screen 0, rows 0-21      block 2  screen 1, rows 0-21
;;   block 3  screen 0, rows 22-31; the roller RAM (&1E00); the boot
;;            sector (&3000); the keyboard (its last 16 bytes)
;;   block 4  screen 1, rows 22-31     blocks 5-15  the pictures
;;
;; Timing is the 300 Hz interrupt (IM 1), as CP/M and CPC Lisp have it: its
;; routine reads the ticks from &F4.  (Read with the interrupts off, that
;; counter counted in ZEsarUX but stood still on a real 8256.)  The disc
;; routines turn the interrupts off; vw_tick turns them on again.  Any key
;; shows the next picture at once.

P_FDCST     equ #00             ; the uPD765: main status, data
P_FDCDAT    equ #01
P_MAP1      equ #F1             ; what the Z80 sees at &4000, &8000: &80 + a block
P_MAP2      equ #F2
P_TICKS     equ #F4             ; read: the 300 Hz ticks since (0-15)
P_ROLLER    equ #F5             ; the roller RAM: block * 32 + offset / 512
P_ORIGIN    equ #F6             ; the roller line at the top of the screen
P_VIDEO     equ #F7             ; bit 6 the screen on, bit 7 inverse
P_SYS       equ #F8             ; read: bit 5 the controller's interrupt
SC_REBOOT   equ 1
SC_FDCNONE  equ 4               ; the controller's interrupts nowhere: polled
SC_TCON     equ 5               ; the controller's terminal count on, off
SC_TCOFF    equ 6
SC_MOTOFF   equ 10
SC_BEEPON   equ 11
SC_BEEPOFF  equ 12

DIRBUF      equ #1000           ; the directory: 64 entries
TAB0        equ #1800           ; the roller's words for screen 0, 256 of them
TAB1        equ #1A00           ;   and for screen 1
ORDER       equ #1C00           ; the dissolve's order of the lines
STACK       equ #2000
VIEWER      equ #2000

SPLIT       equ 22              ; the rows in a screen's first block
BL_STORE    equ 5               ; the pictures: 23 KB each from block 5 on
PIC_KB      equ 23
ROLLER      equ #DE00           ; block 3's &1E00, seen at &C000
ROLLER_PORT equ 3*32+#1E00/512
KEYS        equ #FFF0           ; the keyboard: bytes 0-10 are keys
SPT         equ 9               ; the disc: 9 sectors a track, one side,
DIRLS       equ 9               ;   track 0 reserved, 1 KB blocks

;; ---------------------------------------------------------------------------
;; THE BOOT SECTOR

    org #F000
spec:       db 0,0,40,9,2,1,3,2,#2A,#52,0,0,0,0,0   ; 180 KB, PCW/CP/M's
            db 0                ; mkpcwdisk.py's: the sector's sum &FF
    assert $ == #F010
    ld hl,VIEWER                ; track 0's sectors 2-9: the viewer
    ld bc,#0800
    ld de,#0002
    call fd_read
    jp c,vw_start
    ld a,SC_BEEPON              ; it cannot be read: a beep, and stop
    out (P_SYS),a
    ld bc,0
.w: ex (sp),hl
    ex (sp),hl
    dec bc
    ld a,b
    or c
    jr nz,.w
    ld a,SC_BEEPOFF
    out (P_SYS),a
    halt

;; fd_read: C = cylinder, D = head, E = the first sector, B = how many (to
;; the track's end at most), HL = where -> carry if they were read (three
;; tries), HL past them.  The interrupts off.
fd_read:
    ld a,3
    ld (fd_try),a
.again:
    di
    ld a,c
    ld (fc_cyl),a
    ld a,d
    ld (fc_head),a
    add a,a
    add a,a
    ld (fc_hu),a                ; the head, unit 0
    ld a,e
    ld (fc_sec),a
    add a,b
    dec a
    ld (fc_eot),a
    push bc
    push de
    push hl
    ld a,b
    add a,a
    ld d,a
    ld e,0                      ; DE = the bytes: 512 a sector
    push de
    ld hl,fc_read
    ld b,9
    call fd_out
    pop de
    pop hl
    push hl
    ld c,P_FDCDAT
.d:
    in a,(P_FDCST)
    rlca
    jr nc,.d                    ; until a byte is there
    and #40                     ; (bit 5) the execution phase still?
    jr z,.res                   ; no: it ended early
    ini
    dec de
    ld a,d
    or e
    jr nz,.d
    ld a,SC_TCON                ; the terminal count: the transfer's end
    out (P_SYS),a
.res:
    push hl
    call fd_in
    pop hl
    ld a,SC_TCOFF
    out (P_SYS),a
    pop de                      ; (where it started)
    ld a,(fd_r)                 ; ST0
    and #C0
    jr z,.ok
    cp #40                      ; abnormal, but only the track's end (EN)?
    jr nz,.bad
    ld a,(fd_r+1)
    cp #80
    jr nz,.bad
.ok:
    pop de
    pop bc
    scf
    ret
.bad:
    ex de,hl                    ; HL = where it started
    pop de
    pop bc
    ld a,(fd_try)
    dec a
    ld (fd_try),a
    jr nz,.again
    or a
    ret

;; fd_out: HL = command bytes, B = how many -> to the controller.  A lost.
fd_out:
    in a,(P_FDCST)
    rlca
    jr nc,fd_out                ; until it is ready
    rlca
    jr c,.drop                  ; it has something to say: taken, dropped
    ld a,(hl)
    out (P_FDCDAT),a
    inc hl
    ex (sp),hl                  ; (12 us before the status again)
    ex (sp),hl
    djnz fd_out
    ret
.drop:
    in a,(P_FDCDAT)
    jr fd_out
;; fd_in: the controller's result bytes -> fd_r (up to 7, the rest dropped).
;; A, B, HL lost.
fd_in:
    ld hl,fd_r
    ld b,7
.r:
    in a,(P_FDCST)
    rlca
    jr nc,.r
    rlca
    ret nc                      ; it wants a command: all read
    in a,(P_FDCDAT)
    ld (hl),a
    ex (sp),hl
    ex (sp),hl
    ld a,b
    or a
    jr z,.r
    dec b
    inc hl
    jr .r

;; fd_seek: C = a cylinder -> the head there; carry if it went.  A, B, HL
;; lost.
fd_seek:
    ld a,c
    ld (fc_ncn),a
    ld hl,fc_seek
    ld b,3
    di
    call fd_out
;; the seek's end awaited (at most some 3 s) -> carry if it ended normally
;; on cylinder C
    ld hl,0
    ld b,6
.w:
    in a,(P_SYS)
    and #20
    jr nz,.int
    dec hl
    ld a,h
    or l
    jr nz,.w
    djnz .w
    or a                        ; (no end: no carry)
    ret
.int:
    ld hl,fc_sis
    ld b,1
    call fd_out
    call fd_in
    ld a,(fd_r)
    and #F8
    cp #20                      ; seek end, normal
    ret nz
    ld a,(fd_r+1)               ; the cylinder it is on
    cp c
    scf
    ret z
    or a
    ret

;; the commands
fc_read:    db #66              ; READ DATA: MFM, deleted marks skipped
fc_hu:      db 0                ;   head * 4 + unit
fc_cyl:     db 0
fc_head:    db 0
fc_sec:     db 0
            db 2                ;   512 bytes
fc_eot:     db 0
            db #2A,#FF
fc_seek:    db #0F,0            ; SEEK unit 0, head 0, to
fc_ncn:     db 0
fc_sis:     db 8                ; SENSE INTERRUPT STATUS
fd_try:     db 0
fd_r:       defs 7,0            ; the result bytes

bs_end:
    assert bs_end <= #F200
    defs #F200-$,0

;; ---------------------------------------------------------------------------
;; THE VIEWER

    org VIEWER,#F200

vw_start:
    di
    ld sp,STACK
    ld a,SC_FDCNONE             ; the controller polled (bit 5 of &F8), never
    out (P_SYS),a               ;   an interrupt
    ld a,#C3                    ; the 300 Hz interrupt: IM 1, vw_int
    ld (#0038),a
    ld hl,vw_int
    ld (#0039),hl
    im 1
    xor a
    ld (ticks),a
    call vw_tables
    xor a
    call vw_clear               ; both screens blank,
    ld a,1
    call vw_clear
    ld hl,TAB0                  ;   screen 0 shown
    call vw_roller
    ld a,ROLLER_PORT
    out (P_ROLLER),a
    xor a
    out (P_ORIGIN),a
    ld a,#40
    out (P_VIDEO),a
    ; the directory: blocks 0 and 1
    ld hl,DIRLS
    ld b,4
    ld de,DIRBUF
    call vw_run
    ld a,2
    jp nc,vw_fail
    ; the first picture, a cell of a bar for each 1 KB, then on show
    xor a
    ld (bar),a
    call vw_load
    xor a
    ld (cur),a
    ld (front),a
    call vw_next
    ; the others, behind it
    ld a,1
.more:
    ld hl,pl_count
    cp (hl)
    jr nc,.loaded
    push af
    call vw_load
    pop af
    inc a
    jr .more
.loaded:
    ld a,SC_MOTOFF
    out (P_SYS),a
    di
    xor a                       ; (the ticks so far: none)
    ld (ticks),a
.show:
    ld a,(cur)                  ; this picture's seconds,
    call vw_entry
    ld de,11
    add hl,de
    ld e,(hl)
    inc hl
    ld d,(hl)
    call vw_wait                ;   or a key
    ld a,(cur)                  ; then the next
    inc a
    ld hl,pl_count
    cp (hl)
    jr c,.n
    xor a
.n:
    ld (cur),a
    call vw_next
    jr .show

;; vw_next: picture (cur) copied behind and brought on by its transition
vw_next:
    ld a,(front)
    xor 1
    ld (back),a
    ld a,(cur)
    call vw_copy
    ld a,(cur)
    call vw_entry
    ld de,13
    add hl,de
    ld a,(hl)                   ; the transition
    call vw_trans
    ld a,(back)
    ld (front),a
    ret

;; vw_entry: A = a picture -> HL = its playlist entry: the name (11), the
;; seconds (2), the transition (1)
vw_entry:
    ld l,a
    ld h,0
    add hl,hl
    ld e,l
    ld d,h                      ; 2a
    add hl,hl
    add hl,hl
    add hl,hl                   ; 16a
    or a
    sbc hl,de                   ; 14a
    ld de,pl_entries
    add hl,de
    ret

;; ---------------------------------------------------------------------------
;; LOADING

;; vw_load: A = a picture -> its file read to its place: 23 KB from block 5
;; + 23 KB * A.  The file's extents in order; each 1 KB block's two sectors
;; to the window at &4000.
vw_load:
    ld (ld_pic),a
    ld e,a
    ld d,0
    ld hl,0
    ld b,PIC_KB
.m:
    add hl,de
    djnz .m
    ld (ld_kb),hl               ; where it goes, in KB from block 5
    xor a
    ld (ld_ext),a
    ld (ld_found),a
.ext:
    call vw_find                ; IX = the extent's directory entry
    jr nc,.done
    ld a,1
    ld (ld_found),a
    ld b,16
    push ix
    pop hl
    ld de,16
    add hl,de                   ; its block numbers
.blk:
    ld a,(hl)
    or a
    jr z,.done                  ; (the file's last blocks)
    push bc
    push hl
    ld l,a
    ld h,0
    add hl,hl
    ld de,DIRLS
    add hl,de                   ; its first sector
    push hl
    ld hl,(ld_kb)
    ld a,l                      ; KB / 16: the block, KB mod 16 * 1024 the place
    and 15
    add a,a
    add a,a
    add a,#40
    ld d,a
    ld e,0
    add hl,hl
    add hl,hl
    add hl,hl
    add hl,hl                   ; H = KB / 16
    ld a,h
    add a,#80+BL_STORE
    out (P_MAP1),a
    pop hl
    ld b,2
    call vw_run
    ld a,#81
    out (P_MAP1),a
    ld a,3
    jp nc,vw_fail
    ld hl,(ld_kb)
    inc hl
    ld (ld_kb),hl
    ld a,(ld_pic)               ; the first picture: a cell of the bar
    or a
    call z,vw_cell
    pop hl
    pop bc
    inc hl
    djnz .blk
    ld hl,ld_ext
    inc (hl)
    jr .ext
.done:
    ld a,(ld_found)             ; no extent at all: not on the disc
    or a
    ret nz
    ld a,4
    jp vw_fail

;; vw_find: the picture (ld_pic)'s extent (ld_ext) -> IX = its directory
;; entry, carry; no carry if there is none
vw_find:
    ld a,(ld_pic)
    call vw_entry
    ex de,hl                    ; DE = the name
    ld ix,DIRBUF
    ld b,64
.ent:
    ld a,(ix+0)
    or a
    jr nz,.next                 ; user 0 only
    ld a,(ix+14)
    or a
    jr nz,.next
    ld a,(ld_ext)
    cp (ix+12)
    jr nz,.next
    push bc
    push de
    push ix
    pop hl
    inc hl
    ld b,11
.cmp:
    ld a,(hl)
    and #7F
    ex de,hl
    cp (hl)
    ex de,hl
    jr nz,.no
    inc hl
    inc de
    djnz .cmp
    pop de
    pop bc
    scf
    ret
.no:
    pop de
    pop bc
.next:
    push de
    ld de,32
    add ix,de
    pop de
    djnz .ent
    or a
    ret

;; vw_run: HL = a logical sector, B = how many, DE = where -> read, a
;; track's part at a time; carry if it went
vw_run:
    ld a,b
    ld (rn_n),a
    ld (rn_dst),de
.l:
    ld a,(rn_n)
    or a
    scf
    ret z
    ld (rn_ls),hl
    ld de,SPT                   ; HL / 9: C = the track, L = the sector
    ld c,0
.t:
    or a
    sbc hl,de
    jr c,.tr
    inc c
    jr .t
.tr:
    add hl,de
    ld a,SPT
    sub l
    ld b,a                      ; the sectors left on the track
    ld a,(rn_n)
    cp b
    jr nc,.max
    ld b,a
.max:
    ld a,b
    ld (rn_cnt),a
    ld e,l
    inc e                       ; the sector, from 1
    ld d,0                      ; head 0
    ld a,(rn_cyl)
    cp c
    jr z,.on
    push bc
    push de
    call fd_seek
    pop de
    pop bc
    ret nc
    ld a,c
    ld (rn_cyl),a
.on:
    ld a,(rn_cnt)
    ld b,a
    ld hl,(rn_dst)
    call fd_read
    ret nc
    ld (rn_dst),hl
    ld a,(rn_cnt)
    ld c,a
    ld b,0
    ld hl,(rn_ls)
    add hl,bc
    ld a,(rn_n)
    sub c
    ld (rn_n),a
    jr .l

;; vw_cell: the next cell of the loading bar lit, on screen 0's row 15
vw_cell:
    ld a,(bar)
    inc a
    ld (bar),a
    add a,33
    ld l,a
    ld h,0
    add hl,hl
    add hl,hl
    add hl,hl
    ld de,#4000+15*720+2
    add hl,de
    ld b,4
.c:
    ld (hl),#FF
    inc hl
    djnz .c
    ret

;; vw_fail: A = what went wrong -> the screen bright, A beeps; the SPACE
;; bar boots afresh
vw_fail:
    di
    ld sp,STACK
    ld d,a
    ld a,#C0
    out (P_VIDEO),a
    ld a,SC_MOTOFF
    out (P_SYS),a
.beep:
    ld a,SC_BEEPON
    out (P_SYS),a
    call .pause
    ld a,SC_BEEPOFF
    out (P_SYS),a
    call .pause
    dec d
    jr nz,.beep
.key:
    ld a,(KEYS+5)               ; SPACE
    bit 7,a
    jr z,.key
    ld a,SC_REBOOT
    out (P_SYS),a
    jr $
.pause:
    ld bc,0
.w:
    ex (sp),hl
    ex (sp),hl
    dec bc
    ld a,b
    or c
    jr nz,.w
    ret

;; ---------------------------------------------------------------------------
;; THE SCREENS

;; vw_tables: TAB0, TAB1 -- each screen's 256 roller words: block * 8192 +
;; the row's offset / 2 + the line in the row; ORDER -- the lines in a
;; scrambled order, for the dissolve (an 8-bit LFSR's 255, and line 0)
vw_tables:
    ld ix,TAB0
    ld bc,1*256+3               ; screen 0: blocks 1 and 3
    call .tab
    ld ix,TAB1
    ld bc,2*256+4               ; screen 1: blocks 2 and 4
    call .tab
    ld hl,ORDER
    ld (hl),0
    inc hl
    ld a,1
.o:
    ld (hl),a
    inc hl
    add a,a                     ; x^8 + x^4 + x^3 + x^2 + 1
    jr nc,.o1
    xor #1D
.o1:
    cp 1
    jr nz,.o
    ret
.tab:
    ld e,0                      ; the row
.row:
    ld a,e
    ld d,b
    cp SPLIT
    jr c,.lo
    sub SPLIT
    ld d,c
.lo:
    ld l,a                      ; HL = row * 360
    ld h,0
    push de
    ld e,l
    ld d,h
    add hl,hl
    add hl,hl
    add hl,hl
    add hl,de                   ; *9
    add hl,hl
    add hl,hl
    add hl,hl
    ld e,l
    ld d,h
    add hl,hl
    add hl,hl
    add hl,de                   ; *360
    pop de
    ld a,d                      ; the block, in bits 13-15
    rrca
    rrca
    rrca
    or h
    ld h,a
    ld d,8
.line:
    ld (ix+0),l
    ld (ix+1),h
    inc ix
    inc ix
    inc l
    dec d
    jr nz,.line
    inc e
    ld a,e
    cp 32
    jr c,.row
    ret

;; vw_clear: A = a screen -> blank
vw_clear:
    ld hl,sc_blocks
    add a,a
    ld e,a
    ld d,0
    add hl,de
    ld a,(hl)
    push hl
    ld bc,SPLIT*720
    call .fill
    pop hl
    inc hl
    ld a,(hl)
    ld bc,(32-SPLIT)*720
.fill:
    add a,#80
    out (P_MAP2),a
    ld hl,#8000
    ld (hl),0
    ld de,#8001
    dec bc
    ldir
    ld a,#82
    out (P_MAP2),a
    ret

sc_blocks:  db 1,3,2,4          ; screen 0's two blocks, screen 1's

;; vw_roller: HL = a table -> the roller RAM, all 256 lines
vw_roller:
    ld de,ROLLER
    ld bc,512
    ldir
    ret

;; vw_copy: A = a picture -> into the screen behind (back): its first 22
;; rows to the screen's first block, the rest to its second
vw_copy:
    ld e,a                      ; the source: block 5 + 23 KB * A
    ld d,0
    ld hl,0
    ld b,PIC_KB
.m:
    add hl,de
    djnz .m
    ld a,l
    and 15
    add a,a
    add a,a
    ld d,a
    ld e,0                      ; DE = its place in the block
    add hl,hl
    add hl,hl
    add hl,hl
    add hl,hl
    ld a,h
    add a,BL_STORE
    ld (cp_sb),a
    ld (cp_so),de
    ld a,(back)
    add a,a
    ld e,a
    ld d,0
    ld hl,sc_blocks
    add hl,de
    push hl
    ld a,(hl)
    ld bc,SPLIT*720
    call .part
    pop hl
    inc hl
    ld a,(hl)
    ld bc,(32-SPLIT)*720
.part:
    ld (cp_db),a                ; A = the block, BC = the bytes: to its start
    ld hl,0
    ld (cp_do),hl
    ld (cp_n),bc
.chunk:
    ld a,(cp_sb)                ; the source's block at &4000, the
    add a,#80                   ;   destination's at &8000
    out (P_MAP1),a
    ld a,(cp_db)
    add a,#80
    out (P_MAP2),a
    ld hl,#4000                 ; as much as both blocks and the count allow
    ld de,(cp_so)
    or a
    sbc hl,de
    ld b,h
    ld c,l
    ld hl,#4000
    ld de,(cp_do)
    or a
    sbc hl,de
    call .min
    ld hl,(cp_n)
    call .min
    push bc
    ld hl,(cp_so)
    ld de,#4000
    add hl,de
    push hl
    ld hl,(cp_do)
    ld de,#8000
    add hl,de
    ex de,hl
    pop hl
    ldir
    pop bc
    ld hl,(cp_so)               ; past it: the source,
    add hl,bc
    ld a,h
    cp #40
    jr c,.s
    ld hl,cp_sb
    inc (hl)
    ld hl,0
.s:
    ld (cp_so),hl
    ld hl,(cp_do)               ;   the destination,
    add hl,bc
    ld (cp_do),hl
    ld hl,(cp_n)                ;   the count
    or a
    sbc hl,bc
    ld (cp_n),hl
    ld a,h
    or l
    jr nz,.chunk
    ld a,#81
    out (P_MAP1),a
    ld a,#82
    out (P_MAP2),a
    ret
.min:                           ; BC = the smaller of BC and HL
    or a
    sbc hl,bc
    ret nc
    add hl,bc
    ld b,h
    ld c,l
    ret

;; ---------------------------------------------------------------------------
;; THE TRANSITIONS: the screen behind (back) replaces the one shown, a line
;; at a time

;; vw_trans: A = the transition: 0 cut, 1 scroll, 2 wipe, 3 blinds,
;; 4 dissolve, 5 open
vw_trans:
    push af
    ld a,(back)
    or a
    ld hl,TAB0
    jr z,.t
    ld hl,TAB1
.t:
    ld (tr_tab),hl
    pop af
    or a
    jr z,tr_cut
    dec a
    jr z,tr_scroll
    dec a
    jr z,tr_wipe
    dec a
    jr z,tr_blinds
    dec a
    jr z,tr_dissolve
;; open: from the middle line outwards, a line each side a tick
tr_open:
    ld b,128
.l:
    ld a,b
    dec a                       ; 127 ... 0
    call tr_line
    ld a,b
    neg                         ; 128 ... 255
    call tr_line
    call vw_tick
    djnz .l
    ret
tr_cut:
    ld hl,(tr_tab)
    jp vw_roller
;; wipe: from the top down, a line a tick
tr_wipe:
    ld b,0
.l:
    ld a,b
    call tr_line
    call vw_tick
    inc b
    jr nz,.l
    ret
;; blinds: sixteen bands of sixteen lines filled from their tops at once,
;; a line every fourth tick
tr_blinds:
    ld c,0
.s:
    ld b,16
    ld a,c
.band:
    push af
    call tr_line
    pop af
    add a,16
    djnz .band
    ld b,4
.w:
    call vw_tick
    djnz .w
    inc c
    ld a,c
    cp 16
    jr c,.s
    ret
;; dissolve: the lines in ORDER, a line a tick
tr_dissolve:
    ld hl,ORDER
.l:
    ld a,(hl)
    call tr_line
    call vw_tick
    inc l
    jr nz,.l
    ret
;; scroll: the new picture moves up from below, pushing the old one off:
;; the line leaving the top becomes the new picture's next line at the
;; bottom; a line a tick
tr_scroll:
    ld b,0
.l:
    ld a,b
    inc a
    out (P_ORIGIN),a            ; the screen up a line: line b at the bottom
    ld a,b
    call tr_line                ; now the new one's line b
    call vw_tick
    inc b
    jr nz,.l
    ret                         ; (the origin 0 again: line 0 at the top)

;; tr_line: A = a line -> the roller's word for it from the new screen.
;; Keeps BC, HL.
tr_line:
    push hl
    ld l,a
    ld h,0
    add hl,hl
    push hl
    ld de,(tr_tab)
    add hl,de
    ld e,(hl)
    inc hl
    ld d,(hl)
    pop hl
    push de
    ld de,ROLLER
    add hl,de
    pop de
    ld (hl),e
    inc hl
    ld (hl),d
    pop hl
    ret

;; ---------------------------------------------------------------------------
;; TIME AND KEYS

;; vw_tick: wait for the next 300 Hz tick -> A = how many passed.  The
;; interrupts on.  If none comes in some 1.5 ticks (400 rounds of 50
;; T-states), that counts as one: a PCW whose interrupt never came would
;; show slowly, but not stand still.  Keeps BC, DE, HL.
vw_tick:
    push hl
    ld hl,400
    ei
.w:
    ld a,(ticks)
    or a
    jr nz,.got
    dec hl
    ld a,h
    or l
    jr nz,.w
    inc a                       ; (none came: one)
    pop hl
    ret
.got:
    di
    ld a,(ticks)
    push af
    xor a
    ld (ticks),a
    pop af
    ei
    pop hl
    ret

;; vw_int: the interrupt (IM 1, at &0038): reading &F4 answers it and gives
;; the ticks since it was last read
vw_int:
    push af
    push hl
    in a,(P_TICKS)
    and 15
    ld hl,ticks
    add a,(hl)
    ld (hl),a
    pop hl
    pop af
    ei
    reti

;; vw_wait: DE = seconds -> back after them, or at once when a key goes
;; down (one already down at the start must be let go first)
vw_wait:
    call vw_keys
    ld (kprev),a
.sec:
    ld a,d
    or e
    ret z
    ld hl,300                   ; a second's ticks
.tk:
    call vw_tick
    ld c,a
    ld b,0
    push de
    call vw_keys
    ld d,a
    ld a,(kprev)
    cpl
    and d                       ; down now, up before
    ld a,d
    ld (kprev),a
    pop de
    ret nz
    or a
    sbc hl,bc
    jr z,.next
    jr nc,.tk
.next:
    dec de
    jr .sec

;; vw_keys: -> A non-zero if any key is down (bytes 0-10 of the keyboard)
vw_keys:
    push hl
    push bc
    ld hl,KEYS
    ld b,11
    xor a
.k:
    or (hl)
    inc hl
    djnz .k
    pop bc
    pop hl
    or a
    ret z
    ld a,1
    ret

;; ---------------------------------------------------------------------------

cur:        db 0                ; the picture on show
front:      db 0                ; the screen shown, 0 or 1
back:       db 0                ;   and the one behind
bar:        db 0                ; the loading bar's cells
kprev:      db 0                ; a key was down at the last look
ticks:      db 0                ; 300 Hz ticks not yet taken (vw_int)
ld_pic:     db 0
ld_ext:     db 0
ld_found:   db 0
ld_kb:      dw 0
rn_n:       db 0
rn_cnt:     db 0
rn_cyl:     db 0                ; the boot program left the head on track 0
rn_ls:      dw 0
rn_dst:     dw 0
cp_sb:      db 0                ; vw_copy: the source's block, place,
cp_so:      dw 0
cp_db:      db 0                ;   the destination's,
cp_do:      dw 0
cp_n:       dw 0                ;   the bytes left
tr_tab:     dw 0

;; the playlist (tools/build.py): pl_count, then for each picture its CP/M
;; name (11 bytes), its seconds (a word), its transition (a byte)
    include "playlist.inc"

vw_end:
    print "viewer: ",vw_end-VIEWER," bytes"
    assert vw_end <= VIEWER+#1000
