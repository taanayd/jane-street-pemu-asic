# Bug log

Every real defect found during development, with the method that found it. This log is
part of the verification evidence: it shows *which* technique catches *which* class of
bug.

| # | Found by | Area | Severity |
|---|---|---|---|
| 001 | directed test (cocotb, sender clock error) | firmware `uart_rx` | functional |
| 002 | **constrained-random differential test** vs golden model | RTL `pemu_core` | functional (trace) |
| 003 | directed test (two cores, monitor started before enable) | firmware `uart_tx` | glitch |
| 004 | review of the v0.1 OR-ed pin bank | RTL top | electrical hazard |
| 005 | formal mutation analysis | property set (not RTL) | verification gap |
| 006 | **sigrok cross-check** (independent decoder) | test model (SWD target) | test bench wrong by one cycle |
| 007 | formal mutation analysis (v0.3) | property set (not RTL) | verification gap |
| 008 | first run of the flexibility-trial tests | test helper `set_ext` | test bench wrong |
| 009 | full-chip KLayout DRC of the signature | local patch of the IHP DRC deck | checker wrong (false errors) |
| 010 | official TT precheck (GitHub Actions) | signature on a forbidden layer | layout rule (TT-specific) |

---

### Bug 001: UART RX loses the next frame when the sender is fast

* **Stimulus**: 8N1 frames whose bit period is 1 clk shorter than nominal (31 vs 32 clk,
  −3.1 %), sent back to back.
* **Expected**: every frame received.
* **Observed**: the frame after a byte with MSB = 1 was corrupted (`0x3c` read as `0xfe`).
* **Root cause**: the firmware did `push` and then `wait 1` (stop bit). Sampling drifts
  late through the frame, and the `push` used up the last part of a stop bit that was
  already short. So `wait 1` started after the next start bit's falling edge, and the
  receiver re-synchronised on a data edge.
* **Fix**: `wait 1 p1` (reach the stop bit) *before* `push`, and start sampling one tick
  earlier (`[9]` instead of `[10]`) to make up for the 2-flop synchroniser latency.
* **Regression**: `test_uart_rx` sends random per-frame clock errors of −1/0/+1 clk per bit.

### Bug 002: TRACE marker emitted while the core is held in reset

* **Found by**: `verif/diff/run_diff.py`. Batch seed 100, program 1502, cycle 278. The
  model said `trace_req = 0`, the RTL said `1`, and every architectural register agreed.
* **Root cause**: `commit = tick && dly == 0` did not include reset. During a host reset
  (`0x51`) of an enabled core, a TRACE instruction at PC 0 asserted `trace_req`
  combinationally, so a bogus marker went into the trace FIFO. The FIFO strobes were safe
  because the FIFOs themselves were in reset, which hid the bug from directed tests.
* **Fix**: `commit = tick && dly == 0 && !rst`.
* **Regression**: 20 000 random programs / 9.36 M cycles, 0 mismatches.

### Bug 003: UART TX drives a one-tick low pulse at start-up

* **Found by**: `test_two_cores_concurrently`. The UART monitor was armed before
  `enable` and reported a start-bit glitch.
* **Root cause**: the firmware did `dir p0 1` before `set p0 1`, so the pin was driven at
  its reset value 0 for one tick. A real UART receiver sees that as a start bit.
* **Fix**: set the idle level first, then enable the driver. Every other program was
  audited for the same pattern. SPI CS_N and the SCK side-set were already correct.

### Bug 004: two cores can drive the same pin (v0.1)

* **Root cause**: v0.1 computed `uio_out = (out0 & oe0) | (out1 & oe1)`. Two cores driving
  opposite values were silently resolved as 1.
* **Fix**: host-controlled ownership register plus a sticky `OWN_ERR` (see
  ARCHITECTURE.md).
* **Regression**: formally proven (`verif/formal/top.sby`, unbounded): every pin is driven
  only by its owner, and every attempt by a non-owner is recorded. Directed test
  `test_pin_ownership`.

### Finding 005: first formal property set did not constrain the delay field or the divider

* **Found by**: `verif/formal/run_mutants.py`. Mutants "delay field ignored" and "tick
  ignores divider" **survived** the first proof.
* **Fix**: added properties for "a committed instruction loads its delay exactly",
  "state is frozen while the divider counts", "non-jumps fall through to PC+1" and
  "x--/y-- always decrement". Then 8/8 mutants were killed (11/11 in v0.3).

### Bug 006: SWD target model answered one clock late

* **Found by**: `verif/sigrok/run_sigrok.py`. sigrok's `swd` decoder reported `ERROR`
  for the ACK of the DPIDR read, while our own test passed.
* **Root cause**: the Python SW-DP target model (in the test, not the chip) inserted an
  extra cycle before driving ACK[0]. ADIv5 has a single turnaround cycle after the park
  bit. The chip's firmware and the model were consistent with *each other*, so the
  self-written test could not see the error. Because PEMU's SWD firmware is a generic
  bit engine, the chip itself was not wrong; the host-side bit schedule simply had to
  read one cycle earlier.
* **Fix**: the model now drives ACK from the first rising edge after the turnaround, and
  the test reads ACK, data and parity one sample earlier. sigrok now decodes
  `IDCODE / OK / 0x2ba01477`.
* **Lesson**: this is exactly why a decoder that shares no code with the project is part
  of the flow.

### Finding 007: WAIT-timeout property did not pin the encoding

* **Found by**: `verif/formal/run_mutants.py` on ISA v0.3. The mutant "timeout countdown
  also runs without timeout mode" survived, because the first property was stated in
  terms of the internal `tmo_dec` signal.
* **Fix**: added "without timeout mode a WAIT completes exactly when its condition
  holds", stated on the instruction bits. Now 11/11 mutants are killed.

### Finding 008: `set_ext` loses a write made in the same time step

* **Found by**: the quadrature trial test (A and B changed together never counted).
* **Root cause**: `set_ext()` does read-modify-write of `ext_in`. cocotb applies writes
  at the end of the time step, so a second call in the same step reads the old value and
  undoes the first. Earlier tests only ever changed one bit per step, so they were not
  affected.
* **Fix**: the quadrature test writes both bits in one assignment; the helper's docstring
  now says so. Full list of trial test-bench fixes: [trial/RESULTS.md](../trial/RESULTS.md).

### Finding 009: the local DRC-deck patch rejected −45° edges

* **Found by**: full-chip KLayout DRC after adding the "TD 2026" signature. Two
  `topmetal1_drw_Angle45` errors, both on the −45° corners of the "D".
* **Root cause**: KLayout 0.28 does not know the deck's `absolute` option, and the first
  local patch simply deleted it. `without_angle(45, absolute)` accepts both diagonals;
  `without_angle(45)` accepts only +45°, so every −45° edge became an error (and the
  `with_angle(45)` selections in the Metal1/Metal-n/GatPoly rules saw only one diagonal).
  The routed logic is Manhattan, which is why no earlier run noticed.
* **Fix**: the patch now writes both angles explicitly (`with_angle(45) + with_angle(-45)`,
  `.without_angle(45).without_angle(-45)`), which is what `absolute` means. The full chip,
  signature included, was re-checked with the corrected deck.

### Finding 010: TopMetal1 is forbidden in CMOS5L project GDS

* **Found by**: the official Tiny Tapeout precheck. Everything else passed (KLayout DRC,
  pins, boundary, Verilog), but the layer check reported "Forbidden layer
  TopMetal1.drawing" (126/0) from the signature.
* **Root cause**: the TT art guide's IHP example draws on TopMetal1, which is fine on
  SG13G2 tiles, but on SG13CMOS5L TopMetal1 belongs to the chip-level power grid. The local
  IHP DRC deck has no such rule, so only TT's own precheck could catch it.
* **Fix**: a Metal4 version was prepared, but the signature was finally **removed** from
  the submission, so the sign-off flow runs on the unmodified TT configuration.
* **Also found on the way**: a pin-less macro makes LibreLane's default macro power grid
  fail (PDN-0217); fixed with `src/pdn_cfg.tcl` (TAPEOUT.md).

### Not a bug in PEMU: sigrok 0.7.2's PS/2 decoder misaligns back-to-back frames

The `ps2` decoder in libsigrokdecode 0.5 appends a 12th falling edge before it emits
a frame (`pd.py`, `handle_bits`), so in a burst only the first frame lines up. PEMU's
first frame decodes correctly (`Data: 1c`). The check uses that frame and documents the
rest.

### Not a bug: "side-set is not applied while stalled"

An external review of v0.1 suggested that a stalled `wait … side 1` would not drive the
side-set value. The RTL does apply it, because pins are committed on every presented
tick. This is now a proven property ("side-set visible after every presented instruction"),
and the mutant that drops it is killed.
