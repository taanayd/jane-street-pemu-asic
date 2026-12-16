; UART autobaud receiver on P1 (8N1, LSB first), 1 tick = 1 clk (CLKDIV = 0).
; The sender first sends 0xFF: its start bit is the only low bit, so the timed WAIT
; measures exactly one bit time B. Every following byte is then received at B.
; CFG: width=8, in LSB-first. RX words: first B (in ticks), then the bytes.
        setx 255
        setxh 255
        mov  y, x              ; Y = 65535: timeout budget for the measurement
        wait 0 p1              ; calibration start bit begins
        wait 1 p1 timeout      ; ... and ends; Y counted down once per tick
        sub                    ; X = 65535 - Y = B
        mov  isr, x
        push                   ; report B
        sety 4
        sub                    ; X = B - 4 (loop overhead per bit)
        mov  osr, x            ; OSR holds the per-bit delay constant
rx:     wait 0 p1              ; start bit
        sety 7
        mov  x, osr
        shr                    ; half a bit
half:   jmp  x-- half
bit:    mov  x, osr
bd:     jmp  x-- bd            ; B-3 ticks
        in   p1                ; sample (bit = 1 + (B-3) + 1 + 1 = B ticks)
        jmp  y-- bit
        wait 1 p1              ; reach the stop bit ...
        push                   ; ... then hand the byte over
        jmp  rx
