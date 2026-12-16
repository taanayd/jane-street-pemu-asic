; SWD (Serial Wire Debug) bit engine. SWCLK=P4 (side-set), SWDIO=P5 (bidirectional).
; Each 16-bit TX word carries 8 SWCLK cycles as (drive, value) pairs, LSB first:
;   bit 2k = host drives SWDIO in cycle k, bit 2k+1 = value. Turnaround = drive 0.
; SWDIO is sampled just before every rising edge; RX word returns 8 samples in [15:8].
; CFG: side_en, side_pin=4, width=16, LSB-first in and out
.side_set
        dir  p4 1      side 0
top:    pull           side 0
bit:    out  p5 dir    side 0         ; host drives this cycle?
        out  p5        side 0         ; value
        in   p5        side 0         ; sample (target data is stable since last rising edge)
        nop            side 1 [1]     ; SWCLK high: target samples / updates
        jmp  !osre bit side 1
        push           side 0
        jmp  top       side 0
