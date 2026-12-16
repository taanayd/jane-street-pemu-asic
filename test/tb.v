`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  wire [7:0] uio_in;


  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  // Simple pad/bus model driven from cocotb:
  //   od_mask[i]=1 : open-drain bus with pull-up (I2C); low if DUT drives 0 or ext_low[i]
  //   od_mask[i]=0 : DUT value when DUT drives, otherwise ext_in[i]
  reg [7:0] ext_in;
  reg [7:0] ext_low;
  reg [7:0] od_mask;
  genvar i;
  generate for (i = 0; i < 8; i = i + 1) begin : pad
    assign uio_in[i] = od_mask[i] ? ~((uio_oe[i] & ~uio_out[i]) | ext_low[i])
                                  : (uio_oe[i] ? uio_out[i] : ext_in[i]);
  end endgenerate

  // Replace tt_um_example with your module name:
  tt_um_taanayd_pemu user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

endmodule
