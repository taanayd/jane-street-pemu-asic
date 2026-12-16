; PS/2 device -> host receiver using the input-only pins: CLK = P8 (ui[3]), DATA = P9 (ui[4]).
; 11-bit frames (start, 8 data LSB first, odd parity, stop) sampled on CLK falling edges.
; CFG: width=11, in LSB-first.  RX word: bit0 = start, bits 8:1 = data, bit 9 = parity, bit 10 = stop
start:  setx 10
bit:    wait fall p8          ; edge wait: one sample per falling clock edge
        in   p9
        jmp  x-- bit
        push
        jmp  start
