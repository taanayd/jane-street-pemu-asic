#!/usr/bin/env python3
"""
Independent cross-check: decode the pin waveforms recorded by the cocotb tests
(test/vcd/*.vcd) with sigrok's protocol decoders (libsigrokdecode), which share no code
with PEMU's firmware, test models or golden model, and compare against what each test
expected. Run `cd test && make` first.      python3 verif/sigrok/run_sigrok.py
"""
import glob, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
VCD = os.path.join(HERE, "..", "..", "test", "vcd")


def sr(vcd, pd, ann=None):
    cmd = ["sigrok-cli", "-I", "vcd", "-i", vcd, "-P", pd]
    if ann:
        cmd += ["-A", ann]
    return subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()


def vals(lines):
    return [l.split(": ", 1)[1] for l in lines if ": " in l]


def check(name, e):
    v = os.path.join(VCD, name + ".vcd")
    dec, exp = e["decoder"], e["expect"]
    pd, o = dec["pd"], dec.get("opts", {})
    if pd == "uart":
        p = f"uart:rx=tx:baudrate={o['baudrate']}:parity={o.get('parity', 'none')}"
        got = [int(x, 16) for x in vals(sr(v, p, "uart=rx-data"))]
        warn = [l for l in sr(v, p) if re.search(r"error", l, re.I)]
        return got == exp["tx"] and not warn, f"bytes {[hex(g) for g in got]}, errors {len(warn)}"
    if pd == "spi":
        p = f"spi:clk=clk:mosi=mosi:miso=miso:cs=cs:cpol={o['cpol']}:cpha={o['cpha']}"
        mosi = [int(x, 16) for x in vals(sr(v, p, "spi=mosi-data"))]
        miso = [int(x, 16) for x in vals(sr(v, p, "spi=miso-data"))]
        return mosi == exp["mosi"] and miso == exp["miso"], \
            f"MOSI {[hex(x) for x in mosi]} MISO {[hex(x) for x in miso]}"
    if pd == "i2c":
        out = vals(sr(v, "i2c:scl=scl:sda=sda", "i2c=address-read:address-write:data-read:data-write"))
        data = [int(x.split(": ")[1], 16) for x in out if x.startswith("Data")]
        addr = [("R" if "read" in x else "W") + x.split(": ")[1] for x in out if x.startswith("Address")]
        return data == exp["data"] and addr == exp["addr"], f"addr {addr} data {[hex(d) for d in data]}"
    if pd == "jtag":
        out = vals(sr(v, "jtag:tdi=tdi:tdo=tdo:tck=tck:tms=tms", "jtag=bitstring-tdo:bitstring-tdi"))
        dr_tdo = [re.search(r"\(0x([0-9a-f]+)\)", x).group(1) for x in out if x.startswith("DR TDO")]
        ir_tdi = [re.search(r"\(0x([0-9a-f]+)\)", x).group(1) for x in out if x.startswith("IR TDI")]
        return exp["tdo_dr"][0] in dr_tdo and ir_tdi == exp["ir"], f"DR TDO {dr_tdo} IR TDI {ir_tdi}"
    if pd == "swd":
        out = vals(sr(v, "swd:swclk=swclk:swdio=swdio", "swd=read:ack:data"))
        return "OK" in out and exp["read"][0] in out, f"{out}"
    if pd == "ps2":
        out = vals(sr(v, "ps2:clk=clk:data=data", "ps2=word"))
        # libsigrokdecode 0.5.x's ps2 decoder appends a 12th edge before it emits a frame
        # (pd.py: `if self.bitcount < 11` after appending), so only the first frame of a
        # back-to-back burst is aligned. Check that one and report the rest as info.
        first = int(out[0].split(": ")[1], 16) if out else None
        return first == exp["data"][0], f"first frame {first and hex(first)} (decoder off-by-one, see source)"
    if pd == "onewire_link":
        out = [l for l in sr(v, "onewire_link:owr=owr,onewire_network") if l.startswith("onewire_network")]
        rom = next((int(re.search(r"0x([0-9a-f]+)", l).group(1), 16) for l in out if "ROM: 0x" in l), None)
        want = sum(b << (8 * i) for i, b in enumerate(exp["rom"]))
        cmd_ok = any("0x33" in l for l in out)
        pres = any("presence: true" in l for l in out)
        return rom == want and cmd_ok and pres, f"presence {pres}, READ ROM {cmd_ok}, ROM {rom and hex(rom)}"
    if pd == "can":
        p = f"can:can_rx=can_rx:nominal_bitrate={o['nominal_bitrate']}:sample_point={o['sample_point']}"
        out = vals(sr(v, p, "can=id:data:ack-slot:warnings"))
        ident = [int(re.search(r"\(0x([0-9a-f]+)\)", x).group(1), 16) for x in out if x.startswith("Identifier")]
        data = [int(x.split(": ")[1], 16) for x in out if x.startswith("Data byte")]
        warn = [x for x in out if not re.match(r"(Identifier|Data byte|ACK slot)", x)]
        return ident == exp["id"] and data == exp["data"] and "ACK slot: ACK" in out and not warn, \
            f"id {[hex(i) for i in ident]} data {[hex(d) for d in data]} warnings {warn}"
    if pd == "parallel":                          # HD44780: latch RS + D7..D4 on E falling
        p = "parallel:clk=e:d0=d4:d1=d5:d2=d6:d3=d7:d4=rs:clock_edge=falling"
        got = [int(x, 16) for x in vals(sr(v, p, "parallel=items"))]
        # libsigrokdecode's parallel PD closes an item at the next clock edge, so the last
        # latched nibble is never emitted; compare everything before it.
        want = exp["nibbles"][:-1]
        return got == want, f"{len(got)}+1 nibbles latched on E (RS, D7..D4), " \
            f"{'match' if got == want else 'MISMATCH'}"
    if pd == "lin":
        out = [x for x in sr(v, f"uart:rx=tx:baudrate={o['baudrate']},lin") if x.startswith("lin")]
        frames, cur = [], None
        for l in out:
            t = l.split(": ", 1)[1]
            if t.startswith("Break"):
                cur = []
                frames.append(cur)
            elif t.startswith("Sync"):
                cur.append(0x55)
            elif t.startswith("ID:"):
                ident = int(t.split()[1], 16)
                par = int(t.split()[3])
                cur.append(ident | (par << 6) if "(ok)" in t else None)
            elif t.startswith("Data:") or t.startswith("Checksum:"):
                cur.append(int(t.split()[1], 16))
        err = [l for l in out if re.search(r"error|invalid|wrong", l, re.I)]
        return frames == exp["frames"] and not err, \
            f"{len(frames)} frames, PID parity ok, checksums {'match' if frames == exp['frames'] else 'DIFFER'}"
    if pd == "graycode":                          # quadrature: decode the encoder itself
        got = [int(x) for x in vals(sr(v, "graycode:d0=a:d1=b", "graycode=count"))]
        # the decoder emits a count when it changes, so the final value is never printed
        want = exp["counts"][:-1]
        return got == want, f"{len(got)} positions tracked by sigrok, " \
            f"{'agree' if got == want else 'DISAGREE'} with the test's reference"
    return None, "no checker"


def main():
    files = sorted(glob.glob(os.path.join(VCD, "*.expect.json")))
    if not files:
        sys.exit("no recordings: run the cocotb tests first")
    ver = subprocess.run(["sigrok-cli", "--version"], capture_output=True, text=True).stdout.split("\n")[0]
    print(f"{ver}\n")
    bad = 0
    for f in files:
        name = os.path.basename(f)[:-len(".expect.json")]
        ok, msg = check(name, json.load(open(f)))
        print(f"{'PASS' if ok else 'FAIL'}  {name:12s} {msg}")
        bad += not ok
    print(f"\n{len(files) - bad}/{len(files)} recordings decoded by sigrok as expected")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
