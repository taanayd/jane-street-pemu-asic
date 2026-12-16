#!/usr/bin/env python3
"""Post-route STA: RC extraction (OpenRCX with the IHP pattern rules) on the routed ODB."""
import json, os, re, sys
PERIOD = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0      # ns; 16.667 = 60 MHz
TAG = "" if PERIOD == 20.0 else f"_{round(1000 / PERIOD)}MHz"
from openroad import Design, Tech
HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, "out")
PDK = os.environ.get("PDK_ROOT_IHP", "/opt/ihp") + "/ihp-sg13cmos5l"
CELLS = f"{PDK}/libs.ref/sg13cmos5l_stdcell"
LIB = {"typ": "typ_1p20V_25C", "slow": "slow_1p08V_125C", "fast": "fast_1p32V_m40C"}
tech = Tech()
d = Design(tech)
d.evalTclString("define_corners typ slow fast\n" + "\n".join(
    f"read_liberty -corner {k} {CELLS}/lib/sg13cmos5l_stdcell_{v}.lib" for k, v in LIB.items()))
d.readDb(os.path.join(OUT, "pemu_routed.odb"))
d.evalTclString(f"""
create_clock -name clk -period {PERIOD} [get_ports clk]
set_clock_uncertainty 0.25 [all_clocks]
set_input_delay {PERIOD * 0.2} -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_output_delay {PERIOD * 0.2} -clock clk [all_outputs]
set_driving_cell -lib_cell sg13cmos5l_buf_4 -pin X [delete_from_list [all_inputs] [get_ports clk]]
set_load 0.006 [all_outputs]
set_propagated_clock [all_clocks]
""")
rules = f"{PDK}/libs.tech/librelane/IHP_rcx_patterns.rules"
print(d.evalTclString(f"define_process_corner -ext_model_index 0 X\nextract_parasitics -ext_model_file {rules}"))
spef = os.path.join(OUT, "pemu_routed.spef")
m = {"clock_period_ns": PERIOD}
d.evalTclString(f"write_spef {spef}")
for c in LIB:
    d.evalTclString(f"read_spef -corner {c} {spef}")
def rep(cmd, name):
    p = os.path.join(OUT, name); d.evalTclString(f"{cmd} > {p}")
    return open(p).read() if os.path.exists(p) else ""
for c in LIB:
    for k in ("max", "min"):
        r = rep(f"report_checks -corner {c} -path_delay {k} -format full_clock_expanded -digits 3",
                f"sta_postroute{TAG}_{c}_{k}.rpt")
        s = re.findall(r"(-?\d+\.\d+)\s+slack", r)
        m[f"{'setup' if k == 'max' else 'hold'}_slack_{c}_ns"] = float(s[0]) if s else None
m["tns"] = rep("report_tns", f"tns_postroute{TAG}.rpt").strip()
m["fmax_typ_MHz_est"] = round(1000 / (PERIOD - m["setup_slack_typ_ns"]), 1)
m["fmax_slow_MHz_est"] = round(1000 / (PERIOD - m["setup_slack_slow_ns"]), 1)
json.dump(m, open(os.path.join(OUT, f"metrics_postroute{TAG}.json"), "w"), indent=2)
print(json.dumps(m, indent=2))
