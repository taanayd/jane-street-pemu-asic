"""
PEMU golden reference model (ISA v0.2), clock-cycle accurate at the pemu_core boundary.

Written from docs/ISA.md and docs/TIMING.md, *not* from the RTL. The differential
test (verif/diff) drives this model and the RTL with identical per-cycle stimulus
and compares the full architectural state after every rising clock edge.
"""
from collections import deque
from dataclasses import dataclass, field

M16 = 0xFFFF
FIFO_DEPTH = 4


@dataclass
class Inputs:
    rst: int = 0
    en: int = 0
    imem_we: int = 0
    imem_waddr: int = 0
    cfg_we: int = 0
    cfg_idx: int = 0
    host_wdata: int = 0
    tx_wr: int = 0
    rx_rd: int = 0
    pins_in: int = 0
    time_in: int = 0


@dataclass
class Core:
    imem_depth: int = 64
    imem: list = field(default_factory=lambda: [0] * 64)
    clkdiv: int = 0
    cfg: int = 0x0008
    divcnt: int = 0
    pc: int = 0
    x: int = 0
    y: int = 0
    osr: int = 0
    isr: int = 0
    osr_cnt: int = 0
    dly: int = 0
    prev_in: int = 0
    lob: int = 0                    # last bit shifted out by OUT
    pins_out: int = 0
    pins_oe: int = 0
    flag: int = 0
    txf: deque = field(default_factory=deque)
    rxf: deque = field(default_factory=deque)
    cov: dict = field(default_factory=dict)

    # -------------------------------------------------------------- helpers
    def _c(self, key):
        self.cov[key] = self.cov.get(key, 0) + 1

    @property
    def width(self):
        w = self.cfg & 0x1F
        return 16 if w == 0 or w > 16 else w

    def reset(self):
        self.clkdiv, self.cfg, self.divcnt = 0, 0x0008, 0
        self.pc = self.x = self.y = self.osr = self.isr = self.osr_cnt = self.dly = 0
        self.prev_in = self.pins_out = self.pins_oe = self.flag = self.lob = 0
        self.txf.clear()
        self.rxf.clear()

    def rx_head(self):
        return self.rxf[0] if self.rxf else None

    # -------------------------------------------------------------- one clock
    def step(self, i: Inputs):
        """Advance one rising clock edge. Returns dict of combinational outputs
        sampled *before* the edge (trace_req, trace_dat)."""
        outs = {"trace_req": 0, "trace_dat": 0}
        imem_write = (i.imem_waddr % self.imem_depth, i.host_wdata) if i.imem_we else None

        if i.rst:
            self.reset()
            if imem_write:
                self.imem[imem_write[0]] = imem_write[1]
            return outs

        cfg = self.cfg
        side_en, side_od = (cfg >> 15) & 1, (cfg >> 14) & 1
        side_pin, jmp_pin = (cfg >> 11) & 7, (cfg >> 7) & 15
        out_msb, in_msb = (cfg >> 6) & 1, (cfg >> 5) & 1
        width = self.width
        wm1 = (width - 1) & 15

        tick = i.en and self.divcnt == 0
        commit = tick and self.dly == 0
        tx_pop = rx_push = 0
        new = {}

        if tick:
            new["prev_in"] = i.pins_in
            if self.dly:
                new["dly"] = self.dly - 1
                self._c("delay_tick")
            else:
                new.update(self._execute(i, side_en, side_od, side_pin, jmp_pin,
                                         out_msb, in_msb, width, wm1))
                tx_pop, rx_push = new.pop("_tx_pop"), new.pop("_rx_push")
                if new.pop("_trace"):
                    outs = {"trace_req": 1, "trace_dat": self.imem[self.pc] & 0xFF}

        # divider
        if not i.en:
            ndiv = 0
        elif self.divcnt == 0:
            ndiv = self.clkdiv
        else:
            ndiv = self.divcnt - 1

        # FIFOs (all decisions use pre-edge occupancy)
        tx_full, rx_full = len(self.txf) == FIFO_DEPTH, len(self.rxf) == FIFO_DEPTH
        tx_empty, rx_empty = not self.txf, not self.rxf
        isr_before = self.isr
        if tx_pop:
            assert not tx_empty
            self.txf.popleft()
        if i.tx_wr and not tx_full:
            self.txf.append(i.host_wdata)
        if i.rx_rd and not rx_empty:
            self.rxf.popleft()
        if rx_push:
            assert not rx_full
            self.rxf.append(isr_before)

        # registers
        if i.cfg_we:
            if i.cfg_idx:
                self.cfg = i.host_wdata
            else:
                self.clkdiv = i.host_wdata
        if imem_write:
            self.imem[imem_write[0]] = imem_write[1]
        for k, v in new.items():
            setattr(self, k, v)
        self.divcnt = ndiv
        return outs

    def _execute(self, i, side_en, side_od, side_pin, jmp_pin, out_msb, in_msb, width, wm1):
        ins = self.imem[self.pc]
        op, arg = ins >> 12, ins & 0xFF
        side_val = (ins >> 11) & 1
        ins_dly = (ins >> 8) & (7 if side_en else 15)
        pin = arg & 15
        pin_v = (i.pins_in >> pin) & 1
        drivable = pin < 8

        pc = (self.pc + 1) % self.imem_depth
        x, y, osr, isr, cnt = self.x, self.y, self.osr, self.isr, self.osr_cnt
        out, oe, flag = self.pins_out, self.pins_oe, self.flag
        stall = tx_pop = rx_push = trace = 0
        lob, tmo_dec = self.lob, False

        def setbit(v, b, val):
            return (v & ~(1 << b)) | (val << b)

        if op in (0x0, 0xC):
            cond = ((op == 0xC) << 2) | (arg >> 6)
            take = [lambda: True, lambda: x == 0, lambda: x != 0, lambda: y == 0,
                    lambda: y != 0, lambda: x != y,
                    lambda: (i.pins_in >> jmp_pin) & 1 == 1, lambda: cnt != 0][cond]()
            if cond == 2:
                x = (x - 1) & M16
            if cond == 4:
                y = (y - 1) & M16
            if take:
                pc = arg & 0x3F & (self.imem_depth - 1)
            self._c(f"jmp{cond}_{'T' if take else 'N'}")
        elif op == 0x1:
            pol, edge = (arg >> 4) & 1, (arg >> 5) & 1
            if edge:
                stall = not (pin_v == pol and ((self.prev_in >> pin) & 1) != pol)
            else:
                stall = pin_v != pol
            if (arg >> 6) & 1 and stall:            # timeout mode, counted in Y
                if self.y == 0:
                    stall = False
                    self._c("wait_timeout")
                else:
                    tmo_dec = True
            self._c(f"wait{'E' if edge else 'L'}_{'stall' if stall else 'go'}")
        elif op == 0x2:
            if drivable:
                if (arg >> 5) & 1:
                    oe = setbit(oe, pin, (arg >> 4) & 1)
                else:
                    out = setbit(out, pin, (arg >> 4) & 1)
            self._c("set")
        elif op == 0x3:
            obit = (osr >> wm1) & 1 if out_msb else osr & 1
            if drivable:
                if (arg >> 5) & 1:
                    oe = setbit(oe, pin, obit)
                elif (arg >> 4) & 1:
                    out, oe = setbit(out, pin, 0), setbit(oe, pin, obit ^ 1)
                else:
                    out = setbit(out, pin, obit)
            lob = obit
            osr = ((osr << 1) & M16) if out_msb else (osr >> 1)
            cnt = max(cnt - 1, 0)
            self._c("out")
        elif op == 0x4:
            isr = ((isr << 1) & M16) | pin_v if in_msb else (isr >> 1) | (pin_v << wm1)
            self._c("in")
        elif op == 0x5:
            if self.txf:
                osr, cnt, tx_pop = self.txf[0], width, 1
                self._c("pull_ok")
            elif arg & 1:
                stall = 1
                self._c("pull_stall")
            else:
                osr, cnt = x, width
                self._c("pull_nb_empty")
        elif op == 0x6:
            if len(self.rxf) < FIFO_DEPTH:
                rx_push, isr = 1, 0
                self._c("push_ok")
            elif arg & 1:
                stall = 1
                self._c("push_stall")
            else:
                isr = 0
                self._c("push_drop")
        elif op == 0x7:
            s = arg & 15
            src = {0: x, 1: y, 2: osr, 3: isr, 5: i.pins_in, 6: i.time_in, 7: x ^ M16}.get(s, 0)
            d = arg >> 4
            if d == 0:
                x = src
            elif d == 1:
                y = src
            elif d == 2:
                osr, cnt = src, width
            elif d == 3:
                isr = src
            elif d == 5:
                out = src & 0xFF
            elif d == 6:
                oe = src & 0xFF
            self._c(f"mov{d}")
        elif op == 0x8:
            x = arg
        elif op == 0x9:
            y = arg
        elif op == 0xA:
            x = (arg << 8) | (x & 0xFF)
        elif op == 0xB:
            flag = arg & 1
        elif op == 0xD:
            trace = 1
            self._c("trace")
        elif op == 0xE:                            # ALU, X <- f(X, Y)
            f = arg >> 4
            if f == 0:
                x = (x + y) & M16
            elif f == 1:
                x = (x - y) & M16
            elif f == 2:
                x = x ^ y
            elif f == 3:
                x = x & y
            elif f == 4:
                x = x | y
            elif f == 5:
                x = (x << 1) & M16
            elif f == 6:
                x = x >> 1
            elif f == 7:
                x = bin(x).count("1") & 1
            elif f == 8:
                x = ((i.pins_in >> jmp_pin) & 1) ^ self.lob
            elif f == 9:
                x = (x + 1) & M16
            self._c(f"alu{f}" if f <= 9 else "alu_nop")
        else:
            self._c("nop")

        if stall:
            pc, x, y, osr, isr, cnt = self.pc, self.x, self.y, self.osr, self.isr, self.osr_cnt
            out, oe, flag, tx_pop, rx_push, trace = self.pins_out, self.pins_oe, self.flag, 0, 0, 0
            lob = self.lob
            if tmo_dec:
                y = (self.y - 1) & M16
        if side_en:
            if side_od:
                out, oe = setbit(out, side_pin, 0), setbit(oe, side_pin, side_val ^ 1)
            else:
                out = setbit(out, side_pin, side_val)
            self._c("side_stalled" if stall else "side")

        return dict(pc=pc, x=x, y=y, osr=osr, isr=isr, osr_cnt=cnt, pins_out=out,
                    pins_oe=oe, flag=flag, lob=lob, dly=0 if stall else ins_dly,
                    _tx_pop=tx_pop, _rx_push=rx_push, _trace=trace)

    def state(self):
        return (self.pc, self.x, self.y, self.osr, self.isr, self.osr_cnt, self.dly,
                self.pins_out, self.pins_oe, self.flag, self.divcnt, self.lob,
                len(self.txf), len(self.rxf), self.rxf[0] if self.rxf else None)
