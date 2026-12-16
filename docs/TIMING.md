# PEMU timing contract (v0.3)

Everything below is in units of the chip clock `clk` (50 MHz design target, 20 ns).
"At edge *n*" means at the *n*-th rising edge of `clk`. Registers update at edges;
combinational values are evaluated just before an edge.

## 1. Tick generation

Each core has a 16-bit down-counter `DIVCNT`.

```
TICK(n)    = EN and DIVCNT(n) == 0
DIVCNT(n+1) = 0            if reset or not EN
            = CLKDIV       if DIVCNT(n) == 0
            = DIVCNT(n) - 1 otherwise
```

So the first tick happens at the first edge after EN goes high. After that, one tick
happens every `CLKDIV + 1` edges. A new CLKDIV value is used from the next reload.
Instruction timing below is in **ticks**.

## 2. What happens on a tick

On a tick, with `DLY` the remaining delay:

1. `PREV_IN ← pins` (always on a tick, also during delay and stall ticks).
2. If `DLY ≠ 0`: `DLY ← DLY − 1`, and nothing else changes (pins hold).
3. Otherwise the instruction at `PC` is **presented**:
   - **stall** (level WAIT unsatisfied, edge WAIT without an edge, blocking PULL on empty,
     blocking PUSH on full): only the side-set is applied (and, for a WAIT with timeout, Y−1). PC, other registers, FIFOs and DLY
     are unchanged.
   - **complete**: all effects commit at this edge, `PC ← next`, `DLY ← delay field`.

An instruction with delay *d* occupies exactly **1 + d ticks**, plus any stall ticks.
`jmp x-- L` decrements on every completion, whether or not the jump is taken.

## 3. Pin timing

* **Outputs**: a pin effect (SET/OUT/MOV pins/side-set) is registered at the tick edge, and
  `uio_out`/`uio_oe` change right after that edge. There is no extra output register, so
  the latency is 0 cycles from the tick.
* **Inputs**: `uio_in` and `ui_in` pass through a 2-flop synchroniser. The value an
  instruction sees at edge *n* is the pad value sampled at edge *n−2*, so input latency is
  2 clk cycles plus up to one tick of phase uncertainty.
* **Edge WAIT** compares the current sample with `PREV_IN` (the sample at the previous
  tick). A pulse shorter than one tick can be missed. When CLKDIV = 0 every clock edge is
  a tick, so nothing is missed.

## 4. FIFO timing

* Host writes and reads take effect at the edge where the SPI byte completes
  (see [HOST_PROTOCOL.md](HOST_PROTOCOL.md)).
* A PULL completing at edge *n* sees FIFO contents as they were before edge *n*. A word the
  host pushes at the same edge is visible from edge *n+1*.
* Full and empty decisions always use the occupancy before the edge. A host write to a
  full FIFO is dropped, even if the core pops at the same edge.

## 5. Deterministic protocol timing (worked examples)

| Firmware | Ticks per bit | Derivation |
|---|---|---|
| `uart_tx` | 8 | `out [6]` (7) + `jmp` (1); start `set [7]` (8); stop `set [5]`+`mov`+`jmp` (8) |
| `uart_rx` | 8, first sample 11 ticks after the edge is seen | `mov x,y [9]` then `in [6]`+`jmp` |
| `spi_modeN` | 4 per SCK | `out [1]` (2, SCK idle) + `in` + `jmp` (2, SCK active) |
| `replay` | event k+1 − event k = (delay_k + 6) ticks | `mov pins` + `pull` + `mov x` + (delay+1) × `jmp x--` + `jmp` + `pull` |

The replay formula is checked to the exact clock cycle in
`test_replay_and_capture_exact_timing`: events are captured by the trace engine and the
timestamp differences must equal `(delay + 6) × (CLKDIV + 1)`.

## 6. Timestamp and trace

* `TS` is a 24-bit free-running counter. It is reset to 0 and increments every clk.
* `mov x, time` returns `TS[15:0]` as it was before the edge where the MOV completes.
* A pin-change event records `TS` from the edge where the *synchronised* pin value differs
  from the previous cycle's value, so it is 2 cycles after the pad change.
* A `trace` marker records `TS` from the edge where the TRACE instruction completes.
* One trace entry can be written per clock. If two or more events happen in the same cycle,
  priority is pin change > core 0 marker > core 1 marker, and `TRACE_OVF` is set for the
  ones that are dropped. A write into a full trace FIFO also sets `TRACE_OVF`.
