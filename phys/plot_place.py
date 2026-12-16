"""Draws the placed cells of a DEF, coloured by role (flops / hold buffers / clock tree / logic)."""
import re, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PatchCollection
from matplotlib.patches import Rectangle
LEF = "/opt/ihp/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef"
size, cur = {}, None
for line in open(LEF):
    m = re.match(r"\s*MACRO\s+(\S+)", line)
    if m: cur = m.group(1)
    m = re.match(r"\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)", line)
    if m and cur: size[cur] = (float(m.group(1)), float(m.group(2)))
cats = {"flip-flops": ("#2a6fdb", []), "hold-fix delay cells": ("#e8833a", []),
        "clock tree": ("#c2185b", []), "logic": ("#8a8f98", [])}
txt = open(sys.argv[1]).read()
for name, macro, x, y in re.findall(r"-\s+(\S+)\s+(sg13cmos5l_\w+)\s+(?:\+\s+SOURCE\s+\w+\s+)?\+\s+(?:PLACED|FIXED)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)", txt):
    if "fill" in macro or "decap" in macro:
        continue
    w, h = size.get(macro, (0, 0))
    k = ("flip-flops" if "dfrb" in macro else "hold-fix delay cells" if "dlygate" in macro or name.startswith("hold")
         else "clock tree" if name.startswith("clkbuf") else "logic")
    cats[k][1].append(Rectangle((int(x) / 1000, int(y) / 1000), w, h))
fig, ax = plt.subplots(figsize=(13, 7.4), dpi=110)
for k, (col, rects) in cats.items():
    ax.add_collection(PatchCollection(rects, facecolor=col, edgecolor="none", alpha=0.9))
    ax.plot([], [], "s", color=col, label=f"{k} ({len(rects)})")
ax.set_xlim(0, 1724.16); ax.set_ylim(0, 710.64); ax.set_aspect("equal")
ax.add_patch(Rectangle((0, 0), 1724.16, 710.64, fill=False, edgecolor="#333", lw=1))
ax.set_xlabel("µm"); ax.set_ylabel("µm")
ax.set_title("PEMU v0.3 RTL on Tiny Tapeout 8x4 tile, IHP SG13CMOS5L (routed; fillers hidden)", fontsize=11)
ax.legend(loc="upper right", frameon=False, fontsize=9)
for s in ("top", "right"): ax.spines[s].set_visible(False)
plt.tight_layout(); plt.savefig(sys.argv[2])
print("saved", sys.argv[2], {k: len(v[1]) for k, v in cats.items()})
