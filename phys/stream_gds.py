"""DEF (routed) + LEF + cell GDS -> GDS, using the PDK KLayout layer map (what LibreLane's
KLayout stream-out does)."""
import sys, klayout.db as db
PDK = "/opt/ihp/ihp-sg13cmos5l"
C = PDK + "/libs.ref/sg13cmos5l_stdcell"
opt = db.LoadLayoutOptions()
c = opt.lefdef_config
import os
SIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "macros", "pemu_signature")
c.lef_files = [C + "/lef/sg13cmos5l_tech.lef", C + "/lef/sg13cmos5l_stdcell.lef", SIG + ".lef"]
c.map_file = PDK + "/libs.tech/klayout/tech/sg13cmos5l.map"
c.macro_resolution_mode = 1          # macros as empty cells, filled from the cell GDS below
c.read_lef_with_def = False
ly = db.Layout()
ly.read(sys.argv[1], opt)
top = ly.top_cell().name
ly.read(C + "/gds/sg13cmos5l_stdcell.gds")   # merges the real cell layouts by name
ly.read(SIG + ".gds")                        # and the signature artwork
for ci in list(ly.top_cells()):
    if ci.name != top:
        ci.prune_cell()
ly.write(sys.argv[2])
print("wrote", sys.argv[2], "top", top, "bbox", ly.cell(top).dbbox())
