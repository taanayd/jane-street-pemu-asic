# PEMU architecture (v0.3)

PEMU is a **programmable protocol machine**. It contains **no UART, SPI or I²C peripheral
blocks**. Every protocol is a short program (6 to 49 instructions) for a tiny,
cycle-exact pin CPU. A host loads the programs over SPI. After that, the same silicon can
also act as a **logic-analyser front end** (timestamped trace capture) and as a **timed
replay engine**.

```
                 HOST (RP2040 / MCU / FTDI)  — SPI mode 0, SCK <= clk/10
                              │ ui[2:0], uo[0]
                  ┌───────────▼────────────┐
                  │  host port + registers │  cmd decoder, STATUS/XSTATUS,
                  │  (project.v)           │  enable / reset / ownership / trace ctl
                  └──┬──────────────┬──────┘
          IMEM/CFG/  │              │  IMEM/CFG/FIFO
          FIFO       ▼              ▼
             ┌──────────────┐ ┌──────────────┐       ┌──────────────────────┐
             │ pemu_core 0  │ │ pemu_core 1  │──trace►  trace engine        │
             │ 64×16 IMEM   │ │ 64×16 IMEM   │ marker│  24-bit timestamp     │
             │ X Y OSR ISR  │ │ X Y OSR ISR  │       │  pin-change detector  │
             │ TX/RX FIFO×4 │ │ TX/RX FIFO×4 │       │  8×40-bit FIFO, OVF   │
             │ div, delay,  │ │ div, delay,  │       └──────────▲───────────┘
             │ side-set     │ │ side-set     │                  │
             └──────┬───────┘ └──────┬───────┘                  │
            out/oe  │ ┌──────────────┘ out/oe                   │
                    ▼ ▼                                         │
             ┌─────────────────┐  sticky OWN_ERR                │
             │ pin ownership   │──────────────────► XSTATUS     │
             │ (OWN[7:0] mask) │                                │
             └───────┬─────────┘                                │
                     ▼                    2-flop sync ──────────┤
              uio[7:0] = P0..P7  ◄──────────────────────────────┘
              ui[7:3]  = P8..P12 (input only)
```

## Design choices

**Why a pin CPU and not peripherals?** Jane Street's brief asks for protocols "in firmware".
A small fixed-timing ISA (one instruction per tick, explicit delays, stall-on-WAIT/PULL/PUSH)
makes every protocol's waveform a closed-form function of the program. This is what lets
the replay test check timestamps to the exact clock cycle, and what makes formal proofs
of the timing contract possible.

**Why two cores?** Two cores are enough to show real concurrency (UART + SPI at the same
time are tested) and the *emulate + observe* pattern. One core drives a protocol while the
other decodes, monitors, or answers on other pins, and the trace engine timestamps both.
Two cores with 64 instructions each beat four cores with 32: the I²C master with repeated
START and clock stretching alone is 25 instructions.

**Why pin ownership?** In v0.1 the two cores' outputs were ORed, so a programming error
could make both cores drive one pin. Now each P0..P7 has exactly one owner, chosen by the
host (`0x52`). A non-owner can never drive the pin (formally proven), and every attempt is
recorded in a sticky error flag (`XSTATUS`, `uo[6]`). That turns a silent electrical
conflict into a visible software bug.

**Why a trace engine?** Debugging and reverse engineering hardware protocols needs *when*,
not just *what*. The engine timestamps (a) changes on any masked pin, including the 5
input-only pins, and (b) `trace` markers that firmware emits at points of interest. Together
with the `replay` firmware, this gives capture → host → replay with exact timing (see
`test_replay_and_capture_exact_timing`).

**Why edge WAIT?** Clocked protocols driven by the other side (PS/2, being an SPI or I²C
slave, JTAG target sniffing) need "one action per external clock edge". `wait fall p8` does
this in one instruction, without the level-wait pair of loops a level-only ISA needs.

**Why `out pN dir`?** Bidirectional single-wire protocols (SWD, 1-Wire-like buses) need
to switch drive per bit. Putting (drive, value) pairs in OSR makes SWD turnaround a pure
data problem for the host.

**Why an ALU, a WAIT timeout and `buscmp` (v0.3)?** Three protocols could not be written
well on v0.2: UART parity had to be precomputed by the host, a 1-Wire presence check or an
autobaud measurement needed a WAIT that gives up after a known time, and CAN arbitration
needs "is the bus different from the bit I just sent?". The v0.3 additions are the
smallest set that covers these: X←f(X,Y) with 10 functions (opcode E), a timeout mode on
WAIT that uses Y as the counter, and a 1-bit "last OUT bit" register for `buscmp`. They
cost about 7 400 µm² of synthesised cell area (+2.8 %). Everything after them was tested on frozen hardware
([trial/RESULTS.md](../trial/RESULTS.md)), and the trial programs used the ALU in ways it
was not designed for (LIN checksum, quadrature direction).

## Area (IHP SG13CMOS5L, Yosys 0.70 + ABC, typical library)

| Item | Value |
|---|---|
| Standard-cell area (synthesis) | 274 748 µm² (v0.2: 267 403) |
| After CTS + hold fixing, routed (OpenROAD) | 370 935 µm² |
| Die (8×4 tiles) | 1724.16 × 710.64 µm = 1 225 000 µm² |
| Utilisation | 22 % synthesised, 30 % placed (target density 35 %, so the cells spread over the die) |
| Flip-flops | 3171 (IMEM 2 × 1024 bits = 65 %) |

There is headroom, but it is not free. Each extra 1024 bits of IMEM costs roughly
90 000 µm² (flop + write mux + hold-delay cell per bit). On the 8×4 die, 2 × 128-word IMEM
would land near 44 % placed utilisation, which is still below the TT density target of
60 %. It would be best done together with the clock-gated write port from the roadmap.
See
[TAPEOUT.md](TAPEOUT.md) for the P&R and timing results.

## Known limitations (deliberate, documented)

* IMEM is not cleared at reset. Load a program before enabling a core.
* Replay and streaming rates are limited by the host SPI bandwidth. The TX FIFO is only
  4 words deep, so preload it before enabling a core.
* CAN: transmit with arbitration and ACK is demonstrated; the host does bit stuffing and
  CRC-15. A receiver with destuffing would need most of the 64 words.
* USB-LS / 10BASE-T: no CRC or bit-stuffing hardware; too fast for firmware CRC at 50 MHz.
