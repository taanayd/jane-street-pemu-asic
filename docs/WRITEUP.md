# PEMU: design write-up

A single document that tells the whole story: what was built, why it looks the way it
does, how it was checked, what went wrong, and what is still open. The other documents in
`docs/` are the reference material; this one is meant to be read first.

## 1. The problem

Jane Street's brief: a Tiny Tapeout ASIC that emulates hardware communication protocols
*in firmware*, judged mainly on how flexibly it can be reprogrammed for protocols it was
not built for. Fixed resources: an 8×4-tile area on IHP SG13CMOS5L (130 nm), 8
bidirectional pins, 8 inputs, 8 outputs, roughly 50 MHz.

Two readings of "flexible" pull in different directions:

* **Breadth of built-in support**: a UART block, an SPI block, an I²C block… Each works
  well, but a protocol that is not in the list does not work at all.
* **Programmability**: one general engine that can be taught any pin-level protocol, at
  the cost of having to write firmware for each one.

PEMU takes the second reading completely: **there is no protocol hardware on the chip.**
Every protocol is a program.

## 2. The machine

Two identical cores, each a small pin CPU (details in [ARCHITECTURE.md](ARCHITECTURE.md),
normative definitions in [ISA.md](ISA.md) and [TIMING.md](TIMING.md)):

* 64 × 16-bit instruction memory, loaded by the host over SPI;
* registers X, Y, an output shift register OSR and an input shift register ISR, with
  4-deep FIFOs to and from the host;
* **one instruction per tick**, a 5-bit delay field on every instruction, and a 16-bit
  clock divider, so a program's waveform is a closed-form function of its text;
* level and edge WAITs, a WAIT **with timeout** (Y counts down while it stalls),
  side-set (also open-drain) on a configurable pin, and `out pindirs` for per-bit
  drive/release;
* a 10-function ALU on X and Y (add, sub, xor, and, or, shifts, parity, increment) and
  `buscmp`, which compares the bus with the last bit this core sent.

Around the cores: a host port, **pin ownership** (each of P0..P7 belongs to one core; a
non-owner's drive is blocked and recorded in a sticky error), and a **trace engine** that
timestamps pin changes and firmware markers with a 24-bit counter, so the chip can also
act as a logic-analyser front end and a timed replay engine.

### Why these features and no others

Each ISA feature was added only when a concrete protocol needed it and could not be
written without it:

| Feature | First protocol that needed it | What it replaced |
|---|---|---|
| Delay field + fixed tick | every protocol | cycle counting in loops |
| Side-set | SPI, JTAG, SWD (clock alongside data) | a second instruction per bit |
| Open-drain side-set / `out pN od` | I²C, 1-Wire | external logic |
| Edge WAIT | PS/2, slave-side clocking | two level-WAIT loops |
| `out pN dir` | SWD turnaround | a mode switch in firmware |
| WAIT with timeout | 1-Wire presence, UART autobaud | unbounded stalls or polling loops |
| ALU | UART parity, CAN, and later LIN checksums and quadrature | host-side precomputation |
| `buscmp` / last OUT bit | CAN arbitration | not possible before |

The ALU and the WAIT timeout (ISA v0.3) were the last additions. After them **the hardware
was frozen** and tested against protocols chosen at random (§5).

## 3. Protocols

21 end-to-end tests, all through the chip's real pins and SPI host port, each against an
independent Python model of the device on the other end:

* **Designed for** (the ISA was shaped by them): UART TX/RX in several frame formats with
  ±3 % clock error, SPI in all four modes, I²C with repeated START and clock stretching,
  JTAG (IDCODE, IR scan, BYPASS), SWD (DPIDR read with turnaround), PS/2 on input-only
  pins, WS2812, timed replay and capture, CAN 2.0A transmit **with bitwise arbitration**
  and ACK, 1-Wire READ ROM with CRC-8, UART 8E1 with on-chip parity, UART autobaud.
* **Drawn at random after the freeze**: HD44780 4-bit LCD, LIN 2.x master frames with
  on-chip checksum, biphase-mark (the S/PDIF line code), quadrature position counter.

The full table with program sizes is in [PROTOCOLS.md](PROTOCOLS.md). The largest
program uses 49 of 64 words.

## 4. Verification: every layer is itself tested

The code was written with an AI assistant, so no artefact is trusted on its own: each is
cross-checked by one built a different way, and each checking method is mutation-tested
(details and numbers in [VERIFICATION.md](VERIFICATION.md)).

| Layer | What it checks | How the layer itself is checked |
|---|---|---|
| Golden model + random differential test | full architectural state of RTL vs a model written from the spec, every cycle, 20 000 random programs | 5 bugs injected into the model, all must be caught |
| Formal (SymbiYosys) | unbounded proofs of the timing contract, FIFO safety, pin ownership | 11 RTL mutants, all must fail a proof |
| Directed end-to-end tests | protocols against independent device models | device models are cross-checked by sigrok |
| **sigrok decoders** | the recorded waveforms decoded by libsigrokdecode, which shares no code with this project | — |
| Gate level | the same 21 tests on the synthesised and the post-route IHP netlists | — |

Every real defect is in [BUGS.md](BUGS.md) with the method that found it. Two examples of
why the layers matter:

* the differential test found a trace marker emitted during reset that no directed test
  could see (Bug 002);
* sigrok's SWD decoder disagreed with a test that passed: the *test's* target model was
  one cycle late, and chip and model had agreed with each other (Bug 006).

## 5. The flexibility trial

Claiming flexibility is easy; the trial is a way to measure it under rules that can be
checked:

1. The hardware was frozen at a git tag.
2. A pool of 16 protocols that had played no part in the ISA design was committed, with a
   draw procedure based on a public random value that did not exist yet (the first
   `llvm-project` commit after a fixed time).
3. Four protocols were drawn. Each had to be done as firmware only, pass against an
   independent model and a sigrok decoder where one exists, on RTL and gate level, and be
   reported whatever the outcome.

**Result: 4/4** ([trial/RESULTS.md](../trial/RESULTS.md)), with `src/` untouched. All
first-run failures were in the new test benches, not the firmware, and are listed there.

The honest limit is stated in the rules: until the repository is public, the order "rules,
then randomness" rests on this repository's own history.

## 6. Physical implementation

An independent implementation on the Tiny Tapeout 8×4 template (OpenROAD, IHP
SG13CMOS5L), separate from the official LibreLane flow that will produce the tapeout GDS:

| | |
|---|---|
| Synthesised cell area | 274 748 µm² (the v0.3 ISA additions cost +2.7 %) |
| Placed and routed on TT's `tt_block_8x4_pgvdd.def` | 30.3 % utilisation, spread at 35 % placement density; 3171 flip-flops, 3564 hold-fix cells |
| Router DRC / KLayout DRC with IHP's deck | 0 / 0 |
| Post-route STA, 3 corners, extracted RC | **closes at 50 MHz** (slow-corner setup slack +3.29 ns); 60 MHz misses the slow corner by 40 ps |
| Gate-level simulation, synthesised and post-route netlists | 21/21 and 21/21 |
| Signature | "TD 2026" in Metal4, 35.8 × 8.5 µm, bottom-right corner (TopMetal1 is reserved on CMOS5L, BUGS.md 010) |

The v0.3 ISA made the decode path longer: the slow-corner margin at 50 MHz dropped from
5.5 ns to 2.7 ns. Spreading the placement (35 % instead of TT's default 60 %) gave some
back (+3.3 ns) by easing routing congestion, but 60 MHz still misses the slow corner by
40 ps. That was an accepted
trade for the ALU and the WAIT timeout; the fix (registering the trace marker) is
described in [TAPEOUT.md](TAPEOUT.md).

## 7. What is not done

* **The official Tiny Tapeout GitHub flow** (LibreLane GDS, LVS, antenna, precheck) runs
  when the repository is pushed. It is the sign-off; everything in §6 is a pre-check.
* **No FPGA or silicon demo.** All evidence is simulation and static analysis.
* **Throughput is host-bound.** The 4-word FIFOs and the SPI host port limit streaming;
  high-rate replay must be preloaded.
* **Not demonstrated**: USB, Ethernet, CAN reception with destuffing, full S/PDIF framing.
  The reasons (line rate, program size, missing CRC hardware) are in
  [PROTOCOLS.md](PROTOCOLS.md).
* **64 words per core** is the binding limit for the largest protocols. A bigger IMEM was
  considered and rejected for this tapeout because of its area and hold-fix cost
  ([ARCHITECTURE.md](ARCHITECTURE.md)).
