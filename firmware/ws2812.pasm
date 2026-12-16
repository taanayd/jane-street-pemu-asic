; WS2812 / NeoPixel driver on P0. 8 ticks per bit; with CLKDIV = 7 at 50 MHz a tick is
; 160 ns: '0' = 320 ns high, '1' = 800 ns high, 1.28 us period.
; CFG: width=12, out MSB-first. Each pixel = two 12-bit words (GRB, MSB first).
        set  p0 0
        dir  p0 1
top:    pull
bit:    set  p0 1 [1]         ; 2 ticks high
        out  p0 [2]           ; 3 ticks: stays high for '1', low for '0'
        set  p0 0 [1]         ; 2 ticks low
        jmp  !osre bit        ; 1 tick
        jmp  top
