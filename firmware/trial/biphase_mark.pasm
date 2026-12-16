; [flexibility trial] Biphase-mark encoder (the line code of S/PDIF and AES3), out on P0.
; Every cell starts with a transition; a '1' has a second transition in the middle.
; Cell = 24 ticks (CLKDIV sets the rate), data LSB first, 16 bits per TX word.
; CFG: width=16, out LSB-first. The line level lives in ISR bit 0.
        set  p0 0
        dir  p0 1
        pull
cell:   mov  x, isr            ; t21
        mov  x, ~x             ; t22
        mov  isr, x            ; t23
        mov  pins, x           ; t0   cell-boundary transition
        mov  x, osr            ; t1
        sety 1                 ; t2
        and                    ; t3   X = data bit
        out  null              ; t4   consume it
        jmp  !x zero           ; t5
        mov  x, isr [3]        ; t6-9
        mov  x, ~x             ; t10
        mov  isr, x            ; t11
        mov  pins, x           ; t12  mid-cell transition for a '1'
        jmp  next [3]          ; t13-16
zero:   nop  [10]              ; t6-16
next:   jmp  !osre have        ; t17
        pull                   ; t18  refill (blocks if the host is late)
        jmp  cell [1]          ; t19-20
have:   jmp  cell [2]          ; t18-20
