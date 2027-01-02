"""Decode Z80 instruction fields and emit flat, byte-addressed instruction effects."""

from dataclasses import dataclass

from deity_informant_ir import Instruction, Op, Opcode as O, Provider, Site, Value
from deity_informant_ir.provider import Truncated, const, part

from . import _alu as alu
from ._ed import extended
from ._ir import (
    A,
    AF,
    AF2,
    B,
    BC,
    BC2,
    CONTROL,
    DE,
    DE2,
    F,
    HL,
    HL2,
    IFF1,
    IFF2,
    IX,
    IY,
    PAIRS,
    REG,
    SP,
    Builder,
)

__all__ = ["CONTROL", "PAIRS", "Z80"]


@dataclass(frozen=True, slots=True)
class _Fields:
    code: int
    pair: Value
    address: Value
    operand: Value | None

    @property
    def y(self):
        return (self.code >> 3) & 7

    @property
    def z(self):
        return self.code & 7

    def word(self, last=SP):
        return (BC, DE, self.pair, last)[self.y >> 1]

    def reg(self, number):
        if number in (4, 5) and self.address == self.pair:
            return part(self.pair, 5 - number)
        return REG[number]

    def read(self, b, number):
        return b.load(self.address) if number == 6 else self.reg(number)

    def write(self, b, number, value):
        if number == 6:
            b.bus("write", self.address, value)
        else:
            b.move(self.reg(number), value)


def _indexed(code):
    if code < 0x40:
        return code in (0x34, 0x35, 0x36)
    if code < 0x80:
        return code != 0x76 and (code & 7 == 6 or code >> 3 == 14)
    return code < 0xC0 and code & 7 == 6


def _size(code, prefix):
    if prefix == 0xCB:
        return 0
    if prefix == 0xED:
        return 2 if code & 0xC7 == 0x43 else 0
    if code < 0x40:
        if code & 0xCF == 1 or code in (0x22, 0x2A, 0x32, 0x3A):
            return 2
        return int(code & 7 == 6 or (code >= 0x10 and code & 7 == 0))
    if code & 0xC7 in (0xC2, 0xC4) or code in (0xC3, 0xCD):
        return 2
    return int(code & 0xC7 == 0xC6 or code in (0xD3, 0xDB))


def _prefix(data):
    pair, pos = HL, 0
    while pos < len(data) and data[pos] in (0xDD, 0xFD):
        pair = IX if data[pos] == 0xDD else IY
        pos += 1
    if pos >= len(data):
        raise Truncated("missing opcode")
    prefix = data[pos] if data[pos] in (0xCB, 0xED) else None
    if prefix == 0xED:
        pair = HL
    return pos + int(prefix is not None), prefix, pair


def _decode(site, data):
    pos, prefix, pair = _prefix(data)
    before = prefix == 0xCB and pair != HL
    opcode_at = pos + int(before)
    if opcode_at >= len(data):
        raise Truncated("truncated prefixed opcode")
    code = data[opcode_at]
    displaced = before or (pair != HL and prefix is None and _indexed(code))
    start = pos + 1 + int(displaced)
    end = start + _size(code, prefix)
    if end > 1 << Builder.address_bits:
        raise ValueError("invalid instruction length")
    if len(data) < end:
        raise Truncated("truncated operand")
    b = Builder(site, data[:end], {*range(pos), opcode_at})
    address = pair
    if displaced:
        index = pos if before else pos + 1
        delta = (data[index] ^ 128) - 128
        address = b.op(O.INT_ADD, pair, Value("c", delta % b.modulus, 2, (b.accesses[index].base,)))
    return b, prefix, _Fields(code, pair, address, b.immediate(data[start:end], start))


def _condition(b, number):
    flag = (alu.Z, alu.C, alu.PV, alu.S)[number >> 1]
    return b.test(F, flag, clear=not number & 1)


def _relative(b, ins):
    delta = (ins.operand.offset ^ 128) - 128
    target = (b.fall + delta) % b.modulus
    if ins.y == 3:
        return Op(O.BRANCH, (), aux=target)
    if ins.y == 2:
        b.adjust(B, -1)
        taken = b.op(O.INT_NOTEQUAL, B, 0)
    else:
        taken = _condition(b, ins.y - 4)
    return Op(O.CBRANCH, (taken,), aux=target)


def _indirect(b, ins):
    if ins.y in (4, 5):
        b.word_transfer(ins.pair, ins.operand, ins.y & 1)
    else:
        address = ins.word() if ins.y < 4 else ins.operand
        b.bus("read" if ins.y & 1 else "write", address, A)


def _low(b, ins):
    if ins.z == 0:
        if ins.y == 1:
            b.exchange(AF, AF2)
        if ins.y >= 2:
            return _relative(b, ins)
    elif ins.z == 1:
        if ins.y & 1:
            b.move(ins.pair, alu.arithmetic(b, ins.pair, ins.word()))
        else:
            b.move(ins.word(), ins.operand)
    elif ins.z == 2:
        _indirect(b, ins)
    elif ins.z == 3:
        b.adjust(ins.word(), -1 if ins.y & 1 else 1)
    elif ins.z in (4, 5):
        result = alu.arithmetic(b, ins.read(b, ins.y), const(1), subtract=ins.z == 5, mode="inc")
        ins.write(b, ins.y, result)
    elif ins.z == 6:
        ins.write(b, ins.y, ins.operand)
    else:
        alu.accumulator(b, ins.y)
    return None


def _port(b, ins):
    high = b.op(O.INT_ZEXT, A, dst=b.temp(2))
    high = b.shift(high, 8)
    low = Value("c", ins.operand.offset, 2, ins.operand.origins)
    address = b.join(high, low)
    b.port("read" if ins.code == 0xDB else "write", address, A, (low.offset, high))


def _stack_exchange(b, pair):
    top = b.op(O.INT_ADD, SP, 1)
    lo, hi = b.load(SP, "stack"), b.load(top, "stack")
    b.bus("write", top, part(pair, 1), "stack")
    b.bus("write", SP, part(pair, 0), "stack")
    b.move(part(pair, 0), lo)
    b.move(part(pair, 1), hi)


def _stack_transfer(b, ins):
    if ins.z in (0, 4):
        b.ops.append(Op(O.CBRANCH, (_condition(b, ins.y ^ 1),), aux=b.fall))
    if ins.z == 0 or ins.code == 0xC9:
        target = b.temp(2)
        b.pop(target)
        return Op(O.RETURN, (target,))
    target = ins.y * 8 if ins.z == 7 else ins.operand.offset
    saved = const(b.fall, 2)
    b.push(saved)
    return Op(O.CALL, (saved,), aux=target)


def _high(b, ins):
    code = ins.code
    if ins.z in (0, 4, 7) or code in (0xC9, 0xCD):
        return _stack_transfer(b, ins)
    if ins.z == 2:
        return Op(O.CBRANCH, (_condition(b, ins.y),), aux=ins.operand.offset)
    if code == 0xC3:
        return Op(O.BRANCH, (), aux=ins.operand.offset)
    if code == 0xE9:
        return Op(O.BRANCHIND, (ins.pair,))
    _misc(b, ins)
    return None


def _misc(b, ins):
    code = ins.code
    if ins.z == 6:
        alu.alu(b, ins.y, ins.operand)
    elif code == 0xD9:
        for pair, alt in ((BC, BC2), (DE, DE2), (HL, HL2)):
            b.exchange(pair, alt)
    elif code == 0xF9:
        b.move(SP, ins.pair)
    elif ins.z == 1:
        b.pop(ins.word(AF))
    elif ins.z == 5:
        b.push(ins.word(AF))
    elif code in (0xD3, 0xDB):
        _port(b, ins)
    elif code == 0xEB:
        b.exchange(DE, HL)
    elif code in (0xF3, 0xFB):
        for enable in (IFF1, IFF2):
            b.move(enable, const(ins.y & 1))
    elif code == 0xE3:
        _stack_exchange(b, ins.pair)
    else:
        raise NotImplementedError(f"unsupported Z80 opcode {code:02x}")


def _bits(b, ins):
    indexed = ins.pair != HL
    src = ins.read(b, 6 if indexed else ins.z)
    group = ins.code >> 6
    if group == 1:
        alu.bit_test(b, src, ins.y, part(ins.address, 1) if indexed else src)
        return
    if group == 0:
        result = alu.rotate(b, ins.y, src)
    elif group == 2:
        result = b.mask(src, ~(1 << ins.y))
    else:
        result = b.join(src, 1 << ins.y)
    if indexed:
        ins.write(b, 6, result)
    if not indexed or ins.z != 6:
        ins.write(b, ins.z, result)


def _lift(b, prefix, ins):
    if prefix == 0xED:
        return extended(b, ins)
    if prefix == 0xCB:
        _bits(b, ins)
    elif ins.code < 0x40:
        return _low(b, ins)
    elif ins.code == 0x76:
        raise NotImplementedError("HALT requires an interrupt model")
    elif ins.code < 0x80:
        if ins.z == 6:
            b.bus("read", ins.address, ins.reg(ins.y))
        else:
            ins.write(b, ins.y, ins.reg(ins.z))
    elif ins.code < 0xC0:
        alu.alu(b, ins.y, ins.read(b, ins.z))
    else:
        return _high(b, ins)
    return None


class Z80(Provider):
    """Lift a single instruction at a caller-supplied site."""

    name = "z80"
    register_bytes = 2 * len(PAIRS) + len(CONTROL)
    #: The longest encoding without a repeated prefix, such as DD CB, a displacement and an opcode.
    fetch_bytes = 4
    address_bits = Builder.address_bits

    @staticmethod
    def effects(site: Site, data: bytes) -> Instruction:
        """Consume exactly one instruction from the beginning of data."""
        if not 0 <= site.pc.offset < 1 << Z80.address_bits:
            raise ValueError("PC outside Z80 address space")
        b, prefix, ins = _decode(site, data)
        return b.finish(_lift(b, prefix, ins))
