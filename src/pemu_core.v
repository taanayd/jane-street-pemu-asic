/*
 * PEMU - Protocol EMUlator core (ISA v0.2)
 *
 * A tiny, cycle-exact "pin CPU" in the spirit of RP2040 PIO / TI PRU.
 * One instruction per tick (tick = clk / (CLKDIV+1)), optional per-instruction
 * delay and side-set, 16-bit shift registers, 4-deep TX/RX FIFOs to the host.
 *
 * The normative definition of every bit of behaviour in this file is
 * docs/ISA.md + docs/TIMING.md, and model/pemu_model.py is the executable
 * version of that spec (checked cycle-by-cycle against this RTL).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module pemu_core #(
    parameter IMEM_AW = 6                    // 64 instructions
) (
    input  wire               clk,
    input  wire               rst,           // synchronous, active high
    input  wire               en,            // core run enable

    // host side
    input  wire               imem_we,
    input  wire [IMEM_AW-1:0] imem_waddr,
    input  wire               cfg_we,
    input  wire               cfg_idx,       // 0 = CLKDIV, 1 = CFG
    input  wire [15:0]        host_wdata,
    input  wire               tx_wr,         // host -> core FIFO
    output wire               tx_full,
    input  wire               rx_rd,         // core -> host FIFO
    output wire [15:0]        rx_data,
    output wire               rx_empty,

    // environment
    input  wire [15:0]        pins_in,       // already synchronised; P0..P15
    input  wire [15:0]        time_in,       // global timestamp (low 16 bits)

    output reg  [7:0]         pins_out,
    output reg  [7:0]         pins_oe,
    output reg                flag,
    output wire               trace_req,     // TRACE instruction committed this cycle
    output wire [7:0]         trace_dat
);
  // ------------------------------------------------------------------ opcodes
  localparam OP_JMPA = 4'h0, OP_WAIT = 4'h1, OP_SET  = 4'h2, OP_OUT  = 4'h3,
             OP_IN   = 4'h4, OP_PULL = 4'h5, OP_PUSH = 4'h6, OP_MOV  = 4'h7,
             OP_SETX = 4'h8, OP_SETY = 4'h9, OP_SETXH= 4'hA, OP_FLAG = 4'hB,
             OP_JMPB = 4'hC, OP_TRACE= 4'hD, OP_ALU  = 4'hE;   // F: NOP

  // ------------------------------------------------------------------ storage
  reg [15:0] imem [0:(1<<IMEM_AW)-1];
  reg [15:0] clkdiv, cfg;

  always @(posedge clk) begin
    if (imem_we) imem[imem_waddr] <= host_wdata;
  end

  always @(posedge clk) begin
    if (rst) begin
      clkdiv <= 16'd0;
      cfg    <= 16'h0008;                    // width 8, LSB-first, no side-set
    end else if (cfg_we) begin
      if (cfg_idx) cfg <= host_wdata;
      else         clkdiv <= host_wdata;
    end
  end

  wire       side_en  = cfg[15];
  wire       side_od  = cfg[14];
  wire [2:0] side_pin = cfg[13:11];
  wire [3:0] jmp_pin  = cfg[10:7];
  wire       out_msb  = cfg[6];
  wire       in_msb   = cfg[5];
  wire [4:0] width    = (cfg[4:0] == 5'd0 || cfg[4:0] > 5'd16) ? 5'd16 : cfg[4:0];
  wire [3:0] wm1      = width[3:0] - 4'd1;   // width-1 (0..15)

  // ------------------------------------------------------------------ FIFOs
  wire        txf_empty, rxf_full;
  wire [15:0] txf_data;
  wire        txf_pop, rxf_push;             // gated by commit (assigned below)
  reg         txf_rd, rxf_wr;

  pemu_fifo #(.W(16), .AW(2)) u_txf (
      .clk(clk), .rst(rst), .wr(tx_wr), .wdata(host_wdata),
      .rd(txf_pop), .rdata(txf_data), .empty(txf_empty), .full(tx_full));

  pemu_fifo #(.W(16), .AW(2)) u_rxf (
      .clk(clk), .rst(rst), .wr(rxf_push), .wdata(isr),
      .rd(rx_rd), .rdata(rx_data), .empty(rx_empty), .full(rxf_full));

  // ------------------------------------------------------------------ tick
  reg [15:0] divcnt;
  wire tick = en && (divcnt == 16'd0);
  always @(posedge clk) begin
    if (rst || !en)        divcnt <= 16'd0;
    else if (divcnt == 0)  divcnt <= clkdiv;
    else                   divcnt <= divcnt - 1'b1;
  end

  // ------------------------------------------------------------------ state
  reg [IMEM_AW-1:0] pc;
  reg [15:0] x, y, osr, isr;
  reg [4:0]  osr_cnt;                        // bits left in OSR
  reg [3:0]  dly;
  reg [15:0] prev_in;                        // pins_in at previous tick (edge WAIT)
  reg        lob;                            // last bit shifted out by OUT (bus compare)

  wire [15:0] ins      = imem[pc];
  wire [3:0]  op       = ins[15:12];
  wire [7:0]  arg      = ins[7:0];
  wire        side_val = ins[11];
  wire [3:0]  ins_dly  = side_en ? {1'b0, ins[10:8]} : ins[11:8];
  wire [3:0]  pin      = arg[3:0];
  wire        pin_v    = pins_in[pin];
  wire        pin_o    = (pin[3] == 1'b0);   // P0..P7 are drivable

  // next-state temporaries
  reg [IMEM_AW-1:0] pc_n;
  reg [15:0] x_n, y_n, osr_n, isr_n, src;
  reg [4:0]  osr_cnt_n;
  reg [7:0]  out_n, oe_n;
  reg        flag_n, stall, take, obit, trc, lob_n, tmo_dec;
  reg [2:0]  cond;

  always @(*) begin
    pc_n = pc + 1'b1;  x_n = x;  y_n = y;  osr_n = osr;  isr_n = isr;
    osr_cnt_n = osr_cnt;  out_n = pins_out;  oe_n = pins_oe;  flag_n = flag;
    stall = 1'b0;  take = 1'b0;  txf_rd = 1'b0;  rxf_wr = 1'b0;  trc = 1'b0;
    src = 16'd0;  obit = out_msb ? osr[wm1] : osr[0];  lob_n = lob;  tmo_dec = 1'b0;
    cond = {op == OP_JMPB, arg[7:6]};

    case (op)
      OP_JMPA, OP_JMPB: begin
        case (cond)
          3'd0: take = 1'b1;                                   // always
          3'd1: take = (x == 16'd0);                           // !x
          3'd2: begin take = (x != 16'd0); x_n = x - 1'b1; end // x--
          3'd3: take = (y == 16'd0);                           // !y
          3'd4: begin take = (y != 16'd0); y_n = y - 1'b1; end // y--
          3'd5: take = (x != y);                               // x!=y
          3'd6: take = pins_in[jmp_pin];                       // pin
          3'd7: take = (osr_cnt != 5'd0);                      // !osre
        endcase
        if (take) pc_n = arg[IMEM_AW-1:0];
      end
      OP_WAIT: begin
        if (arg[5]) stall = !((pin_v == arg[4]) && (prev_in[pin] != arg[4]));  // edge
        else        stall = (pin_v != arg[4]);                                  // level
        // timeout mode: Y counts down while waiting; Y == 0 ends the wait
        if (arg[6] && stall) begin
          if (y == 16'd0) stall = 1'b0;                            // timed out
          else            tmo_dec = 1'b1;
        end
      end
      OP_SET: if (pin_o) begin
        if (arg[5]) oe_n[pin[2:0]]  = arg[4];
        else        out_n[pin[2:0]] = arg[4];
      end
      OP_OUT: begin
        if (pin_o) begin
          if (arg[5])      oe_n[pin[2:0]] = obit;                   // to direction
          else if (arg[4]) begin out_n[pin[2:0]] = 1'b0; oe_n[pin[2:0]] = ~obit; end
          else             out_n[pin[2:0]] = obit;
        end
        lob_n     = obit;
        osr_n     = out_msb ? (osr << 1) : (osr >> 1);
        osr_cnt_n = (osr_cnt == 5'd0) ? 5'd0 : osr_cnt - 1'b1;
      end
      OP_IN: begin
        if (in_msb) isr_n = (isr << 1) | {15'd0, pin_v};
        else        isr_n = (isr >> 1) | ({15'd0, pin_v} << wm1);
      end
      OP_PULL: begin
        if (!txf_empty) begin
          osr_n = txf_data;  osr_cnt_n = width;  txf_rd = 1'b1;
        end else if (arg[0]) stall = 1'b1;
        else begin osr_n = x;  osr_cnt_n = width; end
      end
      OP_PUSH: begin
        if (!rxf_full) begin
          rxf_wr = 1'b1;  isr_n = 16'd0;
        end else if (arg[0]) stall = 1'b1;
        else isr_n = 16'd0;                                        // drop
      end
      OP_MOV: begin
        case (arg[3:0])
          4'd0: src = x;        4'd1: src = y;
          4'd2: src = osr;      4'd3: src = isr;
          4'd5: src = pins_in;  4'd6: src = time_in;
          4'd7: src = ~x;
          default: src = 16'd0;
        endcase
        case (arg[7:4])
          4'd0: x_n = src;      4'd1: y_n = src;
          4'd2: begin osr_n = src; osr_cnt_n = width; end
          4'd3: isr_n = src;
          4'd5: out_n = src[7:0];
          4'd6: oe_n  = src[7:0];
          default: ;
        endcase
      end
      OP_SETX:  x_n = {8'd0, arg};
      OP_SETY:  y_n = {8'd0, arg};
      OP_SETXH: x_n = {arg, x[7:0]};
      OP_FLAG:  flag_n = arg[0];
      OP_TRACE: trc = 1'b1;
      OP_ALU: case (arg[7:4])
        4'd0: x_n = x + y;
        4'd1: x_n = x - y;
        4'd2: x_n = x ^ y;
        4'd3: x_n = x & y;
        4'd4: x_n = x | y;
        4'd5: x_n = x << 1;
        4'd6: x_n = x >> 1;
        4'd7: x_n = {15'd0, ^x};                                   // parity
        4'd8: x_n = {15'd0, pins_in[jmp_pin] ^ lob};               // bus != last OUT bit
        4'd9: x_n = x + 1'b1;
        default: ;
      endcase
      default: ;                                                   // NOP
    endcase

    if (stall) begin                     // a stalled instruction changes nothing ...
      pc_n = pc;  x_n = x;  y_n = y;  osr_n = osr;  isr_n = isr;
      osr_cnt_n = osr_cnt;  flag_n = flag;  txf_rd = 1'b0;  rxf_wr = 1'b0;
      out_n = pins_out;  oe_n = pins_oe;  lob_n = lob;
      if (tmo_dec) y_n = y - 1'b1;                                 // WAIT timeout countdown
    end

    // ... except side-set, which is asserted whenever the instruction is presented
    if (side_en) begin
      if (side_od) begin out_n[side_pin] = 1'b0; oe_n[side_pin] = ~side_val; end
      else               out_n[side_pin] = side_val;
    end
  end

  wire commit = tick && (dly == 4'd0) && !rst;   // instruction presented this tick

  always @(posedge clk) begin
    if (rst) begin
      pc <= 0;  x <= 0;  y <= 0;  osr <= 0;  isr <= 0;  osr_cnt <= 0;  dly <= 0;
      pins_out <= 8'd0;  pins_oe <= 8'd0;  flag <= 1'b0;  prev_in <= 16'd0;  lob <= 1'b0;
    end else if (tick) begin
      prev_in <= pins_in;
      if (dly != 4'd0) dly <= dly - 1'b1;
      else begin
        pc <= pc_n;  x <= x_n;  y <= y_n;  osr <= osr_n;  isr <= isr_n;
        osr_cnt <= osr_cnt_n;  pins_out <= out_n;  pins_oe <= oe_n;  flag <= flag_n;
        lob <= lob_n;
        if (!stall) dly <= ins_dly;
      end
    end
  end

  assign txf_pop   = commit & txf_rd;
  assign rxf_push  = commit & rxf_wr;
  assign trace_req = commit & trc & ~stall;
  assign trace_dat = arg;

`ifdef FORMAL
  // --------------------------------------------------------------- properties
  reg f_past = 1'b0;
  always @(posedge clk) f_past <= 1'b1;
  initial assume (rst);
  reg [2:0] f_sp = 3'd0;                          // side pin index of the previous cycle
  always @(posedge clk) f_sp <= side_pin;
  wire f_side_out = pins_out[f_sp];
  wire f_side_oe  = pins_oe[f_sp];

  always @(posedge clk) if (f_past && !$past(rst)) begin
    // ticks only happen when the divider is at zero and the core is enabled
    if ($past(en) && $past(divcnt) != 0) assert (divcnt == $past(divcnt) - 1'b1);
    // nothing architectural moves without a tick
    if (!$past(tick)) begin
      assert (pc == $past(pc));   assert (x == $past(x));     assert (y == $past(y));
      assert (osr == $past(osr)); assert (isr == $past(isr)); assert (dly == $past(dly));
      assert (pins_out == $past(pins_out)); assert (pins_oe == $past(pins_oe));
    end
    // while the divider is counting, architectural state is frozen
    if ($past(divcnt) != 16'd0 || !$past(en)) begin
      assert (pc == $past(pc));  assert (dly == $past(dly));  assert (x == $past(x));
      assert (pins_out == $past(pins_out)); assert (pins_oe == $past(pins_oe));
    end
    // during a delay only the delay counter moves
    if ($past(tick) && $past(dly) != 0) begin
      assert (dly == $past(dly) - 1'b1);
      assert (pc == $past(pc));  assert (x == $past(x));  assert (y == $past(y));
      assert (osr == $past(osr)); assert (isr == $past(isr));
      assert (pins_out == $past(pins_out)); assert (pins_oe == $past(pins_oe));
    end
    // a stalled instruction holds all state except side-set pins
    if ($past(commit) && $past(stall)) begin
      assert (pc == $past(pc));  assert (x == $past(x));
      if ($past(tmo_dec)) assert (y == $past(y) - 1'b1);   // WAIT timeout counts down ...
      else                assert (y == $past(y));          // ... nothing else moves Y
      assert (lob == $past(lob));
      assert (osr == $past(osr)); assert (isr == $past(isr)); assert (dly == 0);
      assert (flag == $past(flag)); assert (osr_cnt == $past(osr_cnt));
      if (!$past(side_en)) begin
        assert (pins_out == $past(pins_out)); assert (pins_oe == $past(pins_oe));
      end
    end
    // side-set is visible on the pin after every presented instruction (stalled or not)
    if ($past(commit) && $past(side_en)) begin
      if ($past(side_od)) assert (f_side_oe == !$past(side_val) && f_side_out == 1'b0);
      else                assert (f_side_out == $past(side_val));
    end
    // a committed instruction loads its delay field exactly
    if ($past(commit) && !$past(stall)) assert (dly == $past(ins_dly));
    // non-jump instructions fall through to pc+1
    if ($past(commit) && !$past(stall) && $past(op) != OP_JMPA && $past(op) != OP_JMPB)
      assert (pc == $past(pc) + 1'b1);
    // x--/y-- conditions always decrement
    if ($past(commit) && $past(op) == OP_JMPA && $past(arg[7:6]) == 2'd2) assert (x == $past(x) - 1'b1);
    if ($past(commit) && $past(op) == OP_JMPB && $past(arg[7:6]) == 2'd0) assert (y == $past(y) - 1'b1);
    // OSR bit counter never exceeds 16
    assert (osr_cnt <= 5'd16);
    // FIFO strobes only on a committed, non-stalled instruction
    if ($past(txf_pop) || $past(rxf_push)) assert ($past(commit) && !$past(stall));
  end
  always @(*) begin
    if (txf_pop)  assert (!txf_empty);
    if (rxf_push) assert (!rxf_full);
  end
  // reachability: the interesting situations are not vacuous
  always @(posedge clk) if (f_past && !$past(rst)) begin
    cover ($past(commit) && $past(stall) && $past(side_en) && $past(op) == OP_WAIT);
    cover ($past(commit) && $past(op) == OP_PUSH && $past(rxf_full));
    cover ($past(tick) && $past(dly) == 4'd3);
    cover ($past(commit) && $past(op) == OP_WAIT && $past(arg[5]) && !$past(stall));
    cover ($past(commit) && $past(op) == OP_WAIT && $past(arg[6]) && $past(y) == 16'd0
           && $past(pin_v) != $past(arg[4]));                // a WAIT that timed out
  end
  // a WAIT with timeout can never stall forever: with Y == 0 it always completes,
  // and while it stalls Y strictly decreases (checked above)
  always @(*) if (commit && op == OP_WAIT && arg[6] && y == 16'd0) assert (!stall);
  // without timeout mode a WAIT completes exactly when its condition holds
  always @(*) if (commit && op == OP_WAIT && !arg[6]) begin
    if (arg[5]) assert (stall == !((pin_v == arg[4]) && (prev_in[pin] != arg[4])));
    else        assert (stall == (pin_v != arg[4]));
  end
  // the bus-compare ALU op returns exactly pin XOR last OUT bit
  always @(posedge clk) if (f_past && !$past(rst)) begin
    if ($past(commit) && $past(op) == OP_ALU && $past(arg[7:4]) == 4'd8)
      assert (x == {15'd0, $past(pins_in[jmp_pin]) ^ $past(lob)});
  end
`endif
endmodule
