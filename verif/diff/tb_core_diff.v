// Differential testbench: replays a per-cycle stimulus file into pemu_core and
// dumps the architectural state after every rising edge. Compared against
// model/pemu_model.py by run_diff.py.
`timescale 1ns/1ps
`default_nettype none
module tb_core_diff;
  reg clk = 0;
  reg [63:0] stim [0:`NCYC-1];
  integer fd, k;

  wire        rst        = stim_r[60];
  wire        en         = stim_r[59];
  wire        imem_we    = stim_r[58];
  wire [5:0]  imem_waddr = stim_r[57:52];
  wire        cfg_we     = stim_r[51];
  wire        cfg_idx    = stim_r[50];
  wire [15:0] host_wdata = stim_r[49:34];
  wire        tx_wr      = stim_r[33];
  wire        rx_rd      = stim_r[32];
  wire [15:0] pins_in    = stim_r[31:16];
  wire [15:0] time_in    = stim_r[15:0];
  reg  [63:0] stim_r = 0;

  wire tx_full, rx_empty, flag, trace_req;
  wire [15:0] rx_data;
  wire [7:0] pins_out, pins_oe, trace_dat;

  pemu_core dut (
    .clk(clk), .rst(rst), .en(en), .imem_we(imem_we), .imem_waddr(imem_waddr),
    .cfg_we(cfg_we), .cfg_idx(cfg_idx), .host_wdata(host_wdata),
    .tx_wr(tx_wr), .tx_full(tx_full), .rx_rd(rx_rd), .rx_data(rx_data), .rx_empty(rx_empty),
    .pins_in(pins_in), .time_in(time_in), .pins_out(pins_out), .pins_oe(pins_oe),
    .flag(flag), .trace_req(trace_req), .trace_dat(trace_dat));

  wire [2:0] txc = dut.u_txf.wp - dut.u_txf.rp;
  wire [2:0] rxc = dut.u_rxf.wp - dut.u_rxf.rp;

  initial begin
    $readmemh(`STIM, stim);
    fd = $fopen(`TRACE, "w");
    for (k = 0; k < `NCYC; k = k + 1) begin
      stim_r = stim[k];
      #5;
      // combinational outputs before the edge
      $fwrite(fd, "%0d %0h ", trace_req, trace_req ? trace_dat : 8'h0);
      clk = 1; #5; clk = 0;
      $fwrite(fd, "%0h %0h %0h %0h %0h %0h %0h %0h %0h %0h %0h %0h %0h %0h %0h\n",
              dut.pc, dut.x, dut.y, dut.osr, dut.isr, dut.osr_cnt, dut.dly,
              pins_out, pins_oe, flag, dut.divcnt, dut.lob, txc, rxc,
              rx_empty ? 17'h1ffff : {1'b0, rx_data});
    end
    $fclose(fd);
    $finish;
  end
endmodule
