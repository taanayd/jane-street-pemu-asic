# PEMU host protocol (v0.2)

The host (for example the RP2040 on the Tiny Tapeout demo board, any MCU, or an FTDI
cable) talks to PEMU over an SPI-slave port:

| Signal | Pin | Direction |
|---|---|---|
| `HOST_SCK` | `ui[0]` | in |
| `HOST_CS_N` | `ui[1]` | in |
| `HOST_MOSI` | `ui[2]` | in |
| `HOST_MISO` | `uo[0]` | out |

## Electrical and timing rules

* **SPI mode 0** (CPOL=0, CPHA=0), MSB first, 8-bit bytes.
* All three inputs go through a 2-flop synchroniser in the `clk` domain. MISO changes
  about 3 clk cycles after the host's SCK falling edge. Requirement:
  **SCK high and low times ≥ 5 clk cycles** (SCK ≤ clk/10, so 5 MHz at a 50 MHz clk).
  The test bench uses exactly clk/10.
* **One command per transaction.** CS_N low starts a command and CS_N high ends it. Byte 0
  is always the command. Raising CS_N in the middle of a byte drops that byte. Bytes that
  were already completed have already taken effect.
* Unknown commands are ignored, and their MISO bytes read as 0.
* Allow at least 2 clk cycles with CS_N high between transactions. The test bench uses 10.

## MISO

The **first MISO byte of every transaction is STATUS**, latched while CS_N is high:

| Bit | 7 | 6 | 5 | 4 | 3 | 2 | 1 | 0 |
|---|---|---|---|---|---|---|---|---|
| | TX1 full | RX1 not empty | TX0 full | RX0 not empty | core1 enabled | core0 enabled | FLAG1 | FLAG0 |

After byte 0, MISO bytes are command-specific (0 if not listed below).

## Commands

`n` = core index (0/1). "(hi, lo)" = one 16-bit word, big-endian.

| Cmd | MOSI after cmd | MISO after STATUS | Effect (at the end of the listed byte) |
|---|---|---|---|
| `0x1n` | addr, (hi, lo)… | — | IMEM[n][addr++] = word. addr is 6 bits and wraps |
| `0x2n` | idx, hi, lo | — | idx 0 → CLKDIV, idx 1 → CFG (bit 0 of idx) |
| `0x3n` | (hi, lo)… | — | push words into TX FIFO n. A word sent while the FIFO is full is **dropped**: check STATUS first |
| `0x4n` | 3 dummy | valid, hi, lo | pop RX FIFO n (popped when byte 0 completes). Empty → valid=0, data=0 |
| `0x50` | mask | — | core enable mask (bit n = core n runs) |
| `0x51` | mask | — | one-cycle reset of the cores in mask (PC, registers, pins, FIFOs, CFG, CLKDIV; **not IMEM**) |
| `0x52` | mask | — | pin ownership: bit i = 1 → core 1 owns Pi, 0 → core 0 owns Pi (reset 0x00) |
| `0x53` | hi, lo | — | trace pin mask (P15..P0) |
| `0x54` | ctl | — | bit 0: trace enable. bit 1: clear the trace FIFO and TRACE_OVF |
| `0x60` | 1 dummy | XSTATUS | read extended status, then clear the sticky ownership errors |
| `0x61` | 6 dummy | valid, e[39:32], e[31:24], e[23:16], e[15:8], e[7:0] | pop one trace entry |

**XSTATUS** = `{trace_not_empty, trace_ovf, trace_en, 0, 0, 0, own_err1, own_err0}`.
`own_errN` is sticky. It is set whenever core N enables the output of a pin it does not own.
Such a pin is never driven by the non-owner: this is formally proven. Reading XSTATUS
clears the error bits. A violation still happening at that moment stays set.

**Trace entry** (40 bits) = `{type[1:0], payload[13:0], ts[23:0]}`:
- type 0, pin change: payload = P13..P0 *after* the change. Only pins in the trace mask
  cause events.
- type 1 / 2, `trace imm8` marker from core 0 / 1: payload = imm8.

## Status pins (`uo`)

`uo[1]` FLAG0, `uo[2]` FLAG1, `uo[3]` RX0 not empty, `uo[4]` RX1 not empty,
`uo[5]` trace not empty, `uo[6]` any ownership error, `uo[7]` trace overflow.
A host can use these as interrupt lines instead of polling.

## Typical bring-up sequence

```python
from pemu_asm import Host, assemble, cfg_word
spi(Host.reset(0b01))
spi(Host.write_imem(0, assemble(open("firmware/uart_tx.pasm").read())))
spi(Host.write_cfg(0, 0, 50_000_000 // (8 * 115200) - 1))   # CLKDIV
spi(Host.write_cfg(0, 1, cfg_word(width=8)))                 # CFG
spi(Host.own(0x00))                                          # core 0 owns P0..P7
spi(Host.push(0, [0]))                                       # firmware config word: 1 stop bit
spi(Host.enable(0b01))
spi(Host.push(0, list(b"hello")))                            # check STATUS.TX0_full between words
```
