## How it works

PEMU is a programmable protocol emulator. It has two small "pin CPUs" with a 16-bit
instruction set built for reading pins, writing pins, waiting for levels or edges,
counting ticks and shifting bits with exact timing. It contains **no** UART, SPI or I2C
hardware: those protocols, plus JTAG, SWD, PS/2, WS2812, CAN (transmit with arbitration),
1-Wire, LIN, HD44780 LCD, quadrature decoding and timed replay, are firmware of 6 to 49
instructions. A small ALU, WAITs with timeout and a "bus differs from my last bit" test
cover parity, checksums, autobaud and arbitration.

Each core has 64 instructions of program memory, X/Y counters, 16-bit shift registers,
4-deep FIFOs to the host, a clock divider, per-instruction delays and side-set (including
open-drain). The 8 bidirectional pins P0-P7 are assigned to a core by a host-controlled
ownership register; a core that tries to drive a pin it doesn't own is blocked and flagged.
Five more input-only pins (P8-P12 on ui[7:3]) can be read and traced.

A 24-bit timestamp and an 8-entry trace FIFO record pin changes and firmware markers, so
the chip can also capture traffic and replay it with exact timing.

The host (for example the RP2040 on the demo board) loads programs and moves data over an
SPI slave: ui[0] SCK, ui[1] CS_N, ui[2] MOSI, uo[0] MISO; mode 0, SCK at most clk/10, one
command per CS_N-low transaction. The first MISO byte is always STATUS.

Full documentation is in the repository: docs/ISA.md, docs/TIMING.md,
docs/HOST_PROTOCOL.md, docs/PROTOCOLS.md.

## How to test

1. Run the clock at 50 MHz (or lower: all protocol rates scale with the clock).
2. From the RP2040, bit-bang SPI mode 0 on ui[0..2] / uo[0].
3. Assemble `firmware/uart_tx.pasm` with `tools/pemu_asm.py`. Then:
   - send `0x51 0x01` to reset core 0;
   - send `0x10 0x00` followed by the program words to load it;
   - send `0x20 0x00` + CLKDIV, where CLKDIV = 50e6/(8*baud)-1;
   - send `0x20 0x01 0x00 0x08` to set CFG to 8-bit frames;
   - send `0x30 0x00 0x00` (1 stop bit) and then `0x50 0x01` to enable the core.
4. Push characters with `0x30 0x00 <char>`. They come out of P0 (uio[0]) as UART.
5. Read STATUS (any 1-byte transaction): bit 5 = TX FIFO full.

## External hardware

None is needed for loop-back tests. A logic analyser on uio[7:0] helps. I2C needs pull-ups
on P6 (SDA) and P7 (SCL). SPI uses P2 SCK, P3 MOSI, P4 MISO and P5 CS_N; JTAG uses P0-P3;
SWD uses P4/P5; PS/2 uses ui[3]/ui[4].
