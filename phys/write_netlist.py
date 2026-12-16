import os
from openroad import Design, Tech
P="/opt/ihp/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell"
tech=Tech(); tech.readLiberty(f"{P}/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib")
d=Design(tech); d.readDb("out/pemu_routed.odb")
d.evalTclString("write_verilog -remove_cells {sg13cmos5l_fill_1 sg13cmos5l_fill_2 sg13cmos5l_decap_4 sg13cmos5l_decap_8} out/pemu_postroute_netlist.v")
print(os.path.getsize("out/pemu_postroute_netlist.v"))
