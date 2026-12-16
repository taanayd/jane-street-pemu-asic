# Tape-out readiness

## Sign-off flow

The sign-off GDS is built by the Tiny Tapeout GitHub Action. `.github/workflows/gds.yaml`
uses `TinyTapeout/tt-gds-action@ttihp27a` (the main-branch template, which now targets
CMOS5L), which runs LibreLane with the
`ihp-sg13cmos5l` PDK. The same workflow then runs the TT precheck and the post-layout
gate-level test (`gl_test`) with the cocotb suite in `test/`. Configuration:
`info.yaml` (**8×4 tiles**, 50 MHz, top `tt_um_taanayd_pemu`) and `src/config.json`
(TT defaults, except 35 % placement density instead of 60 %; 20 ns clock).

`info.yaml` has been validated with Tiny Tapeout's own `ProjectInfo` checker from
`tt-support-tools@main` (the tools ref the `ttihp27a` action uses).

## Independent physical evidence (`phys/`): a full routed, DRC-clean layout

The sign-off flow needs the LibreLane container, which is not reachable from the
development sandbox. So PEMU was also taken through the same open-source steps by hand,
with the same inputs Tiny Tapeout uses:

| Step | Tool | Setting |
|---|---|---|
| Synthesis | Yosys 0.70 + ABC → IHP SG13CMOS5L cells (`phys/synth.ys`) | PDK `synth_exclude.cells` respected |
| Floorplan | OpenROAD `read_def -floorplan_initialize` | **Tiny Tapeout's own 8×4 block template** `tt_block_8x4_pgvdd.def`: die, rows, fixed Metal4 pins on the top edge |
| Power grid | OpenROAD pdngen | Metal1 follow-pin rails + Metal4 straps (2.1 µm, 50 µm pitch, like `src/config.json`) |
| Placement | global + detailed placement, 35 % target density (from `src/config.json`), `repair_design`; signature macro fixed first | |
| CTS | TritonCTS with the PDK clock buffers | |
| Timing repair | `repair_timing` setup and hold (0.1 ns margins) | 0.25 ns clock uncertainty |
| Fill | decap + fill cells | |
| Routing | FastRoute + TritonRoute, Metal1–Metal4 (TT `RT_MAX_LAYER`) | |
| Extraction | OpenRCX with the PDK's `IHP_rcx_patterns.rules` | |
| STA | OpenSTA, 3 corners: typ 1.20 V/25 °C, slow 1.08 V/125 °C, fast 1.32 V/−40 °C | |
| GDS | KLayout stream-out with the PDK layer map and cell GDS | |
| DRC | **IHP's own KLayout deck** `ihp-sg13cmos5l.drc`, `run_mode=deep`, `no_recommended=true` (the LibreLane options) | |

Scripts: `phys/synth.ys`, `phys/pnr.py`, `phys/post_route_sta.py`, `phys/stream_gds.py`.
Logs and reports: `phys/out/`.

### Results (final routed layout, RTL v0.3, spread placement + signature)

| Metric | typ | slow | fast |
|---|---|---|---|
| Setup worst slack @ **50 MHz**, post-route extracted RC | **+9.50 ns** | **+3.29 ns** | +12.53 ns |
| Setup worst slack @ 60 MHz (FAQ max from the RP2350) | met | **−0.04 ns** (TNS −0.10 ns) | met |
| Hold worst slack, post-route | +0.29 ns | +0.61 ns | +0.11 ns |
| TNS @ 50 MHz | 0 | 0 | 0 |
| Estimated fmax (post-route) | 95 MHz | 59.9 MHz | — |

PEMU closes at its 50 MHz design clock in all corners. 60 MHz misses the slow corner by
40 ps, so 50 MHz is the supported clock (`info.yaml`).

| Physical | |
|---|---|
| Placement density | **35 %** target (`PL_TARGET_DENSITY_PCT`, also set in `src/config.json`), so the logic spreads over most of the die instead of packing into the left half at the TT default of 60 % |
| Detailed-routing DRC (TritonRoute) | **0 violations** (8 819 → 0; the 60 % run started at 12 941) |
| **KLayout DRC, IHP SG13CMOS5L deck** | **0 violations**, signature included (1386 s, deep mode) |
| Wire length / vias | 972 mm / 140 602 (spreading costs wire, but routing is less congested and slow-corner slack improved from +2.73 to +3.29 ns) |
| Cell area (excluding fill/decap) | 370 935 µm² = **30.3 %** of the 1 225 257 µm² die (1724.16 × 710.64 µm) |
| Instances | 3171 flip-flops, 585 clock buffers, 3564 hold-delay cells; 97.6 k including fill |
| Clock skew (setup) | 0.34 ns, including 0.25 ns uncertainty |
| Signature | "TD 2026" on TopMetal1, 68.4 × 18 µm at (1630, 12) µm, see below |

### Silicon signature

A small "TD 2026" (Tanay Das) is drawn on **Metal4** in the bottom-right corner, 35.8 × 8.5 µm,
following Tiny Tapeout's [silicon art guide](https://tinytapeout.com/guides/creating-silicon-art/).

* **Why Metal4, not TopMetal1.** The guide's IHP example uses TopMetal1, but on CMOS5L the TT
  precheck forbids TopMetal1 in a project's GDS ("Forbidden layer TopMetal1.drawing",
  layer 126/0): it belongs to the chip-level power grid. The first official run failed on
  exactly that (BUGS.md, finding 010). Metal4 is the top routing layer of the tile.
* **Placement.** Metal4 also carries the tile's vertical power straps (2.1 µm pairs every
  50 µm). The signature is 35.8 µm wide and placed at x = 1671.6 µm, inside the ~44 µm gap
  between two strap pairs; its LEF blocks Metal4 over its footprint so the router keeps clear.
* `tools/make_signature.py` generates `macros/pemu_signature.gds` and `.lef`: 1.3 µm pixels
  joined edge to edge (Metal4 minimum width/space 0.20/0.21 µm), the "D" with 45° corners,
  every vertex on the 5 nm grid.
* `src/project.v` instantiates it as a `(* blackbox *) (* keep *)` module with no pins.
  `src/config.json` places it (`MACROS`) and marks it unconnected on purpose
  (`IGNORE_DISCONNECTED_MODULES`, `ERROR_ON_DISCONNECTED_PINS: false`). Because it has no
  power pins, LibreLane's default macro power grid fails (PDN-0217); `src/pdn_cfg.tcl` is
  LibreLane's own PDN script with that one block skipped when no macro has power pins.
  The formal top proof excludes the instance (`ifndef FORMAL`), and gate-level simulation
  uses an empty stub (`test/pemu_signature_stub.v`).
* It adds no logic.

The images in `phys/out/` come from the local OpenROAD run made with the earlier
TopMetal1 version of the signature; the official layout is the one shown by the GDS viewer
of the GitHub Actions run.

Images: `phys/out/layout_dark.png` (whole die, one colour per metal, made by
`phys/render_nice.py`), `phys/out/signature.png` (close-up), `phys/out/placement.png`
(cells by role), `phys/out/layout.png` (raw KLayout view of the GDS).

GDS: `phys/out/tt_um_taanayd_pemu.gds.gz`; routed DEF and SPEF are next to it (gzipped).

**Caveats, stated plainly:**
* This is evidence, not the tape-out database. The GDS submitted to Tiny Tapeout is the
  one LibreLane builds in `gds.yaml`, and that flow also runs LVS, antenna checks and the
  TT precheck, which were **not** run here.
* KLayout 0.28 was the only version available, and IHP's deck uses one KLayout 0.29
  construct: the `absolute` option on edge-angle checks (accept both +45° and −45°).
  Those calls are rewritten as explicit pairs, e.g. `e.with_angle(45) + e.with_angle(-45)`
  and `.without_angle(45).without_angle(-45)`, which is equivalent. An earlier version of
  this patch simply dropped `absolute`; the signature's 45° corners exposed that (BUGS.md,
  finding 009), and all v0.4 DRC results use the corrected patch.
* The RCX rules file is the shared SG13 pattern file. The CMOS5L PDK itself links to it.
* An earlier run without fill cells gave 1821 `NW.b` (N-well spacing) DRC errors. Adding
  decap/fill cells, as LibreLane does, fixed them all.

### Observations and follow-ups

* **Hold-fix cells**: OpenROAD inserted ~3.5 k delay cells. 2048 of them sit on the IMEM
  bits, and most of the rest on FIFO/trace memory bits. Each of those bits is a
  write-enable flop built as `Q → mux → D`, because the allowed CMOS5L cell set has no
  enable flop. That recirculation path has almost zero delay, and the 0.25 ns clock
  uncertainty also applies to hold, so every bit needs a delay cell. This costs
  ~90 000 µm², which is acceptable at 29 % utilisation. Remedies, in order: hold-only
  uncertainty of ~0.1 ns, if the TT flow allows it; a clock-gated (ICG) write port for
  IMEM; or IMEM as a latch array.
* **Worst setup path** (post-route, v0.3, all corners): from a core PC flop through the
  64:1 IMEM read mux, the instruction decode and the TRACE marker logic, into the trace
  FIFO's data array. If 60 MHz at the slow corner is wanted, the
  cheapest fix is to register the trace marker request (one cycle of marker latency,
  which TIMING.md would have to state).

* **History**: the same design was first routed on the 6×4 template, which was the
  allocation before the November 2026 update. There it used 39.4 % of the die, had
  +6.09 ns (slow) setup slack at 50 MHz and also passed KLayout DRC with 0 violations.
  8×4 gives the placer more room. Logic density drops to 29 %, and wire length falls
  from 835 to 786 mm.

## Gate-level simulation

All 21 cocotb tests pass on the synthesised netlist **and on the post-route netlist**
(`phys/out/pemu_postroute_netlist.v`, written from the routed database with CTS and hold
buffers, fill cells removed). Both use the PDK cell models
(`sg13cmos5l_stdcell.v` + `sg13cmos5l_udp.v`) using Icarus Verilog 13.0, the version
the TT `gl_test` action installs:

```bash
cp phys/pemu_cmos5l_netlist.v test/gate_level_netlist.v
cd test && make GATES=yes PDK_ROOT=/path/to/pdk      # needs iverilog >= 13
```

`test/Makefile` now also loads `sg13cmos5l_udp.v`, which the template omitted and which
Icarus needs for the cell models' `ihp_*` primitives.

## Checklist

| Item | Status |
|---|---|
| RTL lint (Verilator `-Wall`) | clean except the template's file-name warning |
| info.yaml validated (TT ProjectInfo) | ✅ |
| docs/info.md datasheet | ✅ |
| RTL tests / GL tests (synth, post-route) | ✅ 21/21, ✅ 21/21, ✅ 21/21 |
| Formal + random differential | ✅ |
| Fits 8×4 with the TT template pins + PDN, routed with 0 DRC | ✅ |
| Timing met at 50 MHz across 3 corners, post-route extracted RC | ✅ (60 MHz: −0.04 ns at slow) |
| KLayout DRC with the IHP deck | ✅ 0 violations |
| LVS, antenna, TT precheck, post-layout GL | run by LibreLane in GitHub Actions on push |
