# Verification

PEMU is verified at five layers. Each layer catches a different class of bug (see
[BUGS.md](BUGS.md)), and each layer is itself checked by **mutation analysis**: we inject
known bugs and require the method to catch them.

```
          spec (ISA.md + TIMING.md)
                    │
        ┌───────────┼──────────────────────┐
        ▼           ▼                      ▼
  golden model   formal properties    protocol models
  (Python)       (SymbiYosys)         (cocotb: TAP, SW-DP, EEPROM, ...)
        │           │                      │
        ▼           ▼                      ▼
  random diff    PDR / k-induction      directed end-to-end
  vs RTL core    proofs + covers        tests via SPI host port
        │           │                      │      │
        │           │                      │      ▼
        │           │                      │   recorded VCD → sigrok
        │           │                      │   decoders (independent)
        └───────────┴──────────┬───────────┘
                               ▼
                gate-level sim (IHP CMOS5L cells)
```

## 1. Constrained-random differential testing (`verif/diff`)

* `model/pemu_model.py` is a clock-cycle-accurate model of one core, written from
  ISA.md/TIMING.md and not from the RTL.
* `run_diff.py` generates programs: random 64-word IMEM images weighted towards useful
  instructions, random CFG (side-set, open-drain, widths 1–16 plus illegal widths) and
  random CLKDIV. It also generates a random environment: pin activity at 3 rates, host
  FIFO traffic at 3 rates, enable toggling, mid-run CFG/IMEM writes and resets.
* The RTL (`tb_core_diff.v`, Icarus) replays the same per-cycle stimulus and dumps the
  **full architectural state after every clock edge**. That is PC, X, Y, OSR, ISR,
  OSR_CNT, DLY, pins, OE, FLAG, divider, both FIFO occupancies, RX head and the trace
  strobe/data. The first mismatch stops the run and writes a report with a disassembly.

**Result**: 20 000 random programs, 9 360 000 cycles compared, **0 mismatches**
(`verif/diff_regression.log`). Every ISA behaviour class is covered, for example:
all 8 jump conditions both taken and not taken, level and edge WAIT stall/go, PULL
ok/stall/noblock-empty, PUSH ok/stall/drop, side-set on stalled instructions
(835 691 times), every MOV source and destination, TRACE, and delay ticks. The script fails
if any class is uncovered.

ISA v0.3 added the ALU (all 10 functions and the no-op codes), WAIT timeout and the
last-OUT-bit register to the model, the generator and the compared state; the coverage
check requires each of them.

**The harness is checked by mutation** (`run_diff.py --selftest`): 5 plausible bugs are
injected into the model and each must be detected. They are x-- decrementing by 2,
side-set dropped while stalled, edge WAIT acting as level WAIT, IN inserting at the
wrong bit, and the WAIT timeout firing one tick early. **5/5 killed.**

**Real bug found**: Bug 002 (TRACE marker asserted during reset). Directed tests could not
see it.

## 2. Formal verification (`verif/formal`, SymbiYosys)

| Proof | Engine | Result |
|---|---|---|
| `fifo.sby`: occupancy ∈ [0, depth], flags consistent, no write-when-full / read-when-empty, write data lands | k-induction | **unbounded PASS** |
| `core.sby prove` (IMEM 8) and `prove64` (IMEM 64): see the list below | ABC PDR | **unbounded PASS** |
| `core.sby cover`: stalled WAIT with side-set, PUSH on full FIFO, delay = 3, edge WAIT completing | Yices BMC | **all 4 reached** |
| `top.sby`: each pin driven only by its owner, no value on an undriven pin, ownership errors are sticky, MISO only changes on SCK fall / CS / byte end | ABC PDR | **unbounded PASS** |

Core properties proven for all programs and all environments:
* while the divider counts (or the core is disabled), architectural state is frozen;
* during a delay only DLY moves, and it moves by exactly −1 per tick;
* a stalled instruction holds PC, X, Y, OSR, ISR, OSR_CNT, FLAG and DLY;
* **side-set is visible on its pin after every presented instruction, stalled or not**;
* a committed instruction loads its delay field exactly;
* non-jump instructions fall through to PC+1, and `x--`/`y--` always decrement;
* OSR_CNT ≤ 16;
* FIFO strobes happen only on committed, non-stalled instructions, and never overflow or
  underflow.

v0.3 properties: a stalled instruction holds Y unless it is a timed-out WAIT counting
down (then Y−1); a WAIT in timeout mode completes when Y = 0; without timeout mode a WAIT
completes exactly when its condition holds; `buscmp` returns pin XOR last OUT bit; a cover
reaches a timed-out WAIT.

**Mutation analysis of the property set** (`run_mutants.py`): 11 RTL mutants, 9 in the
core and 2 at the top level. **11/11 killed.** Twice a mutant survived and the properties
were strengthened: "delay field ignored" and "tick ignores divider" on v0.2 (finding 005),
and "timeout countdown also runs without timeout mode" on v0.3 (finding 007).

## 3. Directed end-to-end protocol tests (`test/test.py`, cocotb)

21 tests drive the chip only through its pins: SPI host port and protocol pins. The
far-end devices are independent Python models: UART receiver and transmitter with clock
error, a mode-aware SPI slave, a 24C02 EEPROM with clock stretching, an IEEE 1149.1 TAP,
an SW-DP, a PS/2 keyboard, a WS2812 timing checker, a DS18B20-like 1-Wire device, a
wired-AND CAN bus with a competing node and an ACKing receiver, an HD44780 controller, a
LIN receiver, a cycle-exact biphase-mark checker, a quadrature encoder, and the trace
engine for replay. **21/21 pass** (RTL, `verif/rtl.log`). Four of the 21 are the
flexibility-trial protocols drawn after the hardware freeze
([trial/RESULTS.md](../trial/RESULTS.md)).

## 3b. Independent decode with sigrok (`verif/sigrok`)

The tests record the protocol pins to VCD (`test/vcd/`) together with the values they
expect. `run_sigrok.py` decodes each recording with **sigrok-cli 0.7.2 /
libsigrokdecode**, which shares no code with the firmware, the device models or the golden
model, and compares the result: `uart` (8E1, parity checked), `spi` ×4 modes, `i2c`,
`jtag`, `swd`, `ps2`, `onewire_link`+`onewire_network`, `can`, `parallel` (HD44780),
`uart`+`lin`, `graycode` (quadrature). **14/14 recordings agree** (`verif/sigrok.log`).

This layer caught a real test-bench bug that every other layer missed: the SW-DP model
was one cycle late, consistently with the firmware (Bug 006). It also documents three
decoder quirks (PS/2 off-by-one, and `parallel` / `graycode` not emitting their final
item), each handled explicitly in the script.

## 4. Gate-level simulation

The same 21 tests run on two IHP SG13CMOS5L netlists, using the PDK's cell models and
UDPs with Icarus Verilog 13 (the version Tiny Tapeout's GL action uses):

| Netlist | Cells | Result |
|---|---|---|
| Synthesised (`phys/pemu_cmos5l_netlist.v`) | 11 k | **21/21 pass** (`verif/gl_synth.log`) |
| **Post-route** (`phys/out/pemu_postroute_netlist.v`), with CTS buffers and 3.5 k hold-delay cells | 20 k | **21/21 pass** (`verif/gl_postroute.log`) |

GL simulation found a test-bench portability issue: Icarus 13 is stricter about
declaration order. It also confirmed a documented limitation: an enabled core with an
unloaded (X) IMEM makes STATUS X in simulation, so IMEM must be loaded before enable.

## How to run everything

```bash
cd test && make                                    # 21 directed tests (RTL)
python3 verif/sigrok/run_sigrok.py                 # sigrok decode of the recordings
cd test && make GATES=yes PDK_ROOT=...             # gate level (needs the PDK)
python3 verif/diff/run_diff.py --selftest          # harness mutation check
python3 verif/diff/run_diff.py --programs 2000 --batches 10
cd verif/formal && sby -f fifo.sby && sby -f core.sby && sby -f top.sby
cd verif/formal && python3 run_mutants.py
```

The `.github/workflows/verify.yaml` workflow runs the differential, formal and mutation
jobs on every push.

## AI-assisted verification: what it was and was not used for

The RTL, model, properties and test models were written with an AI assistant (Claude).
To keep that honest, nothing the assistant wrote is trusted on its own. Every artefact is
cross-checked by an artefact built a different way:
* The golden model was written from the spec text, not the RTL, and disagreements are
  settled against the spec.
* Formal properties are mutation-tested, so a vacuous or weak property shows up as a
  surviving mutant (finding 005).
* Protocol tests use independent device models, so a wrong firmware and a wrong test
  cannot agree by accident (Bugs 001 and 003 were firmware bugs caught this way).
