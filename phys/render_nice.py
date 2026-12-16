#!/usr/bin/env python3
"""
Presentation renders of the routed GDS: dark background, one colour per routing layer,
standard cells as a faint footprint, signature highlighted; plus a close-up of the
signature.     python3 render_nice.py out/tt_um_taanayd_pemu.gds out/
"""
import os
import sys

import klayout.db as db
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                     # noqa: E402
from matplotlib.collections import PolyCollection   # noqa: E402

GDS, OUT = sys.argv[1], sys.argv[2]
BG = "#0d1015"
ROUTE = [("Metal1", 8, "#3d7be0", 0.55), ("Metal2", 10, "#d15ad8", 0.55),
         ("Metal3", 30, "#2fc4a6", 0.55), ("Metal4", 50, "#f2d74a", 0.65)]
TM1 = (126, "#ff8f1f")

ly = db.Layout()
ly.read(GDS)
top = ly.top_cell()
dbu = ly.dbu
W, H = top.dbbox().width(), top.dbbox().height()


def polys(region):
    out = []
    for p in region.each():
        if p.holes():                      # resolve holes into hull-only pieces for drawing
            for q in db.Region(p).decompose_trapezoids_to_region().each():
                out.append([(r.x * dbu, r.y * dbu) for r in q.each_point_hull()])
            continue
        out.append([(q.x * dbu, q.y * dbu) for q in p.each_point_hull()])
    return out


def cells_region():
    r = db.Region()
    for inst in top.each_inst():
        name = ly.cell(inst.cell_index).name
        if name.startswith("sg13cmos5l_") and not any(k in name for k in ("fill", "decap", "via")):
            r.insert(inst.bbox())
    return r.merged()


def draw(ax, box=None):
    ax.set_facecolor(BG)
    ax.add_collection(PolyCollection(polys(cells_region()), facecolors="#26303d", edgecolors="none"))
    for name, l, col, a in ROUTE:
        li = ly.find_layer(l, 0)
        if li is None:
            continue
        reg = db.Region(top.shapes(li))                      # top-level routing only
        for inst in top.each_inst():                          # plus the router's via cells
            c = ly.cell(inst.cell_index)
            if not c.name.startswith("sg13cmos5l_") and c.name != "pemu_signature":
                reg.insert(db.Region(c.begin_shapes_rec(li)).transformed(inst.cplx_trans))
        if box:
            reg &= db.Region(box.to_itype(dbu))
        ax.add_collection(PolyCollection(polys(reg.merged()), facecolors=col, alpha=a,
                                         edgecolors="none", label=name))
    li = ly.find_layer(TM1[0], 0)
    if li is not None:
        from matplotlib.patches import PathPatch
        from matplotlib.path import Path
        first = True
        for p in db.Region(top.begin_shapes_rec(li)).merged().each():   # polygons with holes
            rings = [list(p.each_point_hull())] + [list(p.each_point_hole(h)) for h in range(p.holes())]
            verts, codes = [], []
            for ring in rings:
                pts = [(q.x * dbu, q.y * dbu) for q in ring]
                verts += pts + [pts[0]]
                codes += [Path.MOVETO] + [Path.LINETO] * (len(pts) - 1) + [Path.CLOSEPOLY]
            ax.add_patch(PathPatch(Path(verts, codes), facecolor=TM1[1], edgecolor="none",
                                   label="TopMetal1 (signature)" if first else None))
            first = False
    ax.set_aspect(1)
    ax.set_xticks([]), ax.set_yticks([])
    for s in ax.spines.values():
        s.set_color("#3a4250")


fig = plt.figure(figsize=(24, 24 * H / W + 1.2), facecolor=BG)
ax = fig.add_axes([0.01, 0.06, 0.98, 0.9])
draw(ax)
ax.set_xlim(0, W), ax.set_ylim(0, H)
leg = ax.legend(loc="lower left", bbox_to_anchor=(0, -0.075), ncol=5, frameon=False,
                fontsize=14, labelcolor="#c9d1dc")
fig.text(0.99, 0.015, "PEMU  ·  tt_um_taanayd_pemu  ·  Tiny Tapeout 8×4  ·  IHP SG13CMOS5L  ·  "
         "1724 × 711 µm", ha="right", color="#c9d1dc", fontsize=14)
fig.savefig(os.path.join(OUT, "layout_dark.png"), dpi=100, facecolor=BG)
print("wrote layout_dark.png")

sig = [i for i in top.each_inst() if ly.cell(i.cell_index).name == "pemu_signature"]
if sig:
    b = sig[0].dbbox().enlarged(22, 14)
    fig = plt.figure(figsize=(14, 14 * b.height() / b.width()), facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    draw(ax, b)
    ax.set_xlim(b.left, b.right), ax.set_ylim(b.bottom, b.top)
    fig.savefig(os.path.join(OUT, "signature.png"), dpi=110, facecolor=BG)
    print("wrote signature.png")
