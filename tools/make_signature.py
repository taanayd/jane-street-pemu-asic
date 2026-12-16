#!/usr/bin/env python3
"""
Generates the 'TD 2026' signature macro (Tanay Das) for the Tiny Tapeout IHP tile:
macros/pemu_signature.gds + .lef, following https://tinytapeout.com/guides/creating-silicon-art/
(PR boundary 189/4). The art is on Metal4 (50/0), the top routing layer of a Tiny Tapeout
CMOS5L tile: TT's precheck forbids TopMetal1 in CMOS5L project GDS (it belongs to the chip-level
power grid). The macro is small enough to sit between two Metal4 power-strap pairs
(50 um pitch), and its LEF blocks Metal4 so the router keeps clear of it.

The font uses only whole pixels that share edges (no corner-only contacts); the "D" has
45-degree corners. The pixel (1.3 um) is far above Metal4 minimum width and
space (0.20 / 0.21 um).
Decorative only: no pins, no power, no connection to the design.
"""
import os
import klayout.db as db

NAME = "pemu_signature"
PX = 1.3                     # um per font pixel
MARGIN = 1.0                 # um from glyphs to the PR boundary
TEXT = "TD 2026"
FONT = {                     # 5 rows, top first
    "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "D": "chamfered",        # drawn as a polygon with 45-degree corners (see below)
    "2": ["###", "..#", "###", "#..", "###"],
    "0": ["###", "#.#", "#.#", "#.#", "###"],
    "6": ["###", "#..", "###", "#.#", "###"],
    " ": ["."] * 5,
}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "macros")


def build():
    ly = db.Layout()
    ly.dbu = 0.001
    top = ly.create_cell(NAME)
    tm1 = ly.layer(50, 0)       # Metal4.drawing
    prb = ly.layer(189, 4)
    region, x = db.Region(), 0
    for ch in TEXT:
        g = FONT[ch]
        if g == "chamfered":     # D: outline with 45-degree right corners minus a 1-pixel inset
            x0, y0, wd, ht = MARGIN + x * PX, MARGIN, 4 * PX, 5 * PX
            outer = db.DPolygon([db.DPoint(x0, y0), db.DPoint(x0 + wd - PX, y0),
                                 db.DPoint(x0 + wd, y0 + PX), db.DPoint(x0 + wd, y0 + ht - PX),
                                 db.DPoint(x0 + wd - PX, y0 + ht), db.DPoint(x0, y0 + ht)])
            c, xi0, yi0, xi1, yi1 = 0.55, x0 + PX, y0 + PX, x0 + wd - PX, y0 + ht - PX
            inner = db.DPolygon([db.DPoint(xi0, yi0), db.DPoint(xi1 - c, yi0), db.DPoint(xi1, yi0 + c),
                                 db.DPoint(xi1, yi1 - c), db.DPoint(xi1 - c, yi1), db.DPoint(xi0, yi1)])
            # inner chamfer c = 0.55 um keeps the diagonal stroke (PX + c)/sqrt(2) = 1.31 um wide,
            # and every vertex on the 5 nm grid; IHP allows 0/45/90-degree edges on Metal4
            region += db.Region(outer.to_itype(ly.dbu)) - db.Region(inner.to_itype(ly.dbu))
            x += 5
            continue
        for r, row in enumerate(g):
            for c, p in enumerate(row):
                if p == "#":
                    x0, y0 = MARGIN + (x + c) * PX, MARGIN + (4 - r) * PX
                    region.insert(db.DBox(x0, y0, x0 + PX, y0 + PX).to_itype(ly.dbu))
        x += len(g[0]) + 1
    region.merge()
    w = round(2 * MARGIN + (x - 1) * PX, 2)
    h = round(2 * MARGIN + 5 * PX, 2)
    top.shapes(tm1).insert(region)
    top.shapes(prb).insert(db.DBox(0, 0, w, h))
    os.makedirs(OUT, exist_ok=True)
    ly.write(os.path.join(OUT, NAME + ".gds"))
    lef = f"""VERSION 5.8 ;
BUSBITCHARS "[]" ;
DIVIDERCHAR "/" ;
UNITS
  DATABASE MICRONS 1000 ;
END UNITS

MACRO {NAME}
  CLASS BLOCK ;
  ORIGIN 0 0 ;
  FOREIGN {NAME} 0 0 ;
  SIZE {w:.3f} BY {h:.3f} ;
  SYMMETRY X Y ;
  OBS
    LAYER Metal4 ;
      RECT 0.000 0.000 {w:.3f} {h:.3f} ;
  END
END {NAME}

END LIBRARY
"""
    open(os.path.join(OUT, NAME + ".lef"), "w").write(lef)
    print(f"{NAME}: {w} x {h} um, {region.count()} polygons, "
          f"Metal4, min width/space {PX} um (rules 0.20/0.21)")


if __name__ == "__main__":
    build()
