/*
 * PEMU - Protocol EMUlator ASIC (Tiny Tapeout / IHP SG13CMOS5L), v0.3
 *
 * 2 x pemu_core sharing 8 bidirectional protocol pins (with host-controlled
 * pin ownership), 5 extra input-only pins, a 24-bit timestamp + pin-change /
 * marker trace engine, and an SPI-slave host port.
 *
 *   ui[0] HOST_SCK  ui[1] HOST_CS_N  ui[2] HOST_MOSI  ui[7:3] = P8..P12 (inputs)
 *   uo[0] HOST_MISO uo[1] FLAG0 uo[2] FLAG1 uo[3] RXNE0 uo[4] RXNE1
 *   uo[5] TRACE_NE  uo[6] OWN_ERR uo[7] TRACE_OVF
 *   uio[7:0] = P0..P7 (bidirectional)
 *
 * Host protocol: docs/HOST_PROTOCOL.md (SPI mode 0, MSB first, SCK <= clk/10,
 * one command per CS_N-low transaction, first MISO byte = STATUS).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tt_um_taanayd_pemu (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  localparam NC = 2;
  localparam AW = 6;                         // IMEM address bits (64 words)
  wire rst = ~rst_n;

  // ---------------------------------------------------------------- synchronisers
  reg [7:0] ui_s1, ui_s2, uio_s1, uio_s2;
  always @(posedge clk) begin
    ui_s1  <= ui_in;   ui_s2  <= ui_s1;
    uio_s1 <= uio_in;  uio_s2 <= uio_s1;
  end

  wire sck  = ui_s2[0];
  wire csn  = ui_s2[1];
  wire mosi = ui_s2[2];
  wire [15:0] pins_s = {3'b000, ui_s2[7:3], uio_s2};     // P15..P0

  // ---------------------------------------------------------------- timestamp
  reg [23:0] ts;
  always @(posedge clk) ts <= rst ? 24'd0 : ts + 1'b1;

  // ---------------------------------------------------------------- host SPI slave
  reg        sck_q;
  reg [2:0]  bitcnt;
  reg [6:0]  sh_in;
  reg [7:0]  miso_sr;
  reg [2:0]  hdr;          // byte index in transaction, saturating at 7
  reg        par;          // byte index parity
  reg [7:0]  cmd;
  reg [AW-1:0] addr;
  reg        cidx;
  reg [7:0]  hi;
  reg [39:0] rd_buf;       // read-back buffer (RX word or trace entry)
  reg [NC-1:0] en_mask;
  reg [7:0]  own;          // bit i: 0 = core0 owns Pi, 1 = core1 owns Pi
  reg [15:0] tmask;
  reg        t_en, t_ovf;
  reg [NC-1:0] own_err;

  wire rise = sck & ~sck_q;
  wire fall = ~sck & sck_q;
  wire byte_done = ~csn & rise & (bitcnt == 3'd7);
  wire [7:0] b = {sh_in, mosi};

  wire [NC-1:0] tx_full, rx_empty, flag, trc_req;
  wire [15:0]   rx_data [0:NC-1];
  wire [7:0]    p_out [0:NC-1];
  wire [7:0]    p_oe  [0:NC-1];
  wire [7:0]    trc_dat [0:NC-1];

  wire        tf_empty, tf_full;
  wire [39:0] tf_rdata;

  wire [7:0] status  = {tx_full[1], ~rx_empty[1], tx_full[0], ~rx_empty[0],
                        en_mask[1], en_mask[0], flag[1], flag[0]};
  wire [7:0] xstatus = {~tf_empty, t_ovf, t_en, 3'b000, own_err};

  wire [3:0] c_hi = cmd[7:4];
  wire       c_n  = cmd[0];

  reg [NC-1:0] imem_we, cfg_we, tx_wr, rx_rd, host_rst;
  reg          tf_rd_host;
  wire [15:0]  wdata = {hi, b};

  always @(*) begin
    imem_we = 0;  cfg_we = 0;  tx_wr = 0;  rx_rd = 0;  tf_rd_host = 1'b0;
    if (byte_done) begin
      if (hdr == 3'd0 && b[7:4] == 4'h4 && !rx_empty[b[0]]) rx_rd[b[0]] = 1'b1;
      if (hdr == 3'd0 && b == 8'h61 && !tf_empty)            tf_rd_host  = 1'b1;
      if (hdr >= 3'd3 && par == 1'b1) begin
        if (c_hi == 4'h1) imem_we[c_n] = 1'b1;
        if (c_hi == 4'h2) cfg_we[c_n]  = 1'b1;
      end
      if (hdr >= 3'd2 && par == 1'b0 && c_hi == 4'h3) tx_wr[c_n] = 1'b1;
    end
  end

  // pin ownership errors from the cores (computed below)
  wire [NC-1:0] err_now;
  wire          t_clear;
  reg           t_clear_r;
  assign t_clear = t_clear_r;

  always @(posedge clk) begin
    host_rst  <= 0;
    t_clear_r <= 1'b0;
    if (rst) begin
      sck_q <= 0;  bitcnt <= 0;  sh_in <= 0;  miso_sr <= 0;  hdr <= 0;  par <= 0;
      cmd <= 0;  addr <= 0;  cidx <= 0;  hi <= 0;  rd_buf <= 0;  en_mask <= 0;
      own <= 8'h00;  tmask <= 16'h0000;  t_en <= 1'b0;  own_err <= 0;
      host_rst <= {NC{1'b1}};
    end else begin
      own_err <= own_err | err_now;
      sck_q <= sck;
      if (csn) begin
        bitcnt <= 0;  hdr <= 0;  par <= 0;
        miso_sr <= status;
      end else begin
        if (rise) begin
          sh_in  <= b[6:0];
          bitcnt <= bitcnt + 1'b1;
        end
        if (fall && bitcnt != 3'd0) miso_sr <= {miso_sr[6:0], 1'b0};
        if (byte_done) begin
          par <= ~par;
          if (hdr != 3'd7) hdr <= hdr + 1'b1;
          miso_sr <= 8'd0;
          if (hdr == 3'd0) begin
            cmd <= b;
            if (b[7:4] == 4'h4) begin
              rd_buf  <= {24'd0, rx_empty[b[0]] ? 16'd0 : rx_data[b[0]]};
              miso_sr <= {7'd0, ~rx_empty[b[0]]};
            end
            if (b == 8'h60) begin
              miso_sr <= xstatus;
              own_err <= err_now;                 // read-to-clear (new errors win)
            end
            if (b == 8'h61) begin
              rd_buf  <= tf_empty ? 40'd0 : tf_rdata;
              miso_sr <= {7'd0, ~tf_empty};
            end
          end else if (hdr == 3'd1) begin
            case (c_hi)
              4'h1: addr <= b[AW-1:0];
              4'h2: cidx <= b[0];
              4'h3: hi   <= b;
              4'h4: miso_sr <= rd_buf[15:8];
              4'h5: case (cmd[3:0])
                      4'h0: en_mask  <= b[NC-1:0];
                      4'h1: host_rst <= b[NC-1:0];
                      4'h2: own      <= b;
                      4'h3: tmask[15:8] <= b;
                      4'h4: begin t_en <= b[0]; t_clear_r <= b[1]; end
                      default: ;
                    endcase
              4'h6: if (cmd[3:0] == 4'h1) miso_sr <= rd_buf[39:32];
              default: ;
            endcase
          end else begin
            if (c_hi == 4'h4 && hdr == 3'd2) miso_sr <= rd_buf[7:0];
            if (cmd == 8'h61) case (hdr)
                3'd2: miso_sr <= rd_buf[31:24];
                3'd3: miso_sr <= rd_buf[23:16];
                3'd4: miso_sr <= rd_buf[15:8];
                3'd5: miso_sr <= rd_buf[7:0];
                default: ;
              endcase
            if (cmd == 8'h53 && hdr == 3'd2) tmask[7:0] <= b;
            if ((c_hi == 4'h1 || c_hi == 4'h2) && par == 1'b0) hi <= b;
            if (c_hi == 4'h3 && par == 1'b1) hi <= b;
            if (c_hi == 4'h1 && par == 1'b1) addr <= addr + 1'b1;
          end
        end
      end
    end
  end

  // ---------------------------------------------------------------- cores
  genvar g;
  generate
    for (g = 0; g < NC; g = g + 1) begin : core
      pemu_core #(.IMEM_AW(AW)) u_core (
          .clk(clk), .rst(rst | host_rst[g]), .en(en_mask[g]),
          .imem_we(imem_we[g]), .imem_waddr(addr),
          .cfg_we(cfg_we[g]), .cfg_idx(cidx), .host_wdata(wdata),
          .tx_wr(tx_wr[g]), .tx_full(tx_full[g]),
          .rx_rd(rx_rd[g]), .rx_data(rx_data[g]), .rx_empty(rx_empty[g]),
          .pins_in(pins_s), .time_in(ts[15:0]),
          .pins_out(p_out[g]), .pins_oe(p_oe[g]), .flag(flag[g]),
          .trace_req(trc_req[g]), .trace_dat(trc_dat[g]));
    end
  endgenerate

  // ---------------------------------------------------------------- pin ownership
  wire [7:0] m0 = ~own, m1 = own;
  assign err_now = {|(p_oe[1] & ~m1), |(p_oe[0] & ~m0)};
  assign uio_oe  = (p_oe[0] & m0) | (p_oe[1] & m1);
  assign uio_out = (p_out[0] & p_oe[0] & m0) | (p_out[1] & p_oe[1] & m1);

  // ---------------------------------------------------------------- trace engine
  // entry = {type[1:0], payload[13:0], ts[23:0]}
  //   type 0: pin change, payload = P13..P0 after the change
  //   type 1/2: TRACE marker from core 0/1, payload = {6'b0, imm8}
  reg  [15:0] t_last;
  wire        pin_ev = t_en && (((pins_s ^ t_last) & tmask) != 16'd0);
  reg         tf_wr;
  reg  [39:0] tf_wdata;
  reg  [1:0]  n_ev;
  always @(*) begin
    tf_wr = 1'b0;  tf_wdata = 40'd0;
    n_ev  = {1'b0, pin_ev} + {1'b0, t_en & trc_req[0]} + {1'b0, t_en & trc_req[1]};
    if (pin_ev)                  begin tf_wr = 1'b1; tf_wdata = {2'd0, pins_s[13:0], ts}; end
    else if (t_en & trc_req[0])  begin tf_wr = 1'b1; tf_wdata = {2'd1, 6'd0, trc_dat[0], ts}; end
    else if (t_en & trc_req[1])  begin tf_wr = 1'b1; tf_wdata = {2'd2, 6'd0, trc_dat[1], ts}; end
  end

  always @(posedge clk) begin
    if (rst) begin
      t_last <= 16'd0;  t_ovf <= 1'b0;
    end else begin
      t_last <= pins_s;                      // tracked even while disabled
      if ((tf_wr && tf_full) || n_ev > 2'd1) t_ovf <= 1'b1;   // an event was lost
      if (t_clear) t_ovf <= 1'b0;
    end
  end

  pemu_fifo #(.W(40), .AW(3)) u_trace (
      .clk(clk), .rst(rst | t_clear), .wr(tf_wr), .wdata(tf_wdata),
      .rd(tf_rd_host), .rdata(tf_rdata), .empty(tf_empty), .full(tf_full));

  assign uo_out = {t_ovf, |own_err, ~tf_empty, ~rx_empty[1], ~rx_empty[0],
                   flag[1], flag[0], miso_sr[7]};

  wire _unused = &{ena, 1'b0};

`ifdef FORMAL
  initial assume (!rst_n);
  reg f_past = 1'b0;
  always @(posedge clk) f_past <= 1'b1;
  integer fi;
  always @(*) if (f_past) begin
    for (fi = 0; fi < 8; fi = fi + 1) begin
      // exactly the owner decides direction and value of each shared pin
      assert (uio_oe[fi] == (own[fi] ? p_oe[1][fi] : p_oe[0][fi]));
      if (uio_oe[fi]) assert (uio_out[fi] == (own[fi] ? p_out[1][fi] : p_out[0][fi]));
      // never a driven value on a pin that is not output-enabled
      if (!uio_oe[fi]) assert (!uio_out[fi]);
    end
  end
  always @(posedge clk) if (f_past && !$past(rst)) begin
    // a non-owner trying to drive is always recorded (sticky until read)
    if ($past(err_now[0])) assert (own_err[0]);
    if ($past(err_now[1])) assert (own_err[1]);
    // MISO only changes on SCK fall, CS high, or a completed byte
    if (!$past(csn) && !$past(fall) && !$past(byte_done)) assert (miso_sr == $past(miso_sr));
  end
`endif
endmodule
