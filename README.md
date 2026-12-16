![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/verify/badge.svg)

# PEMU: Programmable Protocol Emulator ASIC

Entry for the [Jane Street Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
It targets Tiny Tapeout on IHP SG13CMOS5L 130 nm, **8×4 tiles** (the confirmed competition allocation), 50 MHz.

**PEMU is a small pin CPU for deterministic pin-level communication.** It contains no
UART, SPI or I²C peripherals. Protocols run as programs of 6 to 49 instructions on two
cycle-exact cores. The instruction set has explicit per-instruction timing, level and edge
waits (with timeout), bit shifting, a small ALU, side-set (including open-drain), a
"bus differs from what I sent" test for arbitration, and host FIFOs. The same silicon
also **captures** pin activity with 24-bit timestamps and **replays** timed waveforms.

**Start with [docs/WRITEUP.md](docs/WRITEUP.md)**: the whole story in one document.

| Protocol (all firmware) | Words | Verified against |
|---|---|---|
| UART TX/RX: 8N1, 7E1, 8N2, 9-bit, ±3 % clock error; 8E1 with **on-chip parity**; **autobaud** | 9–23 | UART models, **sigrok `uart`** |
| SPI master, **all four modes** | 12 | mode-aware slave model, **sigrok `spi`** |
| I²C master: repeated START, read/ACK/NACK, **clock stretching** | 25 | 24C02 EEPROM model, **sigrok `i2c`** |
| **JTAG**: IDCODE read, IR scan, BYPASS | 10 | IEEE 1149.1 TAP model, **sigrok `jtag`** |
| **SWD**: line reset, DPIDR read, turnaround | 9 | SW-DP target model, **sigrok `swd`** |
| **CAN 2.0A TX with bitwise arbitration** and ACK | 24 | wired-AND bus with a competing node, **sigrok `can`** |
| **1-Wire** reset/presence, READ ROM, CRC-8 | 40 | DS18B20-like device, **sigrok `onewire`** |
| PS/2 receive (edge WAIT, input-only pins) | 6 | keyboard model, sigrok `ps2` |
| WS2812 / NeoPixel | 8 | pulse-width checker |
| Timed replay + timestamped capture | 8 | exact to the clock cycle |
| *Drawn at random after the hardware freeze:* | | |
| HD44780 LCD, 4-bit | 30 | controller model with busy times, **sigrok `parallel`** |
| LIN 2.x master, **enhanced checksum on chip** | 49 | LIN receiver, **sigrok `lin`** |
| Biphase-mark (S/PDIF line code) | 22 | every edge to the exact clock cycle |
| Quadrature position counter | 40 | random walk, **sigrok `graycode`** |

## Flexibility trial: 4/4 protocols drawn after the hardware freeze

The hardware was frozen at tag `hw-v0.3-freeze`. A pool of 16 protocols and a draw rule
were committed *before* the public random value (an `llvm-project` commit hash after a
fixed time) existed. All four drawn protocols were then implemented as firmware only and
pass on RTL and gate level, with `src/` untouched. Rules, draw and results, including
every first-run failure: [trial/](trial/RESULTS.md).

## Evidence

| Check | Result |
|---|---|
| Directed end-to-end tests (RTL) | **21/21 pass** |
| Same tests on IHP CMOS5L gate-level netlists, synthesised **and post-route** | **21/21 + 21/21 pass** |
| Waveforms decoded by **sigrok** (independent decoders) | **14/14 recordings agree** |
| Random differential test, RTL vs golden model | **20 000 programs, 9.36 M cycles, 0 mismatches** |
| Differential harness mutation check | 5/5 injected bugs detected |
| Formal (SymbiYosys): FIFO, core (IMEM 8 and 64), top-level pin ownership | **unbounded proofs pass**; 5/5 covers reached |
| Formal property mutation analysis | **11/11 mutants killed** |
| Independent routed layout on the **TT 8×4 template** (pins + PDN), IHP SG13CMOS5L | 0 router DRC; **0 KLayout DRC with IHP's deck**\*; 30.3 % utilisation, spread at 35 % density |
| Post-route STA (extracted RC), 3 corners | **closed at 50 MHz**: worst setup +3.29 ns (slow), hold +0.11 ns (fast); est. fmax 95 MHz typ / 59.9 MHz slow |
| Bugs found and fixed | 4 real + 1 hazard + 3 verification gaps: see [docs/BUGS.md](docs/BUGS.md) |

The independent CMOS5L implementation closes timing and routing checks. The official
Tiny Tapeout LibreLane flow (`gds.yaml`) still has to produce the final GDS and run LVS,
antenna checks and precheck; that flow is the sign-off. Every number above links to the
artifact it came from in [docs/RESULTS.md](docs/RESULTS.md); details are in
[docs/TAPEOUT.md](docs/TAPEOUT.md).

\* Only KLayout 0.28 was available locally, and the IHP deck uses one 0.29-only argument
(`absolute` in edge-angle selections, which accepts both diagonals). Those calls were
rewritten to test +45° and −45° explicitly, which is what `absolute` means. No rule value
was changed and no layout geometry was touched.

![layout](phys/out/layout_dark.png)

The signature in the bottom-right corner is "TD 2026" in TopMetal1 (Tanay Das), added as
Tiny Tapeout silicon art ([close-up](phys/out/signature.png), details in
[docs/TAPEOUT.md](docs/TAPEOUT.md#silicon-signature)).

## Documentation

* [docs/WRITEUP.md](docs/WRITEUP.md): **the design write-up (read first)**
* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): block diagram, design choices, area
* [docs/ISA.md](docs/ISA.md): instruction set and CFG (normative)
* [docs/TIMING.md](docs/TIMING.md): cycle-level timing contract (normative)
* [docs/HOST_PROTOCOL.md](docs/HOST_PROTOCOL.md): SPI host commands, STATUS, trace format
* [docs/PROTOCOLS.md](docs/PROTOCOLS.md): firmware library and how to add a protocol
* [docs/VERIFICATION.md](docs/VERIFICATION.md): methodology and results
* [docs/TAPEOUT.md](docs/TAPEOUT.md): synthesis, P&R, timing, GL simulation
* [docs/BUGS.md](docs/BUGS.md): every bug found and which method found it
* [docs/RESULTS.md](docs/RESULTS.md): every reported result, with the command and artifact behind it
* [docs/SUBMISSION.md](docs/SUBMISSION.md): the competition FAQ's requirements mapped to this repo
* [trial/](trial/RESULTS.md): the post-freeze flexibility trial (rules, draw, results)

## Repository

```
src/          RTL: project.v (top, host port, ownership, trace), pemu_core.v, pemu_fifo.v
firmware/     protocol programs (.pasm); firmware/trial/ = the drawn protocols
tools/        pemu_asm.py: assembler + host command builder
model/        pemu_model.py: cycle-accurate golden model
verif/diff/   constrained-random differential test vs the model
verif/formal/ SymbiYosys proofs, covers, mutation analysis
verif/sigrok/ independent decode of recorded waveforms with sigrok
trial/        flexibility trial: rules, pool, draw script, results
test/         cocotb end-to-end tests (RTL and gate level)
phys/         CMOS5L synthesis + OpenROAD P&R / STA scripts and reports
macros/       silicon signature (TopMetal1 art), made by tools/make_signature.py
```

## Quick start

```bash
pip install -r test/requirements.txt                 # cocotb; needs iverilog
cd test && make                                      # 21 end-to-end tests
python3 verif/sigrok/run_sigrok.py                   # decode the recordings with sigrok
python3 verif/diff/run_diff.py --programs 2000       # random differential test
cd verif/formal && sby -f core.sby                   # proofs (oss-cad-suite)
python3 tools/pemu_asm.py firmware/i2c_master.pasm   # assemble
```

## Roadmap

1. Optional CRC16/CRC32 unit per core plus NRZI/bit-stuffing helpers, for USB-LS and
   10BASE-T.
2. Register the TRACE marker request to win back 60 MHz at the slow corner (the v0.3
   critical path runs from the PC through IMEM and decode into the trace FIFO).
3. Reduce hold-fix cells (3.5 k delay cells today, from the Q→mux→D enable loops of memory bits), e.g. with a clock-gated IMEM write port, which would also make a larger IMEM affordable.
4. FPGA board demo with real UART/SPI flash/I²C EEPROM parts. The `fpga.yaml` flow is
   prepared but no hardware demonstration has been done yet.
