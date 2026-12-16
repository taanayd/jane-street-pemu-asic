; UART TX 8E1 on P0 with the parity bit computed on chip (ALU parity).
; 8 ticks per bit. CFG: width=9, out LSB-first. Host pushes plain bytes.
        set  p0 1
        dir  p0 1
top:    pull
        mov  x, osr
        parity                 ; X = even-parity bit of the byte
        shl                    ; move it to bit 8 ...
        shl
        shl
        shl
        shl
        shl
        shl
        shl
        mov  y, osr
        or                     ; X = parity<<8 | byte
        mov  osr, x            ; 9-bit frame payload (OSR_CNT = width = 9)
        set  p0 0 [7]          ; start bit
bit:    out  p0 [6]
        jmp  !osre bit
        set  p0 1 [6]          ; stop bit
        jmp  top
