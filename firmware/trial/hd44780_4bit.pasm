; [flexibility trial] HD44780 character LCD, 4-bit write interface.
; RS = P0, E = P1, D4..D7 = P2..P5 (R/W tied low). 1 tick = 1 us (CLKDIV = f_clk/1 MHz - 1).
; CFG: width=10, out MSB-first. Host word: bit9 = long command (clear/home, 1.6 ms),
; bit8 = RS, bits7..0 = byte. High nibble first, then low nibble, each latched by an E pulse.
; A 48 us gap follows *each* nibble, so the init sequence (0x33, 0x32: single nibbles that
; the controller still in 8-bit mode executes as full instructions) meets the 37 us busy time.
        setx 63
        mov  pindirs, x        ; drive P0..P5 (all low)
top:    pull
        setx 0
        setxh 2
        mov  y, x              ; Y = 0x200: long-command flag
        mov  x, osr
        and                    ; X = long flag (kept until the delay)
        out  null              ; bit 9 consumed
        out  p0                ; RS
        out  p5                ; D7
        out  p4
        out  p3
        out  p2                ; D4
        set  p1 1 [1]          ; E high 2 us, latches the high nibble on the fall
        set  p1 0
        sety 2                 ; 3 x 16 = 48 us between the nibbles
gap:    jmp  y-- gap [15]
        out  p5
        out  p4
        out  p3
        out  p2
        set  p1 1 [1]          ; low nibble
        set  p1 0
        jmp  !x short
        setx 99                ; 100 x 16 = 1600 us for clear / return home
        jmp  wait
short:  setx 2                 ; 3 x 16 = 48 us (> 37 us execution time)
wait:   jmp  x-- wait [15]
        jmp  top
