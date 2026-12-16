; CAN 2.0 transmitter with bitwise arbitration. TXD = P0 (to a transceiver), RXD = P1.
; 10 ticks per bit, sampled at tick 7 (70 %). 1 Mbit/s with CLKDIV = 4 at 50 MHz.
; CFG: width=16, LSB-first, jmp_pin = P1 (RXD, used by buscmp).
; Host: push N-1 (N = bits from SOF to the CRC delimiter, already bit-stuffed),
;       then ceil(N/16) words of those bits, LSB first. Keep the TX FIFO ahead.
; Result: RX word bit15 = ACK slot level (0 = acknowledged) after EOF + intermission.
; Arbitration loss / bit error: TXD goes recessive, FLAG=1, the number of bits that
; were still to send is pushed, and the core halts (host resets it with 0x51).
        set  p0 1              ; recessive first ...
        dir  p0 1              ; ... then drive
top:    pull
        mov  y, osr            ; Y = N-1
        pull                   ; first 16 bits
bit:    out  p0 [4]            ; t0..4  drive the bit
        jmp  !osre have        ; t5
        pull                   ; t6     refill inside the bit (no timing change)
chk:    buscmp                 ; t7     X = RXD xor what we drove
        jmp  !x ok             ; t8
        jmp  lost
ok:     jmp  y-- bit           ; t9 -> next bit at t10
        set  p0 1 [6]          ; ACK slot: recessive, sample at t7
        in   p1                ; ACK (0 = a receiver acknowledged)
        setx 11
eof:    jmp  x-- eof [9]       ; ACK delimiter, 7 EOF bits, 3 intermission bits
        push
        jmp  top
have:   jmp  chk               ; t6 (balances the refill path)
lost:   set  p0 1              ; back off: recessive
        flag 1
        mov  isr, y
        push
halt:   jmp  halt
