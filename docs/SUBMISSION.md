# Submission checklist (Jane Street FAQ, November 2026 update)

This file maps each item the competition FAQ asks for
(https://blog.janestreet.com/protocol-emulator-asic-competition/#faq) to where it lives in
this repository.

| FAQ requirement | Where in this repo | Status |
|---|---|---|
| Public repo with RTL | `src/` | ✅ |
| Tests | `test/` (21 cocotb end-to-end tests), `verif/` (differential, formal, sigrok) | ✅ |
| Passing GDS + precheck from the Tiny Tapeout flow | `.github/workflows/gds.yaml` (`tt-gds-action@ttihp27a`, `ihp-sg13cmos5l`) | ⏳ runs on GitHub after push |
| 8×4 tiles max, `info.yaml` | `info.yaml` → `tiles: "8x4"` | ✅ |
| Template: `ttihp-verilog-template` **main** branch (CMOS5L) | workflows, `test/Makefile`, `.devcontainer` synced to main | ✅ |
| Architecture documentation | `docs/ARCHITECTURE.md` | ✅ |
| Instruction-set documentation | `docs/ISA.md`, `docs/TIMING.md`, `docs/HOST_PROTOCOL.md` | ✅ |
| Assembler / toolchain with example programs | `tools/pemu_asm.py`, `firmware/*.pasm` (17 programs + 4 in `firmware/trial/`) | ✅ |
| Verification write-up | `docs/WRITEUP.md`, `docs/VERIFICATION.md`, `docs/RESULTS.md`, `docs/BUGS.md` | ✅ |
| Evidence of flexibility | `trial/` (protocols drawn at random after the hardware freeze, 4/4) | ✅ |
| Description of AI tool use | `docs/VERIFICATION.md` → "AI-assisted verification" | ✅ |
| Open source | Apache-2.0 `LICENSE` | ✅ |
| Gate-level simulation (strongly recommended) | `verif/gl_synth.log`, `verif/gl_postroute.log`; TT `gl_test` job | ✅ local, ⏳ CI |
| Video / demo (optional) | — | optional |

## Design points the FAQ calls out

* **Reset.** Flops do not power up at 0. Every control and state register is
  synchronously reset by `rst_n`. IMEM, the FIFO data arrays and the input synchronisers
  are not reset; that is intentional and documented in ISA.md. The host loads IMEM after
  every reset, and the FIFO data is only read through the reset occupancy pointers.
* **Power-down when deselected.** The host must reload the programs after the design is
  selected again. This is the same sequence as after reset (HOST_PROTOCOL.md, "bring-up").
* **Clock.** The FAQ allows the RP2350 to supply up to 60 MHz and estimates outputs at
  about 66 MHz. PEMU is constrained and closed at 50 MHz in all corners. 60 MHz closes at the
  typical and fast corners but not the slow one (−0.6 ns, TAPEOUT.md), so 50 MHz is the
  supported clock. All protocol rates scale with CLKDIV.
* **3.3 V I/O, Pmod.** P0–P7 are on `uio`, so they reach the bidirectional Pmod header of
  the demo board. I²C needs external pull-ups on P6/P7.
* **Flexibility, the main judging criterion.** No protocol is in hardware. Every protocol is
  a program of 6–49 instructions, and `docs/PROTOCOLS.md` explains how to add a new one.
  `trial/` shows four protocols written after the hardware was frozen.

## Still to do by the author

1. Fill in the sign-up form (non-binding).
2. Push to a public GitHub repo. Check that `gds`, `test`, `verify`, `docs` and `gl_test`
   are green, and download the GDS artifact.
3. Submit the repo link with the final submission form when Jane Street publishes it
   (before 18 January 2027).
