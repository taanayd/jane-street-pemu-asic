; UART RX on P1, LSB first, 8 ticks per bit. CFG.width = bits per frame (incl. parity)
; First word pushed after reset = (bits per frame - 1).
        pull
        mov  y, osr
start:  wait 0 p1             ; falling edge of the start bit (line idles high)
        mov  x, y [9]         ; land ~ in the middle of bit 0
bit:    in   p1 [6]
        jmp  x-- bit          ; 8 ticks per bit
        wait 1 p1             ; reach the stop bit (tolerates fast senders) ...
        push                  ; ... then hand the frame to the host
        jmp  start
