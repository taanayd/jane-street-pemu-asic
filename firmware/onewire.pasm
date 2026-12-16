; 1-Wire master (Dallas/Maxim), bus on P6 (open drain via direction, external pull-up).
; 1 tick = 1 us at standard speed (CLKDIV = f_clk/1 MHz - 1). CFG: width=8, LSB first.
; Host command words:  bits[1:0] = command, bits[9:2] = data
;   0 = reset + presence   -> RX word bit7 = bus level 70 us after release (0 = device present)
;   1 = write byte (data)  -> no reply
;   2 = read byte          -> RX word bits[7:0] = byte, LSB first on the wire
        set  p6 0              ; output value stays 0; direction does the driving
top:    pull
        mov  x, osr
        sety 3
        and                    ; X = command
        jmp  !x reset
        sety 1
        sub
        jmp  !x wbyte
        setx 7                 ; ---- read byte: 8 read slots
rbit:   dir  p6 1 [5]          ; 6 us low
        dir  p6 0 [7]          ; release
        in   p6 [15]           ; sample at ~14 us
        nop  [15]
        nop  [15]
        jmp  x-- rbit [7]      ; slot ~ 75 us incl. recovery
        push
        jmp  top
wbyte:  out  null              ; drop the two command bits
        out  null
        setx 7
wbit:   dir  p6 1 [5]          ; 6 us low
        out  p6 od [15]        ; '1' releases, '0' keeps the bus low
        nop  [15]
        nop  [15]
        nop  [7]               ; ... until ~62 us
        dir  p6 0 [7]          ; release, recovery
        jmp  x-- wbit
        jmp  top
reset:  dir  p6 1              ; reset pulse: 480 us low
        setx 29
rlow:   jmp  x-- rlow [15]
        dir  p6 0 [15]         ; release
        setx 3
rwait:  jmp  x-- rwait [15]    ; ~70 us after release ...
        in   p6                ; ... sample presence
        setx 25
rrec:   jmp  x-- rrec [15]     ; rest of the 480 us presence window
        push
        jmp  top
