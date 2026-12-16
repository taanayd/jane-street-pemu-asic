# PEMU instruction set (v0.3)

This document is normative together with [TIMING.md](TIMING.md). The executable form of
both is `model/pemu_model.py`. The RTL is checked against that model cycle by cycle
(see [VERIFICATION.md](VERIFICATION.md)).

## Machine state (per core)

| Resource | Width | Reset | Notes |
|---|---|---|---|
| `IMEM[0..63]` | 16 | **not reset** | written by the host only |
| `PC` | 6 | 0 | wraps 63 → 0 |
| `X`, `Y` | 16 | 0 | counters / scratch |
| `OSR`, `ISR` | 16 | 0 | output / input shift registers |
| `OSR_CNT` | 5 | 0 | bits left in OSR (0..16) |
| `DLY` | 4 | 0 | remaining delay ticks |
| `PINS_OUT`, `PINS_OE` | 8 | 0 | P0..P7 output value / enable |
| `PREV_IN` | 16 | 0 | pin levels sampled at the previous tick (used by edge WAIT) |
| `LOB` | 1 | 0 | last bit shifted out by OUT (used by `buscmp`) |
| `FLAG` | 1 | 0 | visible on `uo[1+core]` |
| TX FIFO, RX FIFO | 4 × 16 | empty | host ↔ core |
| `CLKDIV` | 16 | 0 | tick = clk / (CLKDIV + 1) |
| `CFG` | 16 | `0x0008` | see below |

Pins: **P0–P7** = `uio[7:0]` (bidirectional, drivable). **P8–P12** = `ui[7:3]` (input only).
P13–P15 always read 0. `SET`/`OUT` to a pin above 7 has no effect on any pin (OUT still shifts).

### CFG register

| Bits | Field | Meaning |
|---|---|---|
| 15 | `side_en` | instruction bit 11 is a side-set value; the delay field shrinks to 3 bits |
| 14 | `side_od` | side-set is open-drain: 0 → drive low (OE=1, OUT=0), 1 → release (OE=0) |
| 13:11 | `side_pin` | side-set pin, P0..P7 |
| 10:7 | `jmp_pin` | pin tested by `jmp pin`, P0..P15 |
| 6 | `out_msb` | OUT shifts MSB-first (bit `width-1`) instead of LSB-first (bit 0) |
| 5 | `in_msb` | IN shifts left (new bit → bit 0) instead of right (new bit → bit `width-1`) |
| 4:0 | `width` | shift width 1..16 (0 or >16 means 16); `PULL`/`MOV osr` load `OSR_CNT = width` |

## Instruction word

```
 15    12 11          8 7               0
[  op   ][ delay[3:0]  ][      arg       ]     side_en = 0
[  op   ][s][delay[2:0]][      arg       ]     side_en = 1   (s = side-set value)
```

The delay is the number of extra idle ticks *after* the instruction completes. A stalled
instruction does not start its delay until it completes.

| op | Mnemonic | arg | Semantics |
|---|---|---|---|
| 0 | `jmp [c] a` (c = 0..3) | `[7:6]` c, `[5:0]` a | c: 0 always, 1 `!x` (X==0), 2 `x--` (X≠0, then X−1 always), 3 `!y` |
| C | `jmp [c] a` (c = 4..7) | `[7:6]` c−4, `[5:0]` a | 4 `y--`, 5 `x!=y`, 6 `pin` (CFG.jmp_pin high), 7 `!osre` (OSR_CNT≠0) |
| 1 | `wait 0\|1 pN [timeout]` / `wait rise\|fall pN [timeout]` | `[6]` timeout, `[5]` edge, `[4]` pol, `[3:0]` pin | level: stall while pin≠pol. edge: complete only if pin==pol **and** PREV_IN[pin]≠pol. **timeout**: on every stalled tick Y−1; if Y is 0 the WAIT completes anyway. So after the WAIT, Y==0 means it timed out, and the ticks spent = Y_before − Y_after |
| 2 | `set pN v` / `dir pN v` | `[5]` dir, `[4]` v, `[3:0]` pin | PINS_OUT[pin]=v, or PINS_OE[pin]=v |
| 3 | `out pN [od\|dir]` | `[5]` dir, `[4]` od, `[3:0]` pin | b = next OSR bit. plain: OUT[pin]=b. `od`: OUT[pin]=0, OE[pin]=¬b. `dir`: OE[pin]=b. Then shift OSR, OSR_CNT = max(OSR_CNT−1, 0) |
| 4 | `in pN` | `[3:0]` pin | `in_msb`: ISR=(ISR≪1)\|p. else ISR=(ISR≫1)\|(p≪(width−1)) |
| 5 | `pull [noblock]` | `[0]` block | TX FIFO not empty: OSR=pop, OSR_CNT=width. Empty: block → stall; noblock → OSR=X, OSR_CNT=width |
| 6 | `push [noblock]` | `[0]` block | RX FIFO not full: push ISR, ISR=0. Full: block → stall; noblock → ISR=0 (the data is dropped) |
| 7 | `mov dst, src` | `[7:4]` dst, `[3:0]` src | dst: 0 x, 1 y, 2 osr (OSR_CNT=width), 3 isr, 5 pins (P0..7 values), 6 pindirs. src: 0 x, 1 y, 2 osr, 3 isr, 4 null, 5 pins (P0..15), 6 time (timestamp[15:0]), 7 ~x. Other codes: dst none, src 0 |
| 8 | `setx imm8` | imm8 | X = imm8 (zero-extended) |
| 9 | `sety imm8` | imm8 | Y = imm8 |
| A | `setxh imm8` | imm8 | X[15:8] = imm8 |
| B | `flag v` | `[0]` | FLAG = v |
| D | `trace imm8` | imm8 | timestamped marker into the trace FIFO (if tracing is enabled) |
| E | `add sub xor and or shl shr parity buscmp incx` | `[7:4]` func | **ALU**, X ← f(X, Y): 0 X+Y, 1 X−Y, 2 X^Y, 3 X&Y, 4 X\|Y, 5 X≪1, 6 X≫1, 7 parity(X) (0/1), 8 pin(CFG.jmp_pin) XOR LOB (1 = the bus differs from what this core last drove: CAN/I²C arbitration loss), 9 X+1; 10–15 no-op |
| F | `nop` | — | no operation (the assembler emits `F000`) |

**Side-set** (`side_en=1`): the side value is applied to `side_pin` on every tick in which
the instruction is *presented*, including ticks where it stalls (WAIT/PULL/PUSH). Side-set
is applied after the instruction's own pin effect, so it wins on the same pin. This is
proven formally (`verif/formal`, property "side-set visible after every presented
instruction").

**Stall**: a stalled instruction changes no state except side-set pins, PREV_IN and (WAIT with timeout only) the Y countdown.

## Assembler

`tools/pemu_asm.py` accepts `.side_set`, `.define NAME value`, `label:`, the mnemonics
above, and the suffixes `side 0|1` and `[delay]` (in that order). `cfg_word()` builds CFG,
and `Host` builds every host command.
