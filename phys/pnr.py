#!/usr/bin/env python3
"""
Place-and-route of PEMU on the Tiny Tapeout 8x4 IHP SG13CMOS5L tile using the
OpenROAD Python API (pip wheel 'openroad'). It mirrors the LibreLane steps that
matter for area/timing/congestion: floorplan at the TT 8x4 die size, IO pins,
PDN-free placement at 60% target density, repair_design, CTS, repair_timing,
global route, (optional) detailed route, and multi-corner STA.

    python3 pnr.py [--droute]
Outputs go to phys/out/: reports, final DEF/ODB, metrics.json.
This is *evidence*, not the sign-off flow: the sign-off GDS is produced by the
Tiny Tapeout GitHub Action (LibreLane) - see docs/TAPEOUT.md.
"""
import json
import os
import sys
import time

from openroad import Design, Tech, odb

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
PDK = os.environ.get("PDK_CELLS", "/opt/ihp/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell")
LIB = {c: f"{PDK}/lib/sg13cmos5l_stdcell_{c}.lib"
       for c in ("typ_1p20V_25C", "slow_1p08V_125C", "fast_1p32V_m40C")}
DIE = (1724.16, 710.64)                 # tile_sizes.yaml, 8x4
CLK_NS = 20.0                           # 50 MHz (src/config.json CLOCK_PERIOD)
os.makedirs(OUT, exist_ok=True)

tech = Tech()

tech.readLef(f"{PDK}/lef/sg13cmos5l_tech.lef")
tech.readLef(f"{PDK}/lef/sg13cmos5l_stdcell.lef")
SIG_LEF = os.path.join(HERE, "..", "macros", "pemu_signature.lef")
tech.readLef(SIG_LEF)                   # decorative "TD 2026" TopMetal1 macro (macros/)
CFG = json.load(open(os.path.join(HERE, "..", "src", "config.json")))
DENSITY = CFG["PL_TARGET_DENSITY_PCT"] / 100   # same value the official flow uses
d = Design(tech)
d.evalTclString("define_corners typ slow fast\n" + "\n".join(
    f"read_liberty -corner {c.split('_')[0]} {l}" for c, l in LIB.items()))
d.readVerilog(os.path.join(HERE, "pemu_cmos5l_netlist.v"))
d.link("tt_um_taanayd_pemu")
d.evalTclString("set_thread_count [expr {[exec nproc]}]")
log = open(os.path.join(OUT, "pnr.log"), "w")
metrics = {}


def tcl(cmd, quiet=False):
    t = time.time()
    r = d.evalTclString(cmd)
    if not quiet:
        log.write(f"### {cmd}  ({time.time() - t:.1f}s)\n{r}\n")
        log.flush()
        print(f"[{time.strftime('%H:%M:%S')}] {cmd.splitlines()[0][:90]}  ({time.time() - t:.1f}s)",
              flush=True)
    return r


# ------------------------------------------------------------------ constraints
tcl(f"""
create_clock -name clk -period {CLK_NS} [get_ports clk]
set_clock_uncertainty 0.25 [all_clocks]
set_input_delay  {CLK_NS * 0.2} -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_output_delay {CLK_NS * 0.2} -clock clk [all_outputs]
set_driving_cell -lib_cell sg13cmos5l_buf_4 -pin X [delete_from_list [all_inputs] [get_ports clk]]
set_load 0.006 [all_outputs]
""")

# ------------------------------------------------------------------ floorplan
TT_TEMPLATE = os.environ.get("TT_DEF_TEMPLATE",
                             "/opt/tt/tech/ihp-sg13cmos5l/def/tt_block_8x4_pgvdd.def")
blk = d.getBlock()
for n, t in (("VPWR", "POWER"), ("VGND", "GROUND")):
    net = odb.dbNet_create(blk, n)
    net.setSpecial()
    net.setSigType(t)
if os.path.exists(TT_TEMPLATE):
    # Tiny Tapeout's own 8x4 block template: die, rows and the fixed pin positions (Metal4, top edge)
    tcl(f"read_def -floorplan_initialize {TT_TEMPLATE}")
    metrics["floorplan"] = "TT template " + os.path.basename(TT_TEMPLATE)
else:
    fp = d.getFloorplan()
    u = d.micronToDBU
    fp.initFloorplan(odb.Rect(0, 0, u(DIE[0]), u(DIE[1])),
                     odb.Rect(u(2.88), u(3.78), u(DIE[0] - 2.88), u(DIE[1] - 3.78)),
                     fp.findSite("CoreSite"))
    metrics["floorplan"] = "plain 8x4 die, pins placed by OpenROAD"
d.getFloorplan().makeTracks()
tcl("set_wire_rc -signal -layer Metal2\nset_wire_rc -clock -layer Metal3")
if not os.path.exists(TT_TEMPLATE):
    tcl("place_pins -hor_layers Metal3 -ver_layers Metal2 -min_distance 2")
# ------------------------------------------------------------------ signature macro
# fixed at the location src/config.json gives LibreLane (MACROS.pemu_signature)
sig = CFG["MACROS"]["pemu_signature"]["instances"]["signature"]["location"]
inst = d.getBlock().findInst("signature")
inst.setLocation(int(sig[0] * d.micronToDBU(1)), int(sig[1] * d.micronToDBU(1)))
inst.setPlacementStatus("FIRM")      # odb name for DEF FIXED
metrics["signature_location_um"] = sig

# PDN as configured by TT/LibreLane for IHP: Metal1 follow-pin rails + Metal4 straps, 50 um pitch
tcl("""
add_global_connection -net VPWR -pin_pattern {^VDD$} -power
add_global_connection -net VGND -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -power VPWR -ground VGND
define_pdn_grid -name stdcell_grid -starts_with POWER -voltage_domain CORE -pins Metal4
add_pdn_stripe -grid stdcell_grid -layer Metal1 -width 0.44 -followpins
add_pdn_stripe -grid stdcell_grid -layer Metal4 -width 2.1 -pitch 50 -offset 10 -spacing 22.9
add_pdn_connect -grid stdcell_grid -layers {Metal1 Metal4}
pdngen
""")

# ------------------------------------------------------------------ placement
metrics["target_density"] = DENSITY
tcl(f"global_placement -density {DENSITY:.2f} -pad_left 0 -pad_right 0")
tcl("estimate_parasitics -placement")
tcl("repair_design -max_wire_length 300")
tcl("detailed_placement")
tcl("estimate_parasitics -placement")

# ------------------------------------------------------------------ CTS
tcl("clock_tree_synthesis -root_buf sg13cmos5l_buf_8 "
    "-buf_list {sg13cmos5l_buf_8 sg13cmos5l_buf_4 sg13cmos5l_buf_2 sg13cmos5l_buf_1}")
tcl("set_propagated_clock [all_clocks]")
tcl("estimate_parasitics -placement")
if "--dbg-hold" in sys.argv:
    print(tcl("report_checks -path_delay min -corner fast -format full_clock_expanded -digits 3", quiet=True))
    print(tcl("report_checks -path_delay min -corner typ -digits 3", quiet=True))
    sys.exit(0)
tcl("repair_timing -setup -setup_margin 0.1")
tcl("repair_timing -hold -hold_margin 0.1 -max_buffer_percent 60")
tcl("detailed_placement")
tcl("filler_placement {sg13cmos5l_decap_8 sg13cmos5l_decap_4 sg13cmos5l_fill_2 sg13cmos5l_fill_1}")
tcl("check_placement -verbose")

# ------------------------------------------------------------------ routing
tcl("set_routing_layers -signal Metal1-Metal4 -clock Metal1-Metal4")
tcl("global_route -allow_congestion -congestion_report_file "
    + os.path.join(OUT, "congestion.rpt"))
tcl("estimate_parasitics -global_routing")
if "--droute" in sys.argv:
    tcl("detailed_route -output_drc " + os.path.join(OUT, "droute_drc.rpt") + " -verbose 1 -droute_end_iter 20")

# ------------------------------------------------------------------ reports
import re


def slack_of(rep):
    m = re.findall(r"(-?\d+\.\d+)\s+slack", rep)
    return float(m[0]) if m else None


def rep(cmd, name):
    path = os.path.join(OUT, name)
    d.evalTclString(f"{cmd} > {path}")
    return open(path).read() if os.path.exists(path) else ""


for corner in ("typ", "slow", "fast"):
    for kind in ("max", "min"):
        r = rep(f"report_checks -corner {corner} -path_delay {kind} -format full_clock_expanded "
                f"-fields {{slew cap fanout}} -digits 3", f"sta_{corner}_{kind}.rpt")
        metrics[f"{'setup' if kind == 'max' else 'hold'}_slack_{corner}_ns"] = slack_of(r)
metrics["tns"] = rep("report_tns", "tns.rpt").strip()
blk = d.getBlock()
cell_area = sum(i.getMaster().getWidth() * i.getMaster().getHeight() for i in blk.getInsts()
                if not i.getMaster().getName().startswith(("sg13cmos5l_fill", "sg13cmos5l_decap")))
dbu = blk.getDbUnitsPerMicron()
metrics["cell_area_um2"] = round(cell_area / dbu / dbu)
metrics["die_area_um2"] = round(DIE[0] * DIE[1])
metrics["utilisation_pct"] = round(100 * metrics["cell_area_um2"] / metrics["die_area_um2"], 1)
metrics["clock_skew"] = rep("report_clock_skew", "skew.rpt").strip()
metrics["drv_violators"] = rep("report_check_types -max_slew -max_capacitance -max_fanout -violators",
                               "drv.rpt").strip()[:1500]
metrics["fmax_typ_MHz_est"] = round(1000 / (CLK_NS - metrics["setup_slack_typ_ns"]), 1)
metrics["fmax_slow_MHz_est"] = round(1000 / (CLK_NS - metrics["setup_slack_slow_ns"]), 1)
metrics["instances"] = len(d.getBlock().getInsts())
open(os.path.join(OUT, "metrics.json"), "w").write(json.dumps(metrics, indent=2))
tcl("write_def " + os.path.join(OUT, "pemu_final.def"), quiet=True)
tcl("write_db " + os.path.join(OUT, "pemu_final.odb"), quiet=True)
print(json.dumps(metrics, indent=2))
