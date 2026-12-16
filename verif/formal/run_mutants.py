#!/usr/bin/env python3
"""Mutation test of the formal property set: each mutant must FAIL the proof."""
import os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "../../src/pemu_core.v")).read()
a = SRC.index("    if (stall) begin                     // a stalled instruction changes nothing ...")
b = SRC.index("    // ... except side-set")
c = SRC.index("  end\n\n  wire commit")
MUTANTS = {
    "side-set dropped while stalled": SRC[:a] + SRC[b:c] + SRC[a:b] + SRC[c:],
    "delay field ignored": SRC.replace("if (!stall) dly <= ins_dly;", "if (!stall) dly <= 4'd0;"),
    "PULL pops FIFO while stalled": SRC.replace("assign txf_pop   = commit & txf_rd;",
                                                "assign txf_pop   = tick & (op == OP_PULL);"),
    "x-- does not decrement": SRC.replace("x_n = x - 1'b1; end // x--", "end // x--"),
    "tick ignores divider": SRC.replace("wire tick = en && (divcnt == 16'd0);", "wire tick = en;"),
    "WAIT timeout never fires": SRC.replace("if (y == 16'd0) stall = 1'b0;", "if (1'b0) stall = 1'b0;"),
    "bus compare ignores last OUT bit": SRC.replace("x_n = {15'd0, pins_in[jmp_pin] ^ lob};", "x_n = {15'd0, pins_in[jmp_pin]};"),
    "timeout countdown also runs without timeout mode": SRC.replace("if (arg[6] && stall) begin", "if (stall) begin"),
    "stall advances pc": SRC.replace("      pc_n = pc;  x_n = x;  y_n = y;  osr_n = osr;  isr_n = isr;\n      osr_cnt_n",
                                     "      x_n = x;  y_n = y;  osr_n = osr;  isr_n = isr;\n      osr_cnt_n"),
}
os.makedirs(os.path.join(HERE, "mut"), exist_ok=True)
killed = 0
for n, (name, txt) in enumerate(MUTANTS.items()):
    assert txt != SRC, name
    v = os.path.join(HERE, "mut", f"m{n}.v")
    open(v, "w").write(txt)
    sby = os.path.join(HERE, "mut", f"m{n}.sby")
    open(sby, "w").write(f"""[options]
mode prove
[engines]
abc pdr
[script]
read_verilog -formal -DFORMAL pemu_fifo.v
read_verilog -formal -DFORMAL m{n}.v
chparam -set IMEM_AW 3 pemu_core
prep -top pemu_core
[files]
{os.path.join(HERE, '../../src/pemu_fifo.v')}
{v}
""")
    out = subprocess.run(["sby", "-f", sby], cwd=os.path.join(HERE, "mut"),
                         capture_output=True, text=True).stdout
    dead = "returned FAIL" in out
    killed += dead
    print(f"{'KILLED  ' if dead else 'SURVIVED'} {name}")
TOP = open(os.path.join(HERE, "../../src/project.v")).read()
TOP_MUTANTS = {
    "ownership mask ignored on OE": TOP.replace("assign uio_oe  = (p_oe[0] & m0) | (p_oe[1] & m1);",
                                                "assign uio_oe  = p_oe[0] | p_oe[1];"),
    "ownership error not sticky": TOP.replace("own_err <= own_err | err_now;", "own_err <= err_now & 2'b10;"),
}
for n, (name, txt) in enumerate(TOP_MUTANTS.items()):
    assert txt != TOP, name
    v = os.path.join(HERE, "mut", f"t{n}.v")
    open(v, "w").write(txt)
    sby = os.path.join(HERE, "mut", f"t{n}.sby")
    open(sby, "w").write(f"""[options]
mode prove
[engines]
abc pdr
[script]
read_verilog -formal -DFORMAL pemu_fifo.v
read_verilog -formal -DFORMAL pemu_core.v
read_verilog -formal -DFORMAL t{n}.v
prep -top tt_um_taanayd_pemu
[files]
{os.path.join(HERE, '../../src/pemu_fifo.v')}
{os.path.join(HERE, '../../src/pemu_core.v')}
{v}
""")
    out = subprocess.run(["sby", "-f", sby], cwd=os.path.join(HERE, "mut"),
                         capture_output=True, text=True).stdout
    dead = "returned FAIL" in out
    killed += dead
    print(f"{'KILLED  ' if dead else 'SURVIVED'} {name}")
total = len(MUTANTS) + len(TOP_MUTANTS)
print(f"{killed}/{total} mutants killed")
sys.exit(0 if killed == total else 1)
