; SPI master, mode 2 (CPOL=1, CPHA=0), MSB first, 4 ticks per SCK period
; SCK=P2 (side-set), MOSI=P3, MISO=P4, CS_N=P5
; CFG: side_en, side_pin=2, width=8 (any 1..16), out MSB-first, in MSB-first
.side_set
.define I 1
.define A 0
        dir  p2 1  side I
        dir  p3 1  side I
        set  p5 1  side I
        dir  p5 1  side I
top:    pull       side I
        set  p5 0  side I [1]   ; assert CS_N
bit:    out  p3    side I [1]   ; present MOSI before the leading edge
        in   p4    side A       ; leading edge: sample MISO
        jmp  !osre bit side A
        push       side I
        set  p5 1  side I [1]   ; deassert CS_N
        jmp  top   side I
