# Flexibility trial: results

Rules: [RULES.md](RULES.md). Draw: [DRAW.md](DRAW.md). Hardware: tag `hw-v0.3-freeze`
(`11ee761`). `git diff hw-v0.3-freeze -- src/` is empty for every commit below.
(Later, after the trial, `src/` gained only non-functional changes: the decorative
"TD 2026" signature instance, a version comment, and placement settings in `config.json`.
All 21 tests were re-run on the new netlists.)

**Outcome: 4 / 4 drawn protocols implemented as firmware on the frozen hardware and pass
on RTL and on the gate-level netlist. 3 of 4 are also confirmed by an independent sigrok
decoder (sigrok 0.7.2 has no decoder for raw biphase-mark).**

| # | Drawn protocol | Firmware | Words /64 | Far-end model (test/test.py) | sigrok | RTL | GL |
|---|---|---|---|---|---|---|---|
| 1 | HD44780 4-bit write | `firmware/trial/hd44780_4bit.pasm` | 30 | `HD44780`: controller that powers up in 8-bit mode; checks E width ≥ 450 ns, E cycle ≥ 1 µs, RS/D stable while E high, and the busy time of *every* instruction (37 µs, 41 µs data, 1.52 ms clear) | `parallel` (clk = E falling, RS + D7..D4): nibble stream matches | PASS | PASS (synth + post-route) |
| 2 | LIN 2.x master frame | `firmware/trial/lin_master.pasm` | 49 | `lin_decode`: break ≥ 13 bits, delimiter ≥ 1 bit, sync, protected ID, data, **enhanced checksum computed on chip** (3 frames, 1/2/8 data bytes) | `uart` + `lin`: break, sync, ID parity ok, data and checksums match | PASS | PASS (synth + post-route) |
| 3 | Biphase-mark encoder | `firmware/trial/biphase_mark.pasm` | 22 | every edge checked **to the exact clock cycle** (cell = 24 ticks, mid-cell edge for a 1) over 128 bits streamed through the 4-deep FIFO | — (no raw BMC decoder; `spdif` needs subframe preambles) | PASS | PASS (synth + post-route) |
| 4 | Quadrature position counter (x4) | `firmware/trial/quadrature.pasm` | 40 | 600-step random walk with reversals, through zero (16-bit wrap), 1 step per 60–140 clk, host reading the count *while* the encoder moves; final count exact | `graycode`: sigrok's count follows the same 600 positions as the test's reference | PASS | PASS (synth + post-route) |

## How the four map onto the ISA

| Protocol | What carries it |
|---|---|
| HD44780 | `out` to individual pins (nibble split across D7..D4), `set` for the E strobe, a host flag bit masked with `and` selects the 1.6 ms clear delay; `jmp y--` loops give the 48 µs gaps. The gap after *each* nibble makes the 8-bit-mode init (`0x33`, `0x32`) meet the busy time without any host-side timing. |
| LIN | 13-bit break from `set [15]` + a counted loop; sync byte generated on chip; checksum with `and`/`add`/`sub` (end-around carry: subtract 255 on overflow) kept in ISR; the "last byte" flag rides in bit 8 of the host word and is read back from OSR after 8 shifts. |
| Biphase-mark | Line level kept in ISR and toggled with `mov x, ~x`; data bit tested with `and`; both paths padded to exactly 24 ticks so every edge lands on a fixed cycle; refilling OSR is folded into the cell timing. |
| Quadrature | State and count in ISR/Y, OSR as scratch; direction = `B_old XOR A_new` with `shr`/`xor`/`and`; `incx`/`sub` for ±1; `pull noblock` polls for a host read request without stalling the decoder. Worst-case loop is 19 ticks, so at CLKDIV 0 the counter follows up to one edge per ~20 clk (about 2.5 M edges/s at 50 MHz); the test runs at 60–140 clk per edge. |

None of the four needed a hardware change, and none needed the 64-word limit relaxed (the
largest, LIN, uses 49).

## What went wrong on the way (complete list)

The first simulation run (RTL) failed 4/4. **All four failures were in the new test
benches, none in the firmware**; no firmware line changed after the first simulation.

1. HD44780: the test stopped waiting too early (it expected `len(words) − 2` instructions;
   the 8-bit-mode init produces `len(words) + 2`).
2. LIN: the independent decoder needed an idle gap between frames; the firmware starts the
   next break right after the checksum stop bit, which LIN allows. The decoder now
   recognises a break that follows a stop bit directly.
3. Biphase-mark: the test waited 20 cells for 128 cells of data, and compared lists of
   different lengths.
4. Quadrature: the test changed A and B with two `set_ext()` calls in the same
   time step; cocotb applies writes later, so the second call overwrote the first and the
   encoder never saw A move. Both bits are now written in one assignment.

One firmware change was made **before** the first simulation, from reading the datasheet:
the HD44780 program gained the 48 µs gap after the high nibble, because the controller
executes each init nibble as a full 8-bit instruction and needs its busy time.

Timeline (commit times, UTC): rules `79a6c57` 05:00:43; randomness `H` 05:36:51; draw
`99c553e` 05:40:45; results commit follows.

## Limits found

* The HD44780 program writes only (R/W tied low). Reading the busy flag would need the
  data pins switched to input mid-transfer, which the ISA supports (`out pindirs`), but
  fixed delays were simpler and are what most host libraries do.
* Biphase-mark is the line code only; a full S/PDIF transmitter needs the B/M/W preambles
  (which break the BMC rule on purpose) and per-subframe parity. That would be a separate,
  larger program.
* The quadrature decoder polls, so its maximum edge rate is set by the 19-tick loop, not
  by an edge-triggered counter.
* The power-on case where an HD44780's internal reset fails (requiring a 4.1 ms wait after
  the first `0x3`) is not modelled. Supporting it would need a "single nibble + long wait"
  word type, about 3 more instructions.
