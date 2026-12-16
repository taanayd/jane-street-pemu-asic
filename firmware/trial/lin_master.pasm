; [flexibility trial] LIN 2.x master frame header + response, TX = P0.
; 16 ticks per bit (CLKDIV = f_clk / (16 * baud) - 1). CFG: width=8, out LSB-first.
; Host pushes the protected ID (parity bits included) and then the data bytes; bit 8 set
; marks the last data byte. The chip sends break (13 bits), delimiter, sync 0x55, PID,
; data, and the LIN 2.x *enhanced* checksum (inverted 8-bit sum with end-around carry
; over PID + data), which it computes itself with the ALU.
        set  p0 1
        dir  p0 1
top:    pull                   ; PID
        mov  y, osr            ; keep it while the header goes out
        mov  isr, null         ; checksum := 0
        set  p0 0 [15]         ; break: 13 bit times dominant
        setx 11
brk:    jmp  x-- brk [15]
        set  p0 1 [15]         ; break delimiter
        setx 85                ; sync byte 0x55
        mov  osr, x
        set  p0 0 [15]         ; start bit
sb:     out  p0 [14]
        jmp  !osre sb
        set  p0 1 [15]         ; stop bit
        mov  osr, y            ; PID is the first checksummed byte
byte:   mov  x, osr            ; ---- checksum += byte, end-around carry
        sety 255
        and
        mov  y, x
        mov  x, isr
        add
        mov  isr, x
        setx 0
        setxh 1
        mov  y, x              ; Y = 0x100
        mov  x, isr
        and
        jmp  !x nc
        mov  x, isr
        sety 255
        sub                    ; sum - 256 + 1
        mov  isr, x
nc:     set  p0 0 [15]         ; ---- send the byte
db:     out  p0 [14]
        jmp  !osre db
        set  p0 1 [14]         ; stop bit (15) ...
        mov  x, osr            ; ... + 1: X = last-byte flag (bit 8 shifted down)
        jmp  !x next
        mov  x, isr            ; ---- checksum byte = ~sum
        mov  x, ~x
        mov  osr, x
        set  p0 0 [15]
cb:     out  p0 [14]
        jmp  !osre cb
        set  p0 1 [15]
        jmp  top
next:   pull
        jmp  byte
