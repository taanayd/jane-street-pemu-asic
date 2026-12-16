import sys, klayout.lay as lay
v = lay.LayoutView()
v.set_config("background-color", "#ffffff")
v.set_config("grid-visible", "false")
v.load_layout(sys.argv[1], True)
v.load_layer_props("/opt/ihp/ihp-sg13cmos5l/libs.tech/klayout/tech/sg13cmos5l.lyp")
v.max_hier(); v.zoom_fit()
v.save_image(sys.argv[2], 2000, 1110)
print("ok")
