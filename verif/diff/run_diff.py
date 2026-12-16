#!/usr/bin/env python3
"""
Constrained-random differential verification: RTL (pemu_core) vs golden model.

  python3 run_diff.py --programs 2000 --cycles 300 --seed 1 [--batches 5]

Each "program" = reset, random IMEM image (64 words, weighted towards useful
instructions), random CFG / CLKDIV, then N cycles of random environment:
pin activity, host FIFO traffic, enable toggling, occasional mid-run CFG writes
and resets. The full architectural state is compared after every clock edge.
On mismatch, the failing program is written to fail_<seed>.txt with a
disassembly and the cycle-by-cycle diff.
"""
import argparse
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "model"))
from pemu_model import Core, Inputs  # noqa: E402

FIELDS = ["pc", "x", "y", "osr", "isr", "osr_cnt", "dly", "pins_out", "pins_oe",
          "flag", "divcnt", "lob", "txcnt", "rxcnt", "rx_head"]

OP_WEIGHTS = [  # (op, weight)
    (0x0, 10), (0xC, 10), (0x1, 8), (0x2, 8), (0x3, 10), (0x4, 10), (0x5, 8),
    (0x6, 8), (0x7, 8), (0x8, 5), (0x9, 4), (0xA, 2), (0xB, 2), (0xD, 3), (0xE, 8), (0xF, 1)]


def rand_instr(r, plen):
    op = r.choices([o for o, _ in OP_WEIGHTS], [w for _, w in OP_WEIGHTS])[0]
    mid = r.choice([0] * 6 + list(range(16)))
    if op in (0x0, 0xC):
        arg = (r.randrange(4) << 6) | (r.randrange(plen) if r.random() < 0.9 else r.randrange(64))
    elif op == 0x1:
        arg = (r.randrange(8) << 4) | r.randrange(16)          # bit 6 = timeout mode
    elif op in (0x2, 0x3):
        arg = (r.randrange(4) << 4) | (r.randrange(8) if r.random() < 0.85 else r.randrange(16))
    elif op == 0x4:
        arg = r.randrange(16)
    elif op in (0x5, 0x6):
        arg = r.randrange(2) if r.random() < 0.8 else r.randrange(256)
    elif op == 0x7:
        arg = (r.choice([0, 1, 2, 3, 5, 6, 4, 7, 9, 15]) << 4) | r.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, 12])
    elif op == 0xE:
        arg = (r.choice(list(range(10)) * 3 + list(range(10, 16))) << 4) | r.randrange(16)
    else:
        arg = r.randrange(256)
    return (op << 12) | (mid << 8) | arg


def rand_cfg(r):
    w = r.choice([0, 1, 2, 7, 8, 9, 15, 16, 17, 31, r.randrange(32)])
    return (r.randrange(2) << 15) | (r.randrange(2) << 14) | (r.randrange(8) << 11) | \
           (r.randrange(16) << 7) | (r.randrange(2) << 6) | (r.randrange(2) << 5) | w


def gen_program(r, cycles):
    """Returns list of Inputs for one program."""
    st = []
    st += [Inputs(rst=1)] * 2
    plen = r.randrange(2, 65)
    for a in range(64):
        st.append(Inputs(imem_we=1, imem_waddr=a, host_wdata=rand_instr(r, plen)))
    st.append(Inputs(cfg_we=1, cfg_idx=1, host_wdata=rand_cfg(r)))
    st.append(Inputs(cfg_we=1, cfg_idx=0, host_wdata=r.choice([0, 0, 0, 1, 2, 3, 7])))
    pins = r.randrange(1 << 16)
    t = r.randrange(1 << 16)
    p_toggle = r.choice([0.02, 0.1, 0.3])
    p_tx, p_rx = r.choice([0.05, 0.2, 0.5]), r.choice([0.05, 0.2, 0.5])
    p_en = r.choice([1.0, 1.0, 0.9])
    for _ in range(cycles):
        if r.random() < p_toggle:
            pins ^= 1 << r.randrange(16)
        i = Inputs(en=int(r.random() < p_en), pins_in=pins, time_in=t,
                   tx_wr=int(r.random() < p_tx), rx_rd=int(r.random() < p_rx),
                   host_wdata=r.randrange(1 << 16))
        u = r.random()
        if u < 0.003:
            i.cfg_we, i.cfg_idx = 1, r.randrange(2)
            i.host_wdata = rand_cfg(r) if i.cfg_idx else r.randrange(4)
        elif u < 0.006:
            i.imem_we, i.imem_waddr = 1, r.randrange(64)
            i.host_wdata = rand_instr(r, plen)
        elif u < 0.007:
            i.rst = 1
        st.append(i)
        t = (t + 1) & 0xFFFF
    return st


def pack(i):
    v = (i.rst << 60) | (i.en << 59) | (i.imem_we << 58) | (i.imem_waddr << 52) | \
        (i.cfg_we << 51) | (i.cfg_idx << 50) | (i.host_wdata << 34) | (i.tx_wr << 33) | \
        (i.rx_rd << 32) | (i.pins_in << 16) | i.time_in
    return f"{v:016x}"


def disasm(w):
    op, mid, arg = w >> 12, (w >> 8) & 15, w & 0xFF
    names = {0: "jmpA", 1: "wait", 2: "set/dir", 3: "out", 4: "in", 5: "pull", 6: "push",
             7: "mov", 8: "setx", 9: "sety", 10: "setxh", 11: "flag", 12: "jmpB", 13: "trace", 14: "alu"}
    return f"{w:04x}  {names.get(op, 'nop'):8s} mid={mid:x} arg={arg:02x}"


def run_batch(seed, programs, cycles, workdir, mutate=None):
    r = random.Random(seed)
    progs = [gen_program(r, cycles) for _ in range(programs)]
    stim = [s for p in progs for s in p]
    bounds, acc = [], 0
    for p in progs:
        bounds.append((acc, acc + len(p)))
        acc += len(p)
    sf, tf = os.path.join(workdir, f"stim_{seed}.hex"), os.path.join(workdir, f"trace_{seed}.txt")
    with open(sf, "w") as f:
        f.write("\n".join(pack(s) for s in stim) + "\n")
    vvp = os.path.join(workdir, "tb_core_diff.vvp")
    subprocess.check_call(
        ["iverilog", "-g2012", "-o", vvp, f"-DNCYC={len(stim)}", f'-DSTIM="{sf}"',
         f'-DTRACE="{tf}"', os.path.join(HERE, "tb_core_diff.v"),
         os.path.join(ROOT, "src", "pemu_core.v"), os.path.join(ROOT, "src", "pemu_fifo.v")])
    subprocess.check_call(["vvp", "-n", vvp], stdout=subprocess.DEVNULL)

    core = Core()
    if mutate:
        mutate(core)
    rtl = open(tf).read().split("\n")
    for k, s in enumerate(stim):
        outs = core.step(s)
        st = core.state()
        f = rtl[k].split()
        r_trc, r_trd = int(f[0]), int(f[1], 16)
        vals = [int(v, 16) for v in f[2:]]
        rx_head_rtl = None if vals[14] == 0x1FFFF else vals[14]
        exp = list(st[:14]) + [st[14]]
        got = vals[:14] + [rx_head_rtl]
        if exp != got or (outs["trace_req"], outs["trace_dat"]) != (r_trc, r_trd):
            pi = next(n for n, (a, b) in enumerate(bounds) if a <= k < b)
            a, b = bounds[pi]
            fn = os.path.join(workdir, f"fail_seed{seed}_prog{pi}.txt")
            with open(fn, "w") as fo:
                fo.write(f"mismatch at global cycle {k}, program {pi}, local cycle {k - a}\n")
                for name, e, g in zip(FIELDS, exp, got):
                    fo.write(f"  {name:9s} model={e!s:>8} rtl={g!s:>8} {'<<<' if e != g else ''}\n")
                fo.write(f"  trace     model={outs['trace_req']},{outs['trace_dat']:02x} "
                         f"rtl={r_trc},{r_trd:02x}\n\nIMEM:\n")
                for n, w in enumerate(core.imem):
                    fo.write(f"  {n:02d}: {disasm(w)}\n")
            return False, fn, core.cov, len(stim)
    for p in (sf, tf):
        os.remove(p)
    return True, None, core.cov, len(stim)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=2000)
    ap.add_argument("--cycles", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--batches", type=int, default=1)
    ap.add_argument("--workdir", default=os.path.join(HERE, "build"))
    ap.add_argument("--selftest", action="store_true",
                    help="inject a bug into the model and check that it is caught")
    a = ap.parse_args()
    os.makedirs(a.workdir, exist_ok=True)

    if a.selftest:
        # Mutation testing of the harness itself: each mutant is a plausible
        # spec/RTL bug injected into the model; every one must be detected.
        def mut_xdec(core):
            orig = core._execute
            def ex(*args, **kw):
                d = orig(*args, **kw)
                ins = core.imem[core.pc]
                if ins >> 12 == 0 and (ins >> 6) & 3 == 2:
                    d["x"] = (core.x - 2) & 0xFFFF
                return d
            core._execute = ex

        def mut_side_stall(core):
            orig = core._execute
            def ex(*args, **kw):
                d = orig(*args, **kw)
                if d["pc"] == core.pc and d["dly"] == 0 and (core.cfg >> 15) & 1:
                    d["pins_out"], d["pins_oe"] = core.pins_out, core.pins_oe
                return d
            core._execute = ex

        def mut_edge_as_level(core):
            orig = core._execute
            def ex(i, *args, **kw):
                ins = core.imem[core.pc]
                if ins >> 12 == 1 and (ins >> 5) & 1:
                    saved = core.prev_in
                    core.prev_in = i.pins_in ^ 0xFFFF   # every level looks like an edge
                    d = orig(i, *args, **kw)
                    core.prev_in = saved
                    return d
                return orig(i, *args, **kw)
            core._execute = ex

        def mut_in_pos(core):
            orig = core._execute
            def ex(i, *args, **kw):
                ins = core.imem[core.pc]
                d = orig(i, *args, **kw)
                if ins >> 12 == 4 and not (core.cfg >> 5) & 1 and core.width < 16:
                    pin_v = (i.pins_in >> (ins & 15)) & 1
                    d["isr"] = (core.isr >> 1) | (pin_v << core.width)
                return d
            core._execute = ex

        def mut_timeout_off_by_one(core):
            orig = core._execute
            def ex(i, *args, **kw):
                ins = core.imem[core.pc]
                if ins >> 12 == 1 and (ins >> 6) & 1 and core.y == 1:
                    saved = core.y
                    core.y = 0          # times out one tick early
                    d = orig(i, *args, **kw)
                    core.y = saved
                    return d
                return orig(i, *args, **kw)
            core._execute = ex

        bad = 0
        for name, m in [("x-- decrements by 2", mut_xdec),
                        ("side-set dropped while stalled", mut_side_stall),
                        ("edge WAIT behaves as level WAIT", mut_edge_as_level),
                        ("IN LSB-first inserts at bit width", mut_in_pos),
                        ("WAIT timeout fires one tick early", mut_timeout_off_by_one)]:
            ok, fn, _, _ = run_batch(a.seed, 300, a.cycles, a.workdir, mutate=m)
            print(f"mutant '{name}': {'KILLED' if not ok else 'SURVIVED'}")
            bad += ok
        sys.exit(1 if bad else 0)

    total_cov, cycles, t0 = {}, 0, time.time()
    for b in range(a.batches):
        seed = a.seed + b
        ok, fn, cov, n = run_batch(seed, a.programs, a.cycles, a.workdir)
        cycles += n
        for k, v in cov.items():
            total_cov[k] = total_cov.get(k, 0) + v
        if not ok:
            print(f"FAIL seed={seed}: see {fn}")
            print(open(fn).read()[:3000])
            sys.exit(1)
        print(f"batch seed={seed}: {a.programs} programs, {n} cycles: MATCH")
    print(f"\nTOTAL: {a.programs * a.batches} random programs, {cycles} cycles compared, "
          f"0 mismatches ({time.time() - t0:.0f}s)")
    print("coverage (model events):")
    for k in sorted(total_cov):
        print(f"  {k:16s} {total_cov[k]}")
    zero = [k for k in ["jmp0_T", "jmp1_T", "jmp1_N", "jmp2_T", "jmp2_N", "jmp3_T", "jmp3_N",
                        "jmp4_T", "jmp4_N", "jmp5_T", "jmp5_N", "jmp6_T", "jmp6_N", "jmp7_T",
                        "jmp7_N", "waitL_stall", "waitL_go", "waitE_stall", "waitE_go",
                        "pull_ok", "pull_stall", "pull_nb_empty", "push_ok", "push_stall",
                        "push_drop", "side", "side_stalled", "trace", "delay_tick", "wait_timeout"]
                       + [f"alu{n}" for n in range(10)]
            if total_cov.get(k, 0) == 0]
    if zero:
        print("UNCOVERED:", zero)
        sys.exit(2)


if __name__ == "__main__":
    main()
