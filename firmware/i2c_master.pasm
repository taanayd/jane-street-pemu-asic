; I2C master with repeated START, reads, ACK/NACK and clock stretching.
; SDA = P6 (open-drain via direction), SCL = P7 (open-drain side-set). Pull-ups required.
; CFG: side_en, side_od, side_pin=7, width=9, out MSB-first, in MSB-first
; Host commands (TX FIFO words):
;   0x0000           START (or repeated START)
;   0x0001           STOP
;   0x200 | b<<1 | a 9-bit slot: send byte b (0xFF to read), then a = ACK bit to send
;                    (1 = release for slave ACK / master NACK, 0 = master ACK)
;                    -> RX FIFO gets the 9 bits seen on SDA: (byte << 1) | ack
.side_set
        set  p6 0       side 1        ; SDA output value is 0 forever; dir does the work
idle:   pull            side 1        ; bus idle: SCL high, SDA released
        mov  x, osr     side 1
        jmp  !x start   side 1
        jmp  idle       side 1        ; only START is meaningful on an idle bus
start:  dir  p6 1       side 1 [3]    ; SDA falls while SCL high: START
busy:   pull            side 0        ; bus owned: SCL held low between commands
        mov  x, osr     side 0
        jmp  !x rstart  side 0
        jmp  x-- chk    side 0        ; always taken, X = cmd - 1
chk:    jmp  !x stop    side 0
bit:    nop             side 0 [1]    ; SCL low, hold time
        out  p6 od      side 0 [1]    ; present bit
        wait 1 p7       side 1        ; release SCL; stalls while a slave stretches the clock
        in   p6         side 1 [2]    ; sample SDA in the high phase
        jmp  !osre bit  side 1
        push            side 0
        jmp  busy       side 0
rstart: dir  p6 0       side 0 [1]    ; release SDA while SCL low
        wait 1 p7       side 1 [3]    ; SCL high (stretch-aware)
        jmp  start      side 1
stop:   dir  p6 1       side 0 [1]    ; SDA low while SCL low
        wait 1 p7       side 1 [3]    ; SCL high
        dir  p6 0       side 1 [3]    ; SDA rises while SCL high: STOP
        jmp  idle       side 1
