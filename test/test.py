# SPDX-License-Identifier: Apache-2.0
"""
PEMU end-to-end tests (chip top level, real SPI host port).

Every protocol is *firmware*: each test assembles a program from firmware/,
loads it through the host port and checks the pins against an independent
Python model of the device on the other end of the wire.
"""
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from pemu_asm import Host, assemble, cfg_word  # noqa: E402

FW = os.path.join(os.path.dirname(__file__), "..", "firmware")
SPI_HALF = 5                     # host SCK half period in clk cycles (SCK = clk/10)
GL = os.environ.get("GATES") == "yes"


def fw(name):
    return assemble(open(os.path.join(FW, name)).read())


def bit(sig, i):
    return (int(sig.value) >> i) & 1


# ======================================================================= waveform capture
VCD_DIR = os.path.join(os.path.dirname(__file__), "vcd")


class VCDRecorder:
    """Records chosen pins (one sample per clk) into test/vcd/<name>.vcd, and the values the
    test expects into <name>.expect.json, so verif/sigrok/run_sigrok.py can decode the
    waveform with sigrok's protocol decoders, which share no code with this project."""

    def __init__(self, dut, name, signals, decoder, expect, scale=1):
        self.dut, self.name, self.signals, self.scale = dut, name, signals, scale
        self.decoder, self.expect, self.running = decoder, expect, True
        os.makedirs(VCD_DIR, exist_ok=True)
        self.f = open(os.path.join(VCD_DIR, name + ".vcd"), "w")
        self.f.write("$timescale 10 ns $end\n$scope module pemu $end\n")
        self.ids = {}
        for n, sig in enumerate(signals):
            self.ids[sig] = chr(33 + n)
            self.f.write(f"$var wire 1 {chr(33 + n)} {sig} $end\n")
        self.f.write("$upscope $end\n$enddefinitions $end\n")

    async def run(self):
        self.t, last = 0, {}
        while self.running:
            vals = {k: fn() for k, fn in self.signals.items()}
            ch = [f"{v}{self.ids[k]}" for k, v in vals.items() if last.get(k) != v]
            if ch:
                self.f.write(f"#{self.t * 2 * self.scale}\n" + "\n".join(ch) + "\n")
            last = vals
            await RisingEdge(self.dut.clk)
            self.t += 1

    def stop(self):
        """Ends the capture synchronously (the file is complete when this returns)."""
        import json
        self.running = False
        self.f.write(f"#{self.t * 2 * self.scale}\n")
        self.f.close()
        json.dump({"decoder": self.decoder, "expect": self.expect},
                  open(os.path.join(VCD_DIR, self.name + ".expect.json"), "w"), indent=1)


def pin_out(dut, i, idle=1):
    """Level a far-end device sees on a DUT-driven pin (idle level when not driven)."""
    return lambda: (bit(dut.uio_out, i) if bit(dut.uio_oe, i) else idle)


def pin_bus(dut, i):
    return lambda: bit(dut.uio_in, i)


# ======================================================================= host
class HostSPI:
    """Bit-banged SPI master on ui[2:0]; ui[7:3] (P8..P12) are free test inputs."""

    def __init__(self, dut):
        self.dut = dut
        self.ui = 0b010          # CS_N high, SCK low
        self.queue = []          # FIFO-fair lock: one SPI transaction at a time

    def _drive(self):
        self.dut.ui_in.value = self.ui

    def set_pin(self, p, v):     # drive input-only pins P8..P12
        assert 8 <= p <= 12
        b = p - 5
        self.ui = (self.ui & ~(1 << b)) | (v << b)
        self._drive()

    async def xfer(self, data: bytes, abort_after_bits=None) -> bytes:
        d = self.dut
        ticket = object()
        self.queue.append(ticket)
        while self.queue[0] is not ticket:
            await RisingEdge(d.clk)
        try:
            return await self._xfer(data, abort_after_bits)
        finally:
            self.queue.pop(0)

    async def _xfer(self, data, abort_after_bits):
        d = self.dut
        self.ui &= ~0b010
        self._drive()
        await ClockCycles(d.clk, SPI_HALF)
        out, nbits = [], 0
        for byte in data:
            rx = 0
            for i in range(7, -1, -1):
                if abort_after_bits is not None and nbits == abort_after_bits:
                    break
                self.ui = (self.ui & ~0b100) | (((byte >> i) & 1) << 2)
                self._drive()
                await ClockCycles(d.clk, SPI_HALF)
                rx = (rx << 1) | bit(d.uo_out, 0)
                self.ui |= 0b001
                self._drive()
                await ClockCycles(d.clk, SPI_HALF)
                self.ui &= ~0b001
                self._drive()
                nbits += 1
            out.append(rx)
        await ClockCycles(d.clk, SPI_HALF)
        self.ui |= 0b010
        self._drive()
        await ClockCycles(d.clk, SPI_HALF * 2)
        return bytes(out)

    async def load(self, core, words, cfg, clkdiv):
        await self.xfer(Host.reset(1 << core))
        await self.xfer(Host.write_imem(core, words))
        await self.xfer(Host.write_cfg(core, 0, clkdiv))
        await self.xfer(Host.write_cfg(core, 1, cfg))

    async def status(self):
        return (await self.xfer(b"\x00"))[0]

    async def push(self, core, words, wait=True):
        """Push words, waiting for TX FIFO space (status polling) when needed."""
        full_bit = 0x20 if core == 0 else 0x80
        for w in words:
            while wait and (await self.status()) & full_bit:
                pass
            await self.xfer(Host.push(core, [w]))

    async def pop(self, core):
        return Host.parse_pop(await self.xfer(Host.pop(core)))

    async def pop_n(self, core, n, timeout=200):
        got = []
        for _ in range(timeout):
            ok, w = await self.pop(core)
            if ok:
                got.append(w)
                if len(got) == n:
                    return got
        raise AssertionError(f"only {len(got)}/{n} words received: {got}")

    async def xstatus(self):
        return (await self.xfer(Host.xstatus()))[1]

    async def trace_pop(self):
        return Host.parse_trace(await self.xfer(Host.trace_pop()))


async def setup(dut, od_mask=0):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())   # 50 MHz
    dut.ena.value = 1
    dut.ui_in.value = 0b010
    dut.ext_in.value = 0xFF
    dut.ext_low.value = 0
    dut.od_mask.value = od_mask
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return HostSPI(dut)


def set_ext(dut, pin, v):
    """Read-modify-write of one external input. Not for two pins in the same time step
    (the second call would read the old value): write ext_in once instead (BUGS.md 008)."""
    cur = int(dut.ext_in.value)
    dut.ext_in.value = (cur & ~(1 << pin)) | (v << pin)


# ======================================================================= host port
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_host_port(dut):
    """STATUS first byte, enable bits, empty pops, aborted transactions, unknown commands."""
    h = await setup(dut)
    assert await h.status() == 0x00
    await h.load(0, fw("marker.pasm"), cfg_word(), 0)
    await h.xfer(Host.enable(0b01))
    assert (await h.status()) & 0b0100
    ok, w = await h.pop(1)
    assert not ok and w == 0, "empty pop must return valid=0, data=0"
    # aborted transaction (CS released mid-byte) must not corrupt the next command
    await h.xfer(Host.write_imem(1, [0xFFFF] * 4), abort_after_bits=13)
    await h.xfer(bytes([0xF7, 0x12, 0x34]))                     # unknown command: ignored
    await h.xfer(Host.write_imem(1, assemble("h: jmp h")))      # IMEM is not reset: load before enable
    await h.xfer(Host.enable(0b11))
    assert (await h.status()) & 0b1100 == 0b1100
    assert (await h.xstatus()) == 0x00


# ======================================================================= UART
async def uart_rx_monitor(dut, pin, bit_clks, nbits=8, nstop=1):
    """Waits for a start bit on uio_out[pin] and decodes one frame. Returns (value, ok)."""
    while bit(dut.uio_out, pin) == 1 or bit(dut.uio_oe, pin) == 0:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, bit_clks // 2)
    assert bit(dut.uio_out, pin) == 0, "start-bit glitch"
    v = 0
    for i in range(nbits):
        await ClockCycles(dut.clk, bit_clks)
        v |= bit(dut.uio_out, pin) << i
    for _ in range(nstop):
        await ClockCycles(dut.clk, bit_clks)
        assert bit(dut.uio_out, pin) == 1, "missing stop bit"
    return v


def even_parity(v):
    return bin(v).count("1") & 1


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_uart_tx_formats(dut):
    """8N1, 7E1 (host-computed parity) and 8N2 from the same firmware."""
    h = await setup(dut)
    for nbits, nstop, clkdiv, data in [(8, 1, 3, b"Hi JS!\x00\xff"),
                                       (8, 1, 0, b"\x55\xaa"),
                                       (7, 2, 2, b"ok")]:
        frame_bits = nbits + (1 if nbits == 7 else 0)            # 7E1 -> 8-bit frames
        await h.load(0, fw("uart_tx.pasm"), cfg_word(width=frame_bits), clkdiv)
        await h.xfer(Host.push(0, [nstop - 1]))
        await h.xfer(Host.enable(0b01))
        words = [c | (even_parity(c) << 7) if nbits == 7 else c for c in data]
        bit_clks = 8 * (clkdiv + 1)

        async def feed():
            await h.push(0, words)
        cocotb.start_soon(feed())
        for exp in words:
            got = await uart_rx_monitor(dut, 0, bit_clks, frame_bits, nstop)
            assert got == exp, f"{nbits}-bit/{nstop}stop: got {got:#x} expected {exp:#x}"
        await h.xfer(Host.enable(0))


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_uart_rx(dut):
    """8N1 receiver with up to +-1 clk/bit (~3%) sender clock error, and 9-bit frames."""
    h = await setup(dut)
    rnd = random.Random(1)
    for frame_bits in (8, 9):
        clkdiv = 3
        bit_clks = 8 * (clkdiv + 1)
        await h.load(0, fw("uart_rx.pasm"), cfg_word(width=frame_bits), clkdiv)
        await h.xfer(Host.push(0, [frame_bits - 1]))
        await h.xfer(Host.enable(0b01))
        await ClockCycles(dut.clk, 50)
        data = [0x55, 0x00, (1 << frame_bits) - 1, 0xA3] + \
               [rnd.randrange(1 << frame_bits) for _ in range(4)]
        got = []
        for chunk in (data[:4], data[4:]):
            for c in chunk:
                frame = [0] + [(c >> i) & 1 for i in range(frame_bits)] + [1]
                jitter = rnd.randrange(-1, 2)
                for b_ in frame:
                    set_ext(dut, 1, b_)
                    await ClockCycles(dut.clk, bit_clks + jitter)
            got += await h.pop_n(0, len(chunk))
        assert got == data, f"{frame_bits}-bit RX got {[hex(x) for x in got]}"
        await h.xfer(Host.enable(0))


# ======================================================================= SPI
class SPISlave:
    """SPI slave model (any mode) on SCK=P2 MOSI=P3 MISO=P4 CS_N=P5."""

    def __init__(self, dut, replies, mode=0):
        self.dut, self.replies, self.received = dut, list(replies), []
        self.cpol, self.cpha = mode >> 1, mode & 1

    async def run(self):
        d = self.dut
        prev_sck, prev_cs = self.cpol, 1
        tx = rx = n = 0
        while True:
            await RisingEdge(d.clk)
            sck = bit(d.uio_out, 2) if bit(d.uio_oe, 2) else self.cpol
            cs = bit(d.uio_out, 5) if bit(d.uio_oe, 5) else 1
            mosi = bit(d.uio_out, 3)
            lead = (sck != self.cpol) and (prev_sck == self.cpol)
            trail = (sck == self.cpol) and (prev_sck != self.cpol)
            if prev_cs and not cs:
                tx = self.replies.pop(0) if self.replies else 0
                rx = n = 0
                if not self.cpha:
                    self._miso((tx >> 7) & 1)
            elif not cs:
                sample, shift = (lead, trail) if not self.cpha else (trail, lead)
                if shift and n < 8 and (self.cpha or n > 0):
                    self._miso((tx >> (7 - n)) & 1)
                if sample:
                    rx = (rx << 1) | mosi
                    n += 1
                    if n == 8:
                        self.received.append(rx)
            prev_sck, prev_cs = sck, cs

    def _miso(self, v):
        set_ext(self.dut, 4, v)


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_spi_all_modes_core1(dut):
    """SPI modes 0..3 on core 1 (pin ownership given to core 1)."""
    h = await setup(dut)
    await h.xfer(Host.own(0b0011_1100))
    for mode in range(4):
        cfg = cfg_word(width=8, out_msb=True, in_msb=True, side_en=True, side_pin=2)
        await h.load(1, fw(f"spi_mode{mode}.pasm"), cfg, 1)
        tx = [0x9F, 0x00, 0x5A, 0xC3]
        rep = [0x11, 0xEF, 0x80, 0x01]
        slave = SPISlave(dut, rep, mode)
        task = cocotb.start_soon(slave.run())
        rec = VCDRecorder(dut, f"spi_mode{mode}",
                          {"clk": pin_out(dut, 2, mode >> 1), "mosi": pin_out(dut, 3, 0),
                           "miso": lambda: bit(dut.ext_in, 4), "cs": pin_out(dut, 5, 1)},
                          {"pd": "spi", "opts": {"cpol": mode >> 1, "cpha": mode & 1}},
                          {"mosi": tx, "miso": rep})
        cocotb.start_soon(rec.run())
        await h.xfer(Host.push(1, tx))
        await h.xfer(Host.enable(0b10))
        got = await h.pop_n(1, 4)
        await ClockCycles(dut.clk, 40)
        rec.stop()
        task.cancel()
        assert slave.received == tx, f"mode {mode}: slave got {slave.received}"
        assert got == rep, f"mode {mode}: master got {[hex(x) for x in got]}"
        await h.xfer(Host.enable(0))
    assert (await h.xstatus()) & 0b11 == 0, "no ownership violations expected"


# ======================================================================= I2C
class I2CEeprom:
    """24C02-style EEPROM on SDA=P6 / SCL=P7 (open-drain bus with pull-ups) that
    stretches SCL after every ACK slot. 7-bit address 0x50."""

    def __init__(self, dut, addr=0x50, stretch=60):
        self.dut, self.addr, self.stretch = dut, addr, stretch
        self.mem, self.ptr = [0xFF] * 256, 0
        self.starts = self.stops = 0

    def _rx(self, idx, v):
        """Byte received from the master; returns True to ACK."""
        if idx == 0:
            if v >> 1 != self.addr:
                return False
            self.read_next = bool(v & 1)
            return True
        if idx == 1:
            self.ptr = v
        else:
            self.mem[self.ptr] = v
            self.ptr = (self.ptr + 1) & 0xFF
        return True

    async def run(self):
        d = self.dut
        psda = pscl = 1
        active, n, val, idx, tx, txbyte, mack, drive, hold, nack = (False, 0, 0, 0, False,
                                                                    0, 1, 0, 0, False)
        self.read_next = False
        while True:
            await RisingEdge(d.clk)
            hold = max(hold - 1, 0)
            d.ext_low.value = (drive << 6) | ((hold > 0) << 7)
            sda, scl = bit(d.uio_in, 6), bit(d.uio_in, 7)
            if scl and pscl and psda and not sda:                   # START / Sr
                self.starts += 1
                active, n, val, idx, tx, drive, nack = True, 0, 0, 0, False, 0, False
            elif scl and pscl and not psda and sda:                 # STOP
                self.stops += 1
                active, drive = False, 0
            elif active and scl and not pscl:                       # SCL rising
                if n < 8:
                    val = (val << 1) | sda
                else:
                    mack = sda
                n += 1
            elif active and not scl and pscl:                       # SCL falling
                if n == 8:                                          # ACK slot starts
                    if tx:
                        drive = 0
                    else:
                        ack = self._rx(idx, val)
                        idx += 1
                        drive, nack = int(ack), not ack
                elif n == 9:                                        # ACK slot ends
                    drive, hold, n, val = 0, self.stretch, 0, 0
                    if nack or (tx and mack):
                        active = False
                    else:
                        if self.read_next:
                            tx, self.read_next = True, False
                        if tx:
                            txbyte = self.mem[self.ptr]
                            self.ptr = (self.ptr + 1) & 0xFF
                            drive = int(not (txbyte >> 7) & 1)
                elif tx and 1 <= n <= 7:
                    drive = int(not (txbyte >> (7 - n)) & 1)
            psda, pscl = sda, scl


def i2c_byte(b, ack=1):
    return 0x200 | (b << 1) | ack


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_i2c_eeprom_stretch_rstart(dut):
    """Write 3 bytes, read them back with a repeated START; slave stretches SCL after
    every ACK; a wrong address is NACKed."""
    h = await setup(dut, od_mask=0xC0)
    cfg = cfg_word(width=9, out_msb=True, in_msb=True, side_en=True, side_od=True, side_pin=7)
    await h.load(0, fw("i2c_master.pasm"), cfg, 4)
    ee = I2CEeprom(dut)
    cocotb.start_soon(ee.run())
    rec = VCDRecorder(dut, "i2c_eeprom", {"scl": pin_bus(dut, 7), "sda": pin_bus(dut, 6)},
                      {"pd": "i2c", "opts": {}},
                      {"data": [0x10, 0xDE, 0xAD, 0x42, 0x10, 0xDE, 0xAD, 0x42],
                       "addr": ["W50", "W50", "R50", "W48"]})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    START, STOP = 0, 1
    # write 0xDE 0xAD 0x42 at 0x10
    await h.push(0, [START, i2c_byte(0xA0), i2c_byte(0x10), i2c_byte(0xDE),
                     i2c_byte(0xAD), i2c_byte(0x42), STOP])
    acks = [w & 1 for w in await h.pop_n(0, 5)]
    assert acks == [0] * 5, f"write ACKs {acks}"
    assert ee.mem[0x10:0x13] == [0xDE, 0xAD, 0x42]
    # random read: set pointer, repeated START, read 3 bytes (ACK, ACK, NACK)
    await h.push(0, [START, i2c_byte(0xA0), i2c_byte(0x10), START, i2c_byte(0xA1),
                     i2c_byte(0xFF, 0), i2c_byte(0xFF, 0), i2c_byte(0xFF, 1), STOP])
    res = await h.pop_n(0, 6)
    assert [w & 1 for w in res[:3]] == [0, 0, 0], f"address/pointer/read-address not ACKed {res}"
    assert [w >> 1 for w in res[3:]] == [0xDE, 0xAD, 0x42], f"read {[hex(w >> 1) for w in res[3:]]}"
    assert [w & 1 for w in res[3:]] == [0, 0, 1], "master ACK, ACK, NACK"
    # wrong address -> NACK
    await h.push(0, [START, i2c_byte(0x90), STOP])
    (w,) = await h.pop_n(0, 1)
    assert w & 1 == 1, "wrong address must be NACKed"
    await ClockCycles(dut.clk, 200)
    rec.stop()
    await ClockCycles(dut.clk, 400)
    assert ee.starts == 4 and ee.stops == 3, (ee.starts, ee.stops)
    assert bit(dut.uio_in, 6) == 1 and bit(dut.uio_in, 7) == 1, "bus must be released when idle"


# ======================================================================= JTAG
class JTAGTap:
    """IEEE 1149.1 TAP with 4-bit IR: IDCODE=0x1 (32-bit), BYPASS=0xF."""
    NEXT = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SDR"), "SDR": ("CDR", "SIR"),
            "CDR": ("SHDR", "E1DR"), "SHDR": ("SHDR", "E1DR"), "E1DR": ("PDR", "UDR"),
            "PDR": ("PDR", "E2DR"), "E2DR": ("SHDR", "UDR"), "UDR": ("RTI", "SDR"),
            "SIR": ("CIR", "TLR"), "CIR": ("SHIR", "E1IR"), "SHIR": ("SHIR", "E1IR"),
            "E1IR": ("PIR", "UIR"), "PIR": ("PIR", "E2IR"), "E2IR": ("SHIR", "UIR"),
            "UIR": ("RTI", "SDR")}

    def __init__(self, dut, idcode=0x1BEEF0D5):
        self.dut, self.idcode = dut, idcode
        self.state, self.ir, self.sr, self.ir_sr, self.tdo = "TLR", 1, 0, 0, 0

    async def run(self):
        d = self.dut
        prev = 0
        while True:
            await RisingEdge(d.clk)
            tck = bit(d.uio_out, 0)
            tms, tdi = bit(d.uio_out, 1), bit(d.uio_out, 2)
            if tck and not prev:                               # rising: shift + move
                st = self.state
                if st == "SHDR":
                    w = 32 if self.ir == 1 else 1
                    self.sr = (self.sr >> 1) | (tdi << (w - 1))
                elif st == "SHIR":
                    self.ir_sr = (self.ir_sr >> 1) | (tdi << 3)
                nxt = self.NEXT[st][tms]
                if nxt == "CDR":
                    self.sr = self.idcode if self.ir == 1 else 0
                elif nxt == "CIR":
                    self.ir_sr = 0b0001
                elif nxt == "UIR":
                    self.ir = self.ir_sr
                elif nxt == "TLR":
                    self.ir = 1
                self.state = nxt
            elif not tck and prev:                             # falling: update TDO
                self.tdo = (self.sr & 1) if self.state == "SHDR" else \
                           (self.ir_sr & 1) if self.state == "SHIR" else 0
                set_ext(d, 3, self.tdo)
            prev = tck


def jtag_words(bits):
    """bits: list of (tms, tdi) -> list of 16-bit words (8 cycles each), padded with TMS=0 idle."""
    bits = list(bits)
    while len(bits) % 8:
        bits.append((0, 0))
    words = []
    for k in range(0, len(bits), 8):
        w = 0
        for j, (tms, tdi) in enumerate(bits[k:k + 8]):
            w |= (tms << (2 * j)) | (tdi << (2 * j + 1))
        words.append(w)
    return words, len(bits)


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_jtag_idcode_bypass(dut):
    h = await setup(dut)
    cfg = cfg_word(width=16, side_en=True, side_pin=0)
    await h.load(0, fw("jtag.pasm"), cfg, 1)
    tap = JTAGTap(dut)
    cocotb.start_soon(tap.run())
    rec = VCDRecorder(dut, "jtag", {"tck": pin_out(dut, 0, 0), "tms": pin_out(dut, 1, 0),
                                    "tdi": pin_out(dut, 2, 0), "tdo": lambda: bit(dut.ext_in, 3)},
                      {"pd": "jtag", "opts": {}}, {"tdo_dr": ["1beef0d5"], "ir": ["f"]})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))

    async def run_bits(bits):
        words, n = jtag_words(bits)
        tdo = []
        for w in words:
            await h.push(0, [w])
        for w in await h.pop_n(0, len(words)):
            tdo += [(w >> (8 + j)) & 1 for j in range(8)]
        return tdo

    # reset -> RTI -> SelectDR -> CaptureDR -> ShiftDR, shift 32, Exit1 -> Update -> RTI
    seq = [(1, 0)] * 5 + [(0, 0), (1, 0), (0, 0), (0, 0)]
    shift_start = len(seq)
    seq += [(0, 0)] * 31 + [(1, 0)] + [(1, 0), (0, 0)]
    tdo = await run_bits(seq)
    idcode = sum(b << i for i, b in enumerate(tdo[shift_start:shift_start + 32]))
    assert idcode == 0x1BEEF0D5, f"IDCODE read {idcode:#010x}"
    # IR scan BYPASS (1111), then DR shift a pattern through the 1-bit bypass register
    seq = [(1, 0), (1, 0), (0, 0), (0, 0)] + [(0, 1)] * 3 + [(1, 1)] + [(1, 0), (0, 0)]
    seq += [(1, 0), (0, 0), (0, 0)]
    s0 = len(seq)
    pat = [1, 0, 1, 1, 0, 0, 1, 0]
    seq += [(0, b) for b in pat[:-1]] + [(1, pat[-1])] + [(1, 0), (0, 0)]
    tdo = await run_bits(seq)
    assert tap.ir == 0xF, f"IR={tap.ir:#x}"
    rec.stop()
    assert tdo[s0 + 1:s0 + 8] == pat[:-1], f"bypass out {tdo[s0:s0 + 8]}"


# ======================================================================= SWD
class SWDTarget:
    """Minimal SW-DP: line reset + DPIDR read (request 0xA5). Target samples on SWCLK
    rising edges and changes its SWDIO output right after a rising edge."""

    def __init__(self, dut, dpidr=0x2BA01477):
        self.dut, self.dpidr = dut, dpidr
        self.ones, self.req, self.out_bits, self.got_request = 0, [], [], None
        self.reset_done = self.idle_seen = False

    async def run(self):
        d = self.dut
        prev = 0
        while True:
            await RisingEdge(d.clk)
            clk = bit(d.uio_out, 4)
            if clk and not prev:
                host_drv = bit(d.uio_oe, 5)
                v = bit(d.uio_out, 5) if host_drv else None
                if self.out_bits:                      # we are driving
                    set_ext(d, 5, self.out_bits.pop(0))
                elif v is not None:
                    set_ext(d, 5, 1)                   # released: pull-up
                    if self.req:
                        self.req.append(v)
                    elif v == 1 and self.reset_done and self.idle_seen:
                        self.req.append(1)             # start bit of a request
                    elif v == 1:
                        self.ones += 1
                        self.reset_done |= self.ones >= 50
                    else:
                        self.ones = 0
                        self.idle_seen = self.reset_done
                    if len(self.req) == 8:
                        req = sum(b << i for i, b in enumerate(self.req))
                        self.got_request, self.req = req, []
                        self.reset_done = self.idle_seen = False
                        if req == 0xA5:
                            data = [(self.dpidr >> i) & 1 for i in range(32)]
                            # ACK=OK (1,0,0) from the first rising edge after the
                            # turnaround cycle, then data and parity (ADIv5 timing)
                            self.out_bits = [1, 0, 0] + data + [sum(data) & 1]
                else:
                    set_ext(d, 5, 1)
            prev = clk


def swd_words(cycles):
    """cycles: list of (drive, value)."""
    cycles = list(cycles)
    while len(cycles) % 8:
        cycles.append((1, 0))
    words = []
    for k in range(0, len(cycles), 8):
        w = 0
        for j, (dr, v) in enumerate(cycles[k:k + 8]):
            w |= (dr << (2 * j)) | (v << (2 * j + 1))
        words.append(w)
    return words


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_swd_dpidr_read(dut):
    h = await setup(dut)
    cfg = cfg_word(width=16, side_en=True, side_pin=4)
    await h.load(0, fw("swd.pasm"), cfg, 1)
    tgt = SWDTarget(dut)
    cocotb.start_soon(tgt.run())
    rec = VCDRecorder(dut, "swd", {"swclk": pin_out(dut, 4, 0), "swdio": pin_bus(dut, 5)},
                      {"pd": "swd", "opts": {}}, {"read": ["0x2ba01477"]})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    req = [(0xA5 >> i) & 1 for i in range(8)]
    cyc = [(1, 1)] * 56 + [(1, 0)] * 8 + [(1, b) for b in req] + [(0, 0)] * (1 + 3 + 33 + 1)
    start = 56 + 8 + 8
    words = swd_words(cyc)
    async def feed():
        await h.push(0, words)
    cocotb.start_soon(feed())
    samples = []
    for w in await h.pop_n(0, len(words), timeout=400):
        samples += [(w >> (8 + j)) & 1 for j in range(8)]
    assert tgt.got_request == 0xA5
    # sample k is taken just before rising edge k, i.e. it sees the bit driven after edge k-1
    ack = samples[start + 1:start + 4]
    data = samples[start + 4:start + 36]
    par = samples[start + 36]
    assert ack == [1, 0, 0], f"ACK {ack}"
    v = sum(b << i for i, b in enumerate(data))
    assert v == 0x2BA01477, f"DPIDR {v:#x}"
    assert par == (sum(data) & 1)
    await ClockCycles(dut.clk, 100)
    rec.stop()


# ======================================================================= PS/2
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_ps2_rx_input_only_pins(dut):
    """PS/2 keyboard frames on input-only pins P8 (CLK) / P9 (DATA) using edge WAIT."""
    h = await setup(dut)
    await h.load(0, fw("ps2_rx.pasm"), cfg_word(width=11), 0)
    h.set_pin(8, 1)
    h.set_pin(9, 1)
    codes = [0x1C, 0xF0, 0x1C, 0x5A]
    rec = VCDRecorder(dut, "ps2", {"clk": lambda: bit(dut.ui_in, 3), "data": lambda: bit(dut.ui_in, 4)},
                      {"pd": "ps2", "opts": {}}, {"data": codes})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    for c in codes:
        bits = [0] + [(c >> i) & 1 for i in range(8)] + [1 - (bin(c).count("1") & 1), 1]
        for b_ in bits:
            h.set_pin(9, b_)
            await ClockCycles(dut.clk, 20)
            h.set_pin(8, 0)                     # device pulls CLK low: host samples
            await ClockCycles(dut.clk, 40)
            h.set_pin(8, 1)
            await ClockCycles(dut.clk, 20)
        await ClockCycles(dut.clk, 100)
    frames = await h.pop_n(0, 4)
    rec.stop()
    for c, f in zip(codes, frames):
        assert f & 1 == 0 and (f >> 10) & 1 == 1, f"framing {f:#x}"
        assert (f >> 1) & 0xFF == c, f"scan code {(f >> 1) & 0xFF:#x} != {c:#x}"
        assert (bin((f >> 1) & 0x1FF).count("1") & 1) == 1, "odd parity"


# ======================================================================= WS2812
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_ws2812(dut):
    h = await setup(dut)
    clkdiv = 7
    await h.load(0, fw("ws2812.pasm"), cfg_word(width=12, out_msb=True), clkdiv)
    pixels = [0xFF0000, 0x00A55A, 0x123456]
    words = []
    for p in pixels:
        words += [p >> 12, p & 0xFFF]
    await h.xfer(Host.push(0, words[:4]))
    await h.xfer(Host.enable(0b01))
    cocotb.start_soon(h.push(0, words[4:]))
    tick_ns = 20 * (clkdiv + 1)
    highs = []
    t, prev = 0, 0
    while len(highs) < 24 * len(pixels):
        await RisingEdge(dut.clk)
        v = bit(dut.uio_out, 0) & bit(dut.uio_oe, 0)
        if v and not prev:
            t = 0
        if v:
            t += 1
        if prev and not v:
            highs.append(t * 20)
        prev = v
    bits = [1 if hns > 550 else 0 for hns in highs]
    for hns, b_ in zip(highs, bits):
        assert (b_ and 650 <= hns <= 950) or (not b_ and 220 <= hns <= 450), f"T_high {hns} ns"
    got = [sum(b_ << (23 - i) for i, b_ in enumerate(bits[k:k + 24])) for k in range(0, len(bits), 24)]
    assert got == pixels, [hex(g) for g in got]
    assert tick_ns == 160


# ======================================================================= replay + capture
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_replay_and_capture_exact_timing(dut):
    """Core 0 replays timed pin events; the trace engine captures them; every captured
    timestamp delta must equal (delay + 6) * (CLKDIV + 1) clock cycles exactly."""
    h = await setup(dut)
    dut.ext_in.value = 0xF0                           # P0..P3 externally low before replay
    clkdiv = 7                                        # host must refill faster than replay drains
    await h.load(0, fw("replay.pasm"), cfg_word(width=16), clkdiv)
    await h.xfer(Host.trace_mask(0x000F))
    await h.xfer(Host.trace_ctl(enable=True, clear=True))
    events = [(0x1, 350), (0x3, 500), (0x2, 320), (0x6, 400), (0xC, 360), (0x8, 450), (0x0, 600)]
    stream = [0x0F] + [w for v, d in events for w in (v, d)]   # pindirs, then (value, delay)*
    await h.xfer(Host.push(0, stream[:4]))            # preload the 4-deep FIFO ...
    await h.xfer(Host.enable(0b01))
    await h.push(0, stream[4:])                       # ... and stay ahead of the replay
    await ClockCycles(dut.clk, (events[-1][1] + 20) * (clkdiv + 1))
    caps = []
    while len(caps) < len(events):
        e = await h.trace_pop()
        if e:
            caps.append(e)
    assert all(t == 0 for t, _, _ in caps), caps
    assert [p & 0xF for _, p, _ in caps] == [v for v, _ in events], caps
    for k in range(1, len(caps)):
        delta = (caps[k][2] - caps[k - 1][2]) & 0xFFFFFF
        exp = (events[k - 1][1] + 6) * (clkdiv + 1)
        assert delta == exp, f"event {k}: delta {delta} != {exp}"
    assert not (await h.xstatus()) & 0x40, "no trace overflow expected"


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_trace_markers_inputs_overflow(dut):
    h = await setup(dut)
    await h.xfer(Host.trace_mask(0x1F00))             # P8..P12 input-only pins
    await h.xfer(Host.trace_ctl(enable=True, clear=True))
    await h.load(0, fw("marker.pasm"), cfg_word(), 0)
    await h.xfer(Host.enable(0b01))
    await ClockCycles(dut.clk, 100)
    h.set_pin(10, 1)
    await ClockCycles(dut.clk, 30)
    h.set_pin(10, 0)
    ents = [await h.trace_pop() for _ in range(4)]
    assert [e[0] for e in ents] == [1, 1, 0, 0], ents
    assert [e[1] & 0xFF for e in ents[:2]] == [0x11, 0x22]
    # marker 1 -> marker 2: trace(1)+setx(1)+21 loop ticks = 23 cycles at CLKDIV 0
    assert ents[1][2] - ents[0][2] == 23, ents
    assert (ents[2][1] >> 10) & 1 == 1 and (ents[3][1] >> 10) & 1 == 0
    ok, t16 = await h.pop(0)
    assert ok and t16 == (ents[1][2] + 1) & 0xFFFF, (t16, ents[1][2])
    # overflow: 12 pin toggles into an 8-deep FIFO
    for k in range(12):
        h.set_pin(11, k & 1 ^ 1)
        await ClockCycles(dut.clk, 6)
    xs = await h.xstatus()
    assert xs & 0x80 and xs & 0x40, f"expected trace not-empty + overflow, xstatus={xs:#x}"
    await h.xfer(Host.trace_ctl(enable=True, clear=True))
    assert not (await h.xstatus()) & 0xC0


# ======================================================================= ownership
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_pin_ownership(dut):
    h = await setup(dut)
    prog = assemble("""
        dir p0 1
        set p0 1
        dir p7 1
        set p7 1
    h:  jmp h
    """)
    for c in (0, 1):
        await h.load(c, prog, cfg_word(), 0)
    await h.xfer(Host.own(0b1000_0000))             # core1 owns P7, core0 owns the rest
    await h.xfer(Host.enable(0b11))
    await ClockCycles(dut.clk, 20)
    assert bit(dut.uio_oe, 0) and bit(dut.uio_oe, 7)
    xs = await h.xstatus()
    assert xs & 0b11 == 0b11, f"both cores drove a pin they don't own: {xs:#x}"
    assert bit(dut.uo_out, 6) == 1, "OWN_ERR pin must be set"
    await h.xfer(Host.enable(0b01))                 # stop core1 ...
    await h.xfer(Host.reset(0b10))                  # ... and clear its pins
    await ClockCycles(dut.clk, 10)
    assert not bit(dut.uio_oe, 7), "P7 owned by core1, core1 in reset -> released"
    await h.xstatus()                               # read-to-clear the history ...
    xs = await h.xstatus()                          # ... now only live violations remain
    assert xs & 0b11 == 0b01, f"core0 still violates P7 ownership: {xs:#x}"


# ======================================================================= concurrency
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_two_cores_concurrently(dut):
    """UART TX on core 0 and SPI mode 0 on core 1 at the same time."""
    h = await setup(dut)
    await h.xfer(Host.own(0b0011_1100))
    await h.load(0, fw("uart_tx.pasm"), cfg_word(width=8), 1)
    await h.load(1, fw("spi_mode0.pasm"),
                 cfg_word(width=8, out_msb=True, in_msb=True, side_en=True, side_pin=2), 2)
    slave = SPISlave(dut, [0x3C, 0x7E])
    cocotb.start_soon(slave.run())
    await h.xfer(Host.push(0, [0, 0x4A]))
    await h.xfer(Host.push(1, [0xDE, 0xAD]))
    mon = cocotb.start_soon(uart_rx_monitor(dut, 0, 16))
    await h.xfer(Host.enable(0b11))
    assert await mon == 0x4A
    assert await h.pop_n(1, 2) == [0x3C, 0x7E]
    assert slave.received == [0xDE, 0xAD]


# ======================================================================= ISA v0.3 demos
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_uart_tx_onchip_parity(dut):
    """8E1: the parity bit is computed on chip with the ALU (host sends plain bytes)."""
    h = await setup(dut)
    await h.load(0, fw("uart_tx_parity.pasm"), cfg_word(width=9), 1)
    data = [0x00, 0x01, 0x7F, 0xA5, 0xFF, 0x3C]
    rec = VCDRecorder(dut, "uart_8e1", {"tx": pin_out(dut, 0, 1)},
                      {"pd": "uart", "opts": {"baudrate": 3125000, "parity": "even"}}, {"tx": data})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    cocotb.start_soon(h.push(0, data))
    for c in data:
        got = await uart_rx_monitor(dut, 0, 16, nbits=9)
        assert got & 0xFF == c, f"data {got & 0xFF:#x} != {c:#x}"
        assert (got >> 8) == even_parity(c), f"parity of {c:#x}"
    await ClockCycles(dut.clk, 40)
    rec.stop()


@cocotb.test(timeout_time=40, timeout_unit="ms")
async def test_uart_autobaud(dut):
    """WAIT-with-timeout measures the bit time of an unknown sender, then receives at it."""
    for bit_clks in (37, 113):
        h = await setup(dut)
        await h.load(0, fw("uart_autobaud.pasm"), cfg_word(width=8), 0)
        await h.xfer(Host.enable(0b01))
        await ClockCycles(dut.clk, 20)
        data = [0xFF, 0x55, 0x00, 0xC3, 0x81]           # 0xFF = calibration byte
        for c in data:
            for b_ in [0] + [(c >> i) & 1 for i in range(8)] + [1, 1]:
                set_ext(dut, 1, b_)
                await ClockCycles(dut.clk, bit_clks)
        words = await h.pop_n(0, 1 + len(data) - 1)
        assert abs(words[0] - bit_clks) <= 2, f"measured {words[0]} for {bit_clks}"
        assert words[1:] == data[1:], f"{bit_clks} clk/bit: got {[hex(w) for w in words[1:]]}"
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 3)


# ---------------------------------------------------------------- 1-Wire
def crc8_maxim(data):
    crc = 0
    for b in data:
        for _ in range(8):
            mix = (crc ^ b) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            b >>= 1
    return crc


class OneWireDevice:
    """DS18B20-like slave on P6 (open drain). Times in 'us' = `us` clock cycles.
    Answers reset with a presence pulse and READ ROM (0x33) with its 64-bit ROM."""

    def __init__(self, dut, us, rom):
        self.dut, self.us, self.rom = dut, us, rom
        self.cmds, self.resets = [], 0

    async def run(self):
        d, us = self.dut, self.us
        prev, t, low_start, master_low = 1, 0, 0, False
        state, bits, tx_bits = "idle", [], []
        drive_until, presence_at, sample_at = -1, None, None
        while True:
            await RisingEdge(d.clk)
            t += 1
            drv = 1 if t < drive_until else 0
            if presence_at is not None and t >= presence_at:
                drive_until, presence_at = t + 120 * us, None
                drv = 1
            d.ext_low.value = drv << 6
            bus = bit(d.uio_in, 6)
            if prev and not bus and not drv and t >= drive_until:     # master pulls low
                low_start, master_low = t, True
                if state == "cmd":
                    sample_at = t + 30 * us
                elif state == "tx" and tx_bits:
                    if tx_bits.pop(0) == 0:
                        drive_until = t + 30 * us
            if not prev and bus:                                       # rising edge
                if master_low and t - low_start >= 300 * us:           # reset pulse ended
                    self.resets += 1
                    presence_at, state, bits = t + 30 * us, "cmd", []
                master_low = False
            if sample_at is not None and t >= sample_at:
                sample_at = None
                bits.append(bus)
                if len(bits) == 8:
                    cmd = sum(b_ << i for i, b_ in enumerate(bits))
                    self.cmds.append(cmd)
                    bits = []
                    if cmd == 0x33:
                        state = "tx"
                        tx_bits = [(byte >> i) & 1 for byte in self.rom for i in range(8)]
            prev = bus


@cocotb.test(timeout_time=60, timeout_unit="ms")
async def test_onewire_read_rom(dut):
    h = await setup(dut, od_mask=0x40)
    clkdiv = 9                                    # 1 'us' tick = 10 clk (5x faster than real)
    await h.load(0, fw("onewire.pasm"), cfg_word(width=8), clkdiv)
    rom = [0x28, 0xAA, 0x31, 0x5C, 0x07, 0x00, 0x00]
    rom.append(crc8_maxim(rom))
    dev = OneWireDevice(dut, clkdiv + 1, rom)
    cocotb.start_soon(dev.run())
    rec = VCDRecorder(dut, "onewire", {"owr": pin_bus(dut, 6)},
                      {"pd": "onewire_link", "stack": "onewire_network", "opts": {}},
                      {"rom": rom, "cmd": [0x33]}, scale=5)   # replayed at real 1-Wire speed
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    await h.push(0, [0])                          # reset
    (pres,) = await h.pop_n(0, 1, timeout=400)
    assert (pres >> 7) & 1 == 0, f"no presence pulse seen ({pres:#x})"
    await h.push(0, [1 | (0x33 << 2)] + [2] * 8)  # READ ROM, then 8 read-byte commands
    got = await h.pop_n(0, 8, timeout=800)
    assert dev.cmds == [0x33], f"device saw {dev.cmds}"
    assert got == rom, f"ROM {[hex(b) for b in got]}"
    assert crc8_maxim(got[:7]) == got[7], "CRC8 mismatch"
    rec.stop()


# ---------------------------------------------------------------- CAN
def can_crc15(bits):
    crc = 0
    for b_ in bits:
        nxt = b_ ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def can_frame_bits(ident, data):
    """Bits from SOF to the end of the CRC field, unstuffed (standard data frame)."""
    b = [0] + [(ident >> (10 - i)) & 1 for i in range(11)] + [0, 0, 0]
    b += [(len(data) >> (3 - i)) & 1 for i in range(4)]
    for byte in data:
        b += [(byte >> (7 - i)) & 1 for i in range(8)]
    crc = can_crc15(b)
    return b + [(crc >> (14 - i)) & 1 for i in range(15)]


def can_stuff(bits):
    out, run, last = [], 0, None
    for b_ in bits:
        out.append(b_)
        run = run + 1 if b_ == last else 1
        last = b_
        if run == 5:
            out.append(1 - b_)
            run, last = 1, 1 - b_
    return out


def can_destuff(bits):
    out, run, last, skip = [], 0, None, False
    for b_ in bits:
        if skip:
            skip, run, last = False, 1, b_
            continue
        out.append(b_)
        run = run + 1 if b_ == last else 1
        last = b_
        if run == 5:
            skip = True
    return out


class CANBus:
    """Wired-AND CAN bus (dominant = 0) shared by PEMU (TXD = P0, RXD = P1),
    an optional competing transmitter and a receiver that ACKs good frames."""

    def __init__(self, dut, bit_clks, competitor=None):
        self.dut, self.bt = dut, bit_clks
        self.comp = can_stuff(can_frame_bits(*competitor)) + [1] if competitor else None
        self.frames, self.comp_lost = [], None

    async def run(self):
        d, bt = self.dut, self.bt
        idle, t, sof_t, bus_prev = 0, 0, None, 1
        rx_bits, ack_slot_bit, comp_bits = [], None, None
        while True:
            await RisingEdge(d.clk)
            t += 1
            pemu = bit(d.uio_out, 0) if bit(d.uio_oe, 0) else 1
            k = (t - sof_t) // bt if sof_t is not None else None
            comp = 1
            if comp_bits is not None and k is not None and k < len(comp_bits) and not self.comp_lost:
                comp = comp_bits[k]
            ack = 0 if (ack_slot_bit is not None and k == ack_slot_bit) else 1
            bus = pemu & comp & ack
            set_ext(d, 1, bus)
            if sof_t is None:
                idle = idle + 1 if bus else 0
                if bus_prev and not bus and idle == 0:
                    sof_t, rx_bits, ack_slot_bit = t - 1, [], None
                    comp_bits = list(self.comp) if self.comp else None
            elif (t - sof_t) % bt == int(bt * 0.7):            # sample point
                if comp_bits is not None and k < len(comp_bits) and comp_bits[k] == 1 \
                        and bus == 0 and self.comp_lost is None and k < 13:
                    self.comp_lost = True                       # competitor lost arbitration
                rx_bits.append(bus)
                ds = can_destuff(rx_bits)
                if ack_slot_bit is None and len(ds) >= 19:
                    dlc = sum(b_ << (3 - i) for i, b_ in enumerate(ds[15:19]))
                    need = 19 + 8 * min(dlc, 8) + 15
                    if len(ds) == need:
                        ident = sum(b_ << (10 - i) for i, b_ in enumerate(ds[1:12]))
                        data = [sum(b_ << (7 - j) for j, b_ in enumerate(ds[19 + 8 * n:27 + 8 * n]))
                                for n in range(min(dlc, 8))]
                        crc_ok = can_crc15(ds[:19 + 8 * len(data)]) == \
                            sum(b_ << (14 - i) for i, b_ in enumerate(ds[-15:]))
                        self.frames.append((ident, data, crc_ok))
                        ack_slot_bit = k + 2               # after the CRC delimiter
                if ack_slot_bit is not None and k >= ack_slot_bit + 9:
                    sof_t, idle = None, 1
            bus_prev = bus


async def can_send(h, bits):
    words = []
    for i in range(0, len(bits), 16):
        chunk = bits[i:i + 16]
        words.append(sum(b_ << j for j, b_ in enumerate(chunk)))
    await h.push(0, [len(bits) - 1] + words)


@cocotb.test(timeout_time=40, timeout_unit="ms")
async def test_can_tx_ack_and_arbitration(dut):
    """CAN 2.0A at 10 ticks/bit: (1) PEMU wins and is ACKed by an independent receiver;
    (2) a competitor with a lower ID wins arbitration, PEMU backs off without corrupting it."""
    clkdiv, bt = 4, 50
    cfg = cfg_word(width=16, jmp_pin=1)
    # (1) alone on the bus
    h = await setup(dut)
    dut.ext_in.value = 0xFF
    await h.load(0, fw("can_tx.pasm"), cfg, clkdiv)
    bus = CANBus(dut, bt)
    cocotb.start_soon(bus.run())
    rec = VCDRecorder(dut, "can", {"can_rx": lambda: bit(dut.ext_in, 1)},
                      {"pd": "can", "opts": {"nominal_bitrate": 1000000, "sample_point": 70}},
                      {"id": [0x123], "data": [0xDE, 0xAD, 0xBE, 0xEF]})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    await ClockCycles(dut.clk, 20 * bt)
    frame = can_stuff(can_frame_bits(0x123, [0xDE, 0xAD, 0xBE, 0xEF])) + [1]
    await can_send(h, frame)
    (res,) = await h.pop_n(0, 1, timeout=600)
    assert bus.frames == [(0x123, [0xDE, 0xAD, 0xBE, 0xEF], True)], bus.frames
    assert (res >> 15) & 1 == 0, f"ACK slot not dominant ({res:#x})"
    assert bit(dut.uo_out, 1) == 0, "FLAG must stay 0 when arbitration is won"
    rec.stop()
    # (2) competitor 0x0F0 < 0x123 starts at the same SOF
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    h = await setup(dut)
    dut.ext_in.value = 0xFF
    await h.load(0, fw("can_tx.pasm"), cfg, clkdiv)
    bus = CANBus(dut, bt, competitor=(0x0F0, [0x11, 0x22]))
    cocotb.start_soon(bus.run())
    await h.xfer(Host.enable(0b01))
    await ClockCycles(dut.clk, 20 * bt)
    await can_send(h, frame)
    (left,) = await h.pop_n(0, 1, timeout=600)
    await ClockCycles(dut.clk, 60 * bt)
    assert bit(dut.uo_out, 1) == 1, "FLAG must report the lost arbitration"
    assert 0 < left < len(frame), f"bits left {left}"
    assert bus.comp_lost is None, "the higher-priority competitor must not lose"
    assert bus.frames == [(0x0F0, [0x11, 0x22], True)], f"bus saw {bus.frames}"


# ======================================================================= flexibility trial
# Protocols drawn at random AFTER the hardware freeze (trial/RULES.md, trial/DRAW.md).
# Firmware only: src/ is identical to tag hw-v0.3-freeze.

# ---------------------------------------------------------------- HD44780 (4-bit)
class HD44780:
    """Character-LCD controller model on the write-only bus RS=P0, E=P1, D4..D7=P2..P5.
    Powers up in 8-bit mode; enforces E pulse width, data stable while E is high,
    and the busy time of every instruction (37 us, 41 us for a data write, 1.52 ms for
    clear/home). `us` = clock cycles per microsecond."""

    def __init__(self, dut, us):
        self.dut, self.us = dut, us
        self.mode8, self.half, self.ac, self.inc = True, None, 0, 1
        self.ddram = [0x20] * 0x68
        self.func, self.disp, self.errors, self.instr = None, None, [], []
        self.nibbles = []

    def _exec(self, rs, b, t):
        if t < self.busy_until:
            self.errors.append(f"instr {b:#04x} at t={t} while busy until {self.busy_until}")
        self.instr.append((rs, b))
        busy = 37
        if rs:
            self.ddram[self.ac] = b
            self.ac = (self.ac + self.inc) & 0x7F
            busy = 41
        elif b == 0x01:
            self.ddram, self.ac, self.inc, busy = [0x20] * 0x68, 0, 1, 1520
        elif b & 0xFE == 0x02:
            self.ac, busy = 0, 1520
        elif b & 0x80:
            self.ac = b & 0x7F
        elif b & 0x20:
            self.func = b
            self.mode8 = bool(b & 0x10)
            self.half = None
        elif b & 0x08:
            self.disp = b
        elif b & 0x04:
            self.inc = 1 if b & 0x02 else -1
        self.busy_until = t + busy * self.us

    async def run(self):
        d, t, e_prev, rise, snap = self.dut, 0, 0, None, None
        self.busy_until, last_rise = 0, -10 ** 9
        while True:
            await RisingEdge(d.clk)
            t += 1
            v, oe = int(d.uio_out.value), int(d.uio_oe.value)
            e = (v >> 1) & 1 if oe & 2 else 0
            rs, nib = v & 1, (v >> 2) & 0xF
            if e and not e_prev:
                if t - last_rise < self.us:                       # tcycE >= 1000 ns
                    self.errors.append(f"E cycle {t - last_rise} clk at t={t}")
                rise, last_rise, snap = t, t, (rs, nib)
                if self.half is None and t < self.busy_until:
                    self.errors.append(f"E rise at t={t} while busy until {self.busy_until}")
            if e and (rs, nib) != snap:
                self.errors.append(f"RS/D changed while E high at t={t}")
            if e_prev and not e:
                if (t - rise) * 20 < 450:                            # PWEH >= 450 ns
                    self.errors.append(f"E high only {(t - rise) * 20} ns")
                self.nibbles.append((rs << 4) | nib)
                if self.mode8:
                    self._exec(rs, nib << 4, t)                      # D3..D0 not wired
                elif self.half is None:
                    self.half = (rs, nib)
                else:
                    if self.half[0] != rs:
                        self.errors.append("RS changed between nibbles")
                    hrs, hn = self.half
                    self.half = None
                    self._exec(rs, (hn << 4) | nib, t)
            e_prev = e


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_trial_hd44780_4bit(dut):
    """[trial] 4-bit HD44780 write: init from 8-bit mode, function set, clear, two lines of text."""
    h = await setup(dut)
    us = 50                                       # CLKDIV 49: 1 tick = 1 us at 50 MHz
    await h.load(0, fw("trial/hd44780_4bit.pasm"), cfg_word(width=10, out_msb=True), us - 1)
    lcd = HD44780(dut, us)
    cocotb.start_soon(lcd.run())
    sig = {"e": pin_out(dut, 1, 0), "rs": pin_out(dut, 0, 0)}
    for i in range(4):
        sig[f"d{4 + i}"] = pin_out(dut, 2 + i, 0)
    cmds = [0x033, 0x032, 0x028, 0x00C, 0x201, 0x006]
    text1, text2 = b"PEMU", b"trial"
    words = cmds + [0x100 | c for c in text1] + [0x0C0] + [0x100 | c for c in text2]
    nib = []
    for w in words:
        rs = (w >> 8) & 1
        nib += [(rs << 4) | ((w >> 4) & 0xF), (rs << 4) | (w & 0xF)]
    rec = VCDRecorder(dut, "hd44780", sig, {"pd": "parallel", "opts": {}}, {"nibbles": nib})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    await h.push(0, words)
    while len(lcd.instr) < len(words) + 2:        # 0x33 / 0x32 arrive as 4 instructions
        await ClockCycles(dut.clk, 1000)
    await ClockCycles(dut.clk, 60 * us)
    rec.stop()
    assert not lcd.errors, lcd.errors[:5]
    assert not lcd.mode8 and lcd.func == 0x28, f"function set {lcd.func}"
    assert lcd.disp == 0x0C, "display on, cursor off"
    assert bytes(lcd.ddram[0:4]) == text1, bytes(lcd.ddram[0:8])
    assert bytes(lcd.ddram[0x40:0x45]) == text2, bytes(lcd.ddram[0x40:0x48])
    assert lcd.nibbles == nib


# ---------------------------------------------------------------- LIN 2.x master
def lin_pid(ident):
    b = [(ident >> i) & 1 for i in range(6)]
    p0 = b[0] ^ b[1] ^ b[2] ^ b[4]
    p1 = 1 ^ b[1] ^ b[3] ^ b[4] ^ b[5]
    return ident | (p0 << 6) | (p1 << 7)


def lin_checksum(data):                           # enhanced (LIN 2.x): PID + data
    s = 0
    for b_ in data:
        s += b_
        if s > 255:
            s -= 255
    return (~s) & 0xFF


def lin_decode(samples, bt):
    """Independent LIN receiver over a list of line levels (one per clk)."""
    frames, i, n = [], 0, len(samples)
    while i < n:
        while i < n and samples[i]:
            i += 1
        if i >= n:
            break
        j = i
        while j < n and not samples[j]:
            j += 1
        low = j - i
        if low < 11 * bt:                         # not a break: stray edge
            frames.append(("error", f"low {low / bt:.2f} bits at {i}"))
            i = j
            continue
        k = j
        while k < n and samples[k]:
            k += 1
        frame = {"break_bits": low / bt, "delim_bits": (k - j) / bt, "bytes": []}
        i = k
        while i < n:                              # bytes until > 4 bit times of idle
            if samples[i]:
                idle = 0
                while i < n and samples[i] and idle <= 4 * bt:
                    i += 1
                    idle += 1
                if idle > 4 * bt or i >= n:
                    break
            st = i
            low = 0
            while st + low < n and not samples[st + low]:
                low += 1
            if low >= 11 * bt:                    # next frame's break
                break
            bits = [samples[st + bt // 2 + m * bt] for m in range(10)]
            if bits[0] != 0 or bits[9] != 1:
                frame["bytes"].append(None)
            else:
                frame["bytes"].append(sum(b_ << m for m, b_ in enumerate(bits[1:9])))
            i = st + 9 * bt + bt // 2
        frames.append(frame)
    return frames


@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_trial_lin_master(dut):
    """[trial] LIN 2.x master frames: break >= 13 bits, sync, protected ID, data,
    enhanced checksum computed on chip."""
    h = await setup(dut)
    clkdiv = 1
    bt = 16 * (clkdiv + 1)
    await h.load(0, fw("trial/lin_master.pasm"), cfg_word(width=8), clkdiv)
    frames = [(0x10, [0x55, 0xAA]), (0x22, [0x01, 0x02, 0x04, 0x08, 0x80, 0xFF, 0xFE, 0x7F]),
              (0x3B, [0xC3])]
    expect = []
    for ident, data in frames:
        pid = lin_pid(ident)
        expect.append([0x55, pid] + data + [lin_checksum([pid] + data)])
    samples = []

    async def tap():
        while True:
            await RisingEdge(dut.clk)
            samples.append(pin_out(dut, 0, 1)())
    cocotb.start_soon(tap())
    rec = VCDRecorder(dut, "lin", {"tx": pin_out(dut, 0, 1)},
                      {"pd": "lin", "opts": {"baudrate": 19531}},
                      {"frames": expect}, scale=80)     # 32 clk/bit replayed at 19531 baud
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    for ident, data in frames:
        await h.push(0, [lin_pid(ident)] + data[:-1] + [data[-1] | 0x100])
    await ClockCycles(dut.clk, 40 * 12 * bt)
    rec.stop()
    got = lin_decode(samples, bt)
    assert len(got) == len(frames), got
    for g, e in zip(got, expect):
        assert 13 <= g["break_bits"] < 14, f"break {g['break_bits']} bits"
        assert g["delim_bits"] >= 1, f"delimiter {g['delim_bits']} bits"
        assert g["bytes"] == e, f"frame {[hex(b_) if b_ is not None else None for b_ in g['bytes']]}"


# ---------------------------------------------------------------- biphase-mark
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_trial_biphase_mark(dut):
    """[trial] Biphase-mark: a transition at every cell boundary, one more in mid-cell
    for a 1; checked to the exact clock cycle while the host streams words in."""
    h = await setup(dut)
    clkdiv = 1
    cell = 24 * (clkdiv + 1)
    await h.load(0, fw("trial/biphase_mark.pasm"), cfg_word(width=16), clkdiv)
    rnd = random.Random(7)
    words = [0x0000, 0xFFFF, 0xA5C3] + [rnd.getrandbits(16) for _ in range(5)]
    bits = [(w >> i) & 1 for w in words for i in range(16)]
    edges = []

    async def tap():
        t, prev = 0, None
        while True:
            await RisingEdge(dut.clk)
            t += 1
            v = pin_out(dut, 0, 0)()
            if prev is not None and v != prev:
                edges.append(t)
            prev = v
    cocotb.start_soon(tap())
    await h.xfer(Host.enable(0b01))
    await h.push(0, words)
    await ClockCycles(dut.clk, cell * (len(bits) + 20))
    t0 = edges[0]
    want = []
    for k, b_ in enumerate(bits):
        want.append(t0 + k * cell)
        if b_:
            want.append(t0 + k * cell + cell // 2)
    # after the last cell the core blocks on PULL and the line holds: no further edge
    assert edges[:len(want)] == want, next(
        (f"edge {i}: {g} vs {w}" for i, (g, w) in enumerate(zip(edges, want)) if g != w),
        f"{len(edges)} edges, want {len(want)}")
    assert len(edges) == len(want), f"{len(edges)} edges, want {len(want)}"


# ---------------------------------------------------------------- quadrature counter
@cocotb.test(timeout_time=40, timeout_unit="ms")
async def test_trial_quadrature_counter(dut):
    """[trial] x4 quadrature decoding of a random walk (with reversals and wrap through 0)
    while the host reads the count concurrently."""
    h = await setup(dut)
    await h.load(0, fw("trial/quadrature.pasm"), cfg_word(), 0)
    gray = [0b00, 0b01, 0b11, 0b10]               # A = bit0 leads B = bit1 when counting up
    dut.ext_in.value = 0xFC
    rec = VCDRecorder(dut, "quadrature", {"a": lambda: bit(dut.uio_in, 0),
                                          "b": lambda: bit(dut.uio_in, 1)},
                      {"pd": "graycode", "opts": {}}, {})
    cocotb.start_soon(rec.run())
    await h.xfer(Host.enable(0b01))
    await ClockCycles(dut.clk, 50)
    rnd = random.Random(11)
    st = {"pos": 0, "hist": [0], "run": True}

    async def walker():
        direction = -1                            # go negative first: checks 16-bit wrap
        for n in range(600):
            if rnd.random() < 0.08:
                direction = -direction
            st["pos"] += direction
            g = gray[st["pos"] % 4]               # one write: both bits change atomically
            dut.ext_in.value = (int(dut.ext_in.value) & ~3) | g
            st["hist"].append(st["pos"])
            await ClockCycles(dut.clk, rnd.randint(60, 140))
        st["run"] = False
    cocotb.start_soon(walker())
    reads = 0
    while st["run"]:
        lo = len(st["hist"]) - 1
        await h.push(0, [1])
        (cnt,) = await h.pop_n(0, 1)
        window = st["hist"][max(lo - 1, 0):]      # count may lag the pins by one step
        assert any(cnt == p & 0xFFFF for p in window), \
            f"read {cnt:#06x}, encoder was at {[p & 0xFFFF for p in window]}"
        reads += 1
    await ClockCycles(dut.clk, 100)
    await h.push(0, [1])
    (cnt,) = await h.pop_n(0, 1)
    rec.expect = {"counts": st["hist"]}
    rec.stop()
    assert cnt == st["pos"] & 0xFFFF, f"final {cnt:#06x} vs {st['pos']}"
    assert min(st["hist"]) < 0, "walk should have crossed zero"
    dut._log.info(f"final position {st['pos']}, {reads} concurrent reads")
