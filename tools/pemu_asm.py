#!/usr/bin/env python3
"""
PEMU assembler + host-protocol helpers (ISA v0.3).

Usage:
    python3 pemu_asm.py prog.pasm            # prints address: hex word
    python3 pemu_asm.py -o prog.hex prog.pasm
    from pemu_asm import assemble, cfg_word, Host

Syntax (one instruction per line, ';' comments, 'label:' labels):
    .side_set                 bit 11 = side value, 3-bit delay
    .define NAME value        textual constant (e.g. .define TX p0)
    jmp [cond] <label|addr>   cond: !x  x--  !y  y--  x!=y  pin  !osre
    wait 0|1 pN               level wait
    wait rise|fall pN         edge wait (since the previous tick)
    wait ... timeout          (suffix) give up when Y reaches 0; Y counts down while waiting
    add | sub | xor | and | or        X = X op Y
    shl | shr                         X = X << 1 / X >> 1
    parity                            X = XOR of all bits of X (0/1)
    buscmp                            X = pin(CFG.jmp_pin) XOR last bit shifted out by OUT
    incx                              X = X + 1
    set  pN 0|1               output value          (pN: p0..p7 drivable)
    dir  pN 0|1               output enable
    out  pN [od|dir]          1 bit OSR -> pin value / open-drain / direction
    out  null                 shift 1 bit out of OSR and discard it
    in   pN                   pin -> ISR            (pN: p0..p15)
    pull [noblock]            OSR <- TX FIFO
    push [noblock]            RX FIFO <- ISR
    mov  dst, src             dst: x y osr isr pins pindirs
                              src: x y osr isr null pins time ~x
    setx imm8 | sety imm8 | setxh imm8
    flag 0|1
    trace imm8                timestamped marker into the trace FIFO
    nop
  Suffixes (in this order):  side 0|1   [delay]
"""
import re
import sys

IMEM_DEPTH = 64
OPS = {"jmp": 0x0, "wait": 0x1, "set": 0x2, "dir": 0x2, "out": 0x3, "in": 0x4,
       "pull": 0x5, "push": 0x6, "mov": 0x7, "nop": 0xF, "setx": 0x8, "sety": 0x9,
       "setxh": 0xA, "flag": 0xB, "trace": 0xD,
       "add": 0xE, "sub": 0xE, "xor": 0xE, "and": 0xE, "or": 0xE, "shl": 0xE, "shr": 0xE,
       "parity": 0xE, "buscmp": 0xE, "incx": 0xE}
ALU = {"add": 0, "sub": 1, "xor": 2, "and": 3, "or": 4, "shl": 5, "shr": 6, "parity": 7,
       "buscmp": 8, "incx": 9}
CONDS = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7}
MOV_DST = {"x": 0, "y": 1, "osr": 2, "isr": 3, "pins": 5, "pindirs": 6}
MOV_SRC = {"x": 0, "y": 1, "osr": 2, "isr": 3, "null": 4, "pins": 5, "time": 6, "~x": 7}


class AsmError(ValueError):
    pass


def _pin(tok, drivable=False):
    m = re.fullmatch(r"p?(\d+)", tok.lower())
    if not m or int(m.group(1)) > 15:
        raise AsmError(f"bad pin '{tok}'")
    p = int(m.group(1))
    if drivable and p > 7:
        raise AsmError(f"pin '{tok}' is input-only (only p0..p7 can be driven)")
    return p


def _num(tok):
    return int(tok, 0)


def assemble(src: str, imem_depth: int = IMEM_DEPTH):
    lines, labels, defines, side_en = [], {}, {}, False
    for n, raw in enumerate(src.splitlines(), 1):
        line = raw.split(";")[0].strip()
        if not line:
            continue
        if line == ".side_set":
            side_en = True
            continue
        if line.startswith(".define"):
            _, k, v = line.split(None, 2)
            defines[k] = v.strip()
            continue
        while re.match(r"^[A-Za-z_]\w*:", line):
            lab, line = line.split(":", 1)
            labels[lab.strip()] = len(lines)
            line = line.strip()
        if line:
            for k, v in defines.items():
                line = re.sub(rf"\b{re.escape(k)}\b", v, line)
            lines.append((line, raw, n))
    if len(lines) > imem_depth:
        raise AsmError(f"program has {len(lines)} instructions, max {imem_depth}")

    words = []
    for line, raw, n in lines:
        try:
            words.append(_encode(line, labels, side_en))
        except (AsmError, KeyError, IndexError, ValueError) as e:
            raise AsmError(f"line {n}: {raw.strip()!r}: {e}") from None
    return words


def _encode(line, labels, side_en):
    delay, side = 0, None
    m = re.search(r"\[(\d+)\]\s*$", line)
    if m:
        delay, line = int(m.group(1)), line[: m.start()].strip()
    m = re.search(r"\bside\s+([01])\s*$", line)
    if m:
        side, line = int(m.group(1)), line[: m.start()].strip()
    toks = line.replace(",", " ").split()
    mn, a = toks[0].lower(), [t.lower() for t in toks[1:]]
    op, arg = OPS[mn], 0
    if mn == "jmp":
        cond = a[0] if len(a) == 2 else ""
        tgt = a[-1]
        addr = labels[tgt] if tgt in labels else _num(tgt)
        c = CONDS[cond]
        op = 0x0 if c < 4 else 0xC
        arg = ((c & 3) << 6) | (addr & 0x3F)
    elif mn == "wait":
        tmo = "timeout" in a
        a = [t for t in a if t != "timeout"]
        if a[0] in ("rise", "fall"):
            arg = (1 << 5) | ((a[0] == "rise") << 4) | _pin(a[1])
        else:
            arg = (int(a[0]) << 4) | _pin(a[1])
        arg |= tmo << 6
    elif mn in ("set", "dir"):
        arg = ((mn == "dir") << 5) | (int(a[1]) << 4) | _pin(a[0], True)
    elif mn == "out":
        mode = a[1] if len(a) > 1 else ""
        if mode not in ("", "od", "dir"):
            raise AsmError(f"bad out mode '{mode}'")
        tgt = 15 if a[0] == "null" else _pin(a[0], True)   # 'out null' discards a bit
        arg = ((mode == "dir") << 5) | ((mode == "od") << 4) | tgt
    elif mn == "in":
        arg = _pin(a[0])
    elif mn in ("pull", "push"):
        arg = 0 if "noblock" in a else 1
    elif mn == "mov":
        arg = (MOV_DST[a[0]] << 4) | MOV_SRC[a[1]]
    elif mn in ("setx", "sety", "setxh", "trace"):
        v = _num(a[0])
        if not 0 <= v <= 255:
            raise AsmError("immediate out of range 0..255")
        arg = v
    elif mn in ALU:
        if a:
            raise AsmError(f"'{mn}' takes no operands (it computes X = X {mn} Y)")
        arg = ALU[mn] << 4
    elif mn == "flag":
        arg = int(a[0]) & 1
    if side_en:
        if delay > 7:
            raise AsmError("delay > 7 with .side_set")
        mid = ((side or 0) << 3) | delay
    else:
        if side is not None:
            raise AsmError("'side' used without .side_set")
        if delay > 15:
            raise AsmError("delay > 15")
        mid = delay
    return (op << 12) | (mid << 8) | arg


def cfg_word(width=8, out_msb=False, in_msb=False, jmp_pin=0,
             side_en=False, side_od=False, side_pin=0):
    return ((side_en << 15) | (side_od << 14) | ((side_pin & 7) << 11) |
            ((jmp_pin & 15) << 7) | (out_msb << 6) | (in_msb << 5) | (width & 0x1F))


class Host:
    """SPI byte strings for the PEMU host port. One command per CS_N-low
    transaction; the first MISO byte is always STATUS."""

    @staticmethod
    def write_imem(core, words, addr=0):
        b = [0x10 | core, addr]
        for w in words:
            b += [(w >> 8) & 0xFF, w & 0xFF]
        return bytes(b)

    @staticmethod
    def write_cfg(core, idx, value):          # idx 0 = CLKDIV, 1 = CFG
        return bytes([0x20 | core, idx, (value >> 8) & 0xFF, value & 0xFF])

    @staticmethod
    def push(core, words):
        b = [0x30 | core]
        for w in words:
            b += [(w >> 8) & 0xFF, w & 0xFF]
        return bytes(b)

    @staticmethod
    def pop(core):
        return bytes([0x40 | core, 0, 0, 0])

    @staticmethod
    def parse_pop(miso):                      # -> (valid, word)
        return bool(miso[1] & 1), (miso[2] << 8) | miso[3]

    @staticmethod
    def enable(mask):
        return bytes([0x50, mask])

    @staticmethod
    def reset(mask):
        return bytes([0x51, mask])

    @staticmethod
    def own(mask):                            # bit i = 1 -> core 1 owns Pi
        return bytes([0x52, mask])

    @staticmethod
    def trace_mask(mask):
        return bytes([0x53, (mask >> 8) & 0xFF, mask & 0xFF])

    @staticmethod
    def trace_ctl(enable=True, clear=False):
        return bytes([0x54, (clear << 1) | enable])

    @staticmethod
    def xstatus():
        return bytes([0x60, 0])

    @staticmethod
    def trace_pop():
        return bytes([0x61, 0, 0, 0, 0, 0, 0])

    @staticmethod
    def parse_trace(miso):                    # -> None | (type, payload, ts)
        if not miso[1] & 1:
            return None
        e = int.from_bytes(miso[2:7], "big")
        return (e >> 38) & 3, (e >> 24) & 0x3FFF, e & 0xFFFFFF


if __name__ == "__main__":
    args = sys.argv[1:]
    out = None
    if args[:1] == ["-o"]:
        out, args = args[1], args[2:]
    ws = assemble(open(args[0]).read())
    text = "\n".join(f"{w:04x}" for w in ws)
    if out:
        open(out, "w").write(text + "\n")
    else:
        for i, w in enumerate(ws):
            print(f"{i:02d}: {w:04x}")
