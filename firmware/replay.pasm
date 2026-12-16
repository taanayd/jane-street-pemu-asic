; Timed pin replay: reproduces a list of (pin values, delay) events with exact timing.
; First word: output-enable mask for P0..P7. Then pairs of words:
;   value  -> P0..P7 levels
;   delay  -> next event happens (delay + 6) ticks after this one
        pull
        mov  pindirs, osr
top:    pull
        mov  pins, osr        ; event
        pull
        mov  x, osr
wait:   jmp  x-- wait
        jmp  top
