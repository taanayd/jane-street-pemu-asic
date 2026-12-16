# Protocol library (firmware/)

Every protocol below runs on the same silicon. The table gives the program size out of
64 words, the CFG used, and the test that checks it against an independent Python model
of the far-end device.

| Firmware | Words | CFG | What it does | Test (test/test.py) |
|---|---|---|---|---|
| `uart_tx.pasm` | 13 | width = frame bits | UART TX, 5–9 bit frames (host appends parity), 1 or 2 stop bits, any baud = clk/(8·(CLKDIV+1)) | `test_uart_tx_formats`: 8N1 at 2 bauds, 7E1, 8N2 |
| `uart_rx.pasm` | 9 | width = frame bits | UART RX, mid-bit sampling, tolerant of fast senders | `test_uart_rx`: 8N1 + 9-bit, sender bit period perturbed by ±1 clk (±3.1 % of a 32-clk bit) |
| `spi_mode0..3.pasm` | 12 each | side-set SCK, MSB-first, width 8 (1–16) | SPI master, all four CPOL/CPHA modes, CS_N | `test_spi_all_modes_core1`: all 4 modes on core 1 vs a mode-aware slave model |
| `i2c_master.pasm` | 25 | open-drain side-set SCL, width 9 | I²C master: START, repeated START, STOP, write, read with master ACK/NACK, **clock stretching** | `test_i2c_eeprom_stretch_rstart`: 24C02-style EEPROM model that stretches SCL after every ACK; random-read with Sr; wrong address NACKed |
| `jtag.pasm` | 10 | side-set TCK, width 16 | Generic JTAG bit engine: 8 TCKs per word, (TMS, TDI) pairs, TDO capture | `test_jtag_idcode_bypass`: full IEEE 1149.1 TAP state-machine model; reads IDCODE; IR scan to BYPASS; checks the 1-bit delay |
| `swd.pasm` | 9 | side-set SWCLK, width 16 | SWD bit engine: per-bit (drive, value) pairs, so turnaround is data | `test_swd_dpidr_read`: SW-DP target model; line reset, DPIDR read request, ACK=OK, 32-bit data + parity |
| `ps2_rx.pasm` | 6 | width 11 | PS/2 device→host on the **input-only** pins P8/P9 using **edge WAIT** | `test_ps2_rx_input_only_pins`: 4 scan codes, framing and odd parity |
| `ws2812.pasm` | 8 | width 12, MSB-first, CLKDIV 7 | NeoPixel driver: 320 ns / 800 ns high times, 1.28 µs bit | `test_ws2812`: measures every high pulse against the WS2812 timing windows; decodes 3 pixels |
| `replay.pasm` | 8 | width 16 | Timed pin replay: (levels, delay) pairs, period = delay + 6 ticks | `test_replay_and_capture_exact_timing` (with the trace engine) |
| `marker.pasm` | 8 | — | Trace markers + timestamp read (`mov isr, time`) | `test_trace_markers_inputs_overflow` |
| `can_tx.pasm` | 24 | width 16, `jmp_pin`=RXD | **CAN 2.0A transmitter with bitwise arbitration**: 10 ticks/bit, 70 % sample point, `buscmp` detects arbitration loss / bit errors and backs off; ACK slot reported | `test_can_tx_ack_and_arbitration`: wins and is ACKed by an independent receiver; loses to ID 0x0F0 without corrupting its frame; **sigrok `can` decodes the frame, CRC and ACK** |
| `onewire.pasm` | 40 | width 8 | **1-Wire master**: reset/presence, write byte, read byte (standard-speed slot timing) | `test_onewire_read_rom`: DS18B20-like model answers READ ROM; CRC-8 checked; **sigrok `onewire_network` decodes presence, 0x33 and the ROM** |
| `uart_tx_parity.pasm` | 21 | width 9 | UART 8E1 with the **parity bit computed on chip** (ALU `parity`) | `test_uart_tx_onchip_parity`; **sigrok `uart` (parity=even) reports no errors** |
| `uart_autobaud.pasm` | 23 | width 8 | UART receiver that **measures the bit time** of an unknown sender with a timed WAIT, then receives at it | `test_uart_autobaud` at 37 and 113 clk/bit |

### Drawn after the hardware freeze (flexibility trial, [trial/RESULTS.md](../trial/RESULTS.md))

| Firmware | Words | CFG | What it does | Test |
|---|---|---|---|---|
| `trial/hd44780_4bit.pasm` | 30 | width 10, MSB-first | HD44780 character LCD, 4-bit write: RS/E/D7..D4, busy-time gaps, 1.6 ms clear | `test_trial_hd44780_4bit`: controller model checks every timing rule and the DDRAM text; **sigrok `parallel`** |
| `trial/lin_master.pasm` | 49 | width 8 | LIN 2.x master: 13-bit break, sync, PID, data, **enhanced checksum on chip** | `test_trial_lin_master`; **sigrok `uart`+`lin`** |
| `trial/biphase_mark.pasm` | 22 | width 16 | Biphase-mark (S/PDIF/AES3 line code), 24 ticks per cell | `test_trial_biphase_mark`: every edge to the exact clock cycle |
| `trial/quadrature.pasm` | 40 | default | x4 quadrature position counter, host reads while moving | `test_trial_quadrature_counter`; **sigrok `graycode`** |

Concurrency: `test_two_cores_concurrently` runs UART TX on core 0 and SPI on core 1 at
the same time, with the pin ownership split between them.

## Writing a new protocol

1. Write `firmware/foo.pasm` (see [ISA.md](ISA.md)). Pick the tick rate with CLKDIV and
   count ticks per bit as in [TIMING.md](TIMING.md) §5.
2. `python3 tools/pemu_asm.py firmware/foo.pasm` checks syntax and size.
3. Add a cocotb test with a model of the other side (copy `SPISlave` or `JTAGTap`).
4. Optional: run the program through `model/pemu_model.py` to see cycle-exact traces
   before you touch RTL simulation.

## Not yet demonstrated (and why)

* **USB low speed / 10BASE-T**: need NRZI/Manchester plus CRC-16/32 and bit stuffing at
  line rate. The ALU makes CRC possible in firmware, but too slowly for 1.5 Mbit/s at a
  50 MHz clock, and 64 instructions are too few for a USB device stack. A hardware CRC and
  line-coding unit would be needed.
* **CAN bit stuffing and CRC on chip**: `can_tx.pasm` sends a frame the host has already
  stuffed and CRC'd. Arbitration, bit timing and ACK are on chip. A CAN *receiver* with
  destuffing fits the ISA, but would need most of the 64 words.
