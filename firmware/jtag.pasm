; JTAG TAP driver. TCK=P0 (side-set), TMS=P1, TDI=P2, TDO=P3.
; Each 16-bit TX word carries 8 TCK cycles as (TMS, TDI) bit pairs, LSB first:
;   bit 2k = TMS_k, bit 2k+1 = TDI_k. Each RX word returns the 8 TDO bits in [15:8].
; CFG: side_en, side_pin=0, width=16, LSB-first in and out
.side_set
        dir  p0 1      side 0
        dir  p1 1      side 0
        dir  p2 1      side 0
top:    pull           side 0
bit:    out  p1        side 0         ; TMS
        out  p2        side 0 [1]     ; TDI
        in   p3        side 1 [1]     ; TCK rises: TAP samples TMS/TDI, we sample TDO
        jmp  !osre bit side 1
        push           side 0
        jmp  top       side 0
