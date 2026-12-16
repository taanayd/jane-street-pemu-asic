; Emits timestamped markers into the trace FIFO and samples the timestamp itself.
        trace 0x11
        setx  20
loop:   jmp   x-- loop
        trace 0x22
        mov   isr, time       ; read the 16-bit timestamp
        push
        flag  1
hold:   jmp   hold
