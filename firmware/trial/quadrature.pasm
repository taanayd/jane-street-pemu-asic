; [flexibility trial] Quadrature encoder position counter (x4 decoding).
; A = P0, B = P1 (inputs). Count (16-bit, wraps) in Y, previous AB state in ISR.
; direction on a change = A_new XOR B_old (1 = +1, 0 = -1).
; Any word pushed by the host is a read request: the chip answers with the count.
; CFG: default. CLKDIV = 0 (polls every ~15 clk).
        sety 0
        mov  osr, y
        mov  x, pins
        sety 3
        and
        mov  isr, x            ; previous state
        mov  y, osr            ; count = 0
loop:   mov  x, pins
        mov  osr, y            ; save count
        sety 3
        and                    ; X = state now
        mov  y, isr            ; Y = previous state
        jmp  x!=y changed
        mov  y, osr            ; restore count
        setx 0
        pull noblock           ; host request? (OSR = 0 when there is none)
        mov  x, osr
        jmp  !x loop
        mov  x, isr            ; answer: push the count, keep the state
        mov  isr, y
        push
        mov  isr, x
        jmp  loop
changed: mov isr, x            ; new previous state
        mov  x, y
        shr                    ; X = B_old
        mov  y, isr
        xor                    ; bit0 = B_old ^ A_new
        sety 1
        and
        jmp  !x down
        mov  x, osr
        incx
        mov  y, x
        jmp  loop
down:   mov  x, osr
        sety 1
        sub
        mov  y, x
        jmp  loop
