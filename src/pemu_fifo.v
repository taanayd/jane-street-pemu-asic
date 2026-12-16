/*
 * PEMU - small synchronous FIFO (power-of-two depth)
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module pemu_fifo #(
    parameter W  = 16,
    parameter AW = 2               // depth = 2**AW
) (
    input  wire         clk,
    input  wire         rst,       // synchronous, active high
    input  wire         wr,
    input  wire [W-1:0] wdata,
    input  wire         rd,
    output wire [W-1:0] rdata,     // first-word-fall-through
    output wire         empty,
    output wire         full
);
  reg [W-1:0] mem [0:(1<<AW)-1];
  reg [AW:0]  wp, rp;

  assign empty = (wp == rp);
  assign full  = (wp[AW] != rp[AW]) && (wp[AW-1:0] == rp[AW-1:0]);
  assign rdata = mem[rp[AW-1:0]];

  always @(posedge clk) begin
    if (rst) begin
      wp <= 0;
      rp <= 0;
    end else begin
      if (wr && !full) begin
        mem[wp[AW-1:0]] <= wdata;
        wp <= wp + 1'b1;
      end
      if (rd && !empty) rp <= rp + 1'b1;
    end
  end
`ifdef FORMAL
  // occupancy is always 0..DEPTH and flags agree with it
  wire [AW:0] f_cnt = wp - rp;
  reg f_init = 1'b0;                     // properties hold from the first reset on
  always @(posedge clk) if (rst) f_init <= 1'b1;
  always @(*) if (f_init && !rst) begin
    assert (f_cnt <= (1 << AW));
    assert (empty == (f_cnt == 0));
    assert (full  == (f_cnt == (1 << AW)));
  end
  // a write while full or a read while empty never changes the pointers
  always @(posedge clk) begin
    if (f_init && !$past(rst) && !rst) begin
      if ($past(full) && !$past(rd))  assert (wp == $past(wp));
      if ($past(empty) && !$past(wr)) assert (rp == $past(rp));
      if ($past(wr) && !$past(full))  assert (mem[$past(wp[AW-1:0])] == $past(wdata));
    end
  end
`endif
endmodule
