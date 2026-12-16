; UART TX on P0, LSB first, 8 ticks per bit  (CLKDIV = f_clk / (8 * baud) - 1)
; CFG.width = number of bits per frame (5..9; for parity, host appends the parity bit)
; First word pushed after reset = stop-bit selector: 0 -> 1 stop bit, 1 -> 2 stop bits.
        set  p0 1             ; idle level first ...
        dir  p0 1             ; ... then drive (no start-bit glitch on power-up)
        pull                  ; configuration word
        mov  isr, osr         ; ISR is unused by TX: keep the config there
top:    pull                  ; next character
        set  p0 0 [7]         ; start bit (8 ticks)
bit:    out  p0 [6]           ; data bit: 7 ticks ...
        jmp  !osre bit        ; ... + 1 = 8
        set  p0 1 [5]         ; stop bit: 6 ...
        mov  y, isr           ; ... + 1
        jmp  !y top           ; ... + 1 = 8
        nop  [7]              ; second stop bit
        jmp  top
