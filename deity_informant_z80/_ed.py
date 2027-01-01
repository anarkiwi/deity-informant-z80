"""Extended Z80 operations, with a control-flow edge for each block repetition."""

from deity_informant_ir import Op, Opcode as O

from . import _alu as alu
from ._ir import A, B, BC, C, DE, F, HL, I, IFF1, IFF2, IM, L, MOD, REG, const


def _nibbles(b, left):
    src = b.load(HL)
    low = b.mask(A, 15)
    if left:
        updated = b.join(b.shift(src, 4), low)
        nibble = b.shift(src, -4)
    else:
        updated = b.join(b.shift(src, -4), b.shift(low, 4))
        nibble = b.mask(src, 15)
    b.bus(O.STORE, HL, updated)
    b.move(A, b.join(b.mask(A, 0xF0), nibble))
    alu.logical(b, A, b.mask(F, alu.C))


def _xy(b, value):
    return b.join(b.mask(value, alu.X), b.shift(b.mask(value, 2), 4))


def _transfer(b, delta, compare):
    value = b.load(HL)
    if not compare:
        b.bus(O.STORE, DE, value)
        b.adjust(DE, delta)
    b.adjust(HL, delta)
    b.adjust(BC, -1)
    more = b.op(O.INT_NOTEQUAL, BC, 0)
    pv = b.shift(more, 2)
    if compare:
        result = b.op(O.INT_SUB, A, value)
        half = b.mask(b.op(O.INT_XOR, b.op(O.INT_XOR, A, value), result), alu.H)
        xy = b.op(O.INT_SUB, result, b.shift(half, -4))
        flags = b.join(b.mask(F, alu.C), alu.N, half, alu.sz(b, result, xy=_xy(b, xy)))
        more = b.mask(more, b.op(O.INT_NOTEQUAL, result, 0))
    else:
        flags = b.join(b.mask(F, alu.S | alu.Z | alu.C), _xy(b, b.op(O.INT_ADD, A, value)))
    b.move(F, b.join(flags, pv))
    return more


def _block_port(b, delta, output):
    if output:
        value = b.load(HL)
        b.adjust(B, -1)
        b.bus(O.STORE, BC, value, "port", port=(0, BC))
        b.adjust(HL, delta)
        addend = L
    else:
        value = b.temp()
        b.bus(O.LOAD, BC, value, "port", port=(0, BC))
        b.bus(O.STORE, HL, value)
        b.adjust(B, -1)
        b.adjust(HL, delta)
        addend = b.op(O.INT_ADD, C, delta)
    total = b.op(O.INT_ADD, value, addend)
    carries = b.op(O.INT_MULT, b.op(O.INT_LESS, total, value), alu.H | alu.C)
    pv = alu.parity(b, b.op(O.INT_XOR, b.mask(total, 7), B))
    b.move(F, b.join(alu.sz(b, B), carries, pv, b.shift(b.mask(value, 128), -6)))
    return b.op(O.INT_NOTEQUAL, B, 0)


def _repeat_io(b, more):
    """Adjust H and P/V for the internal counter step on a continuing I/O repeat."""
    step = b.op(O.INT_SUB, const(1), b.mask(F, alu.N))
    adjusted = b.op(O.INT_ADD, B, b.op(O.INT_MULT, step, b.mask(F, alu.C)))
    half = b.mask(b.op(O.INT_XOR, adjusted, B), alu.H)
    parity_flip = b.op(O.INT_XOR, alu.parity(b, b.mask(adjusted, 7)), alu.PV)
    changed = b.join(b.op(O.INT_XOR, b.mask(F, alu.H), half), parity_flip)
    b.op(O.INT_XOR, F, b.op(O.INT_MULT, more, changed), dst=F)


def _block(b, ins):
    delta = -1 if ins.code & 8 else 1
    if ins.z < 2:
        more = _transfer(b, delta, ins.z == 1)
    else:
        more = _block_port(b, delta, ins.z == 3)
    if ins.code & 16:
        if ins.z >= 2:
            _repeat_io(b, more)
        return Op(O.CBRANCH, (more,), aux=(b.fall - 2) % MOD)
    return None


def _control(b, ins):
    """Interrupt mode, returns from interrupts and transfers between A and I."""
    if ins.z == 5:
        b.move(IFF1, IFF2)
        target = b.temp(2)
        b.pop(target)
        return Op(O.RETURN, (target,))
    if ins.z == 6:
        b.move(IM, const(max(0, (ins.y & 3) - 1)))
    elif ins.code == 0x47:
        b.move(I, A)
    else:
        b.move(A, I)
        b.move(F, b.join(alu.sz(b, A), b.mask(F, alu.C), b.shift(IFF2, 2)))
    return None


def extended(b, ins):
    if ins.code & 0xE4 == 0xA0:
        return _block(b, ins)
    if ins.code in (0x67, 0x6F):
        _nibbles(b, ins.code == 0x6F)
    elif ins.code in (0x47, 0x57) or (ins.code >> 6 == 1 and ins.z in (5, 6)):
        return _control(b, ins)
    elif ins.code >> 6 != 1 or ins.z > 4:
        raise NotImplementedError(f"unsupported Z80 opcode ed {ins.code:02x}")
    elif ins.z == 0:
        dst = REG[ins.y] or b.temp()
        b.bus(O.LOAD, BC, dst, "port", port=(0, BC))
        alu.logical(b, dst, b.mask(F, alu.C))
    elif ins.z == 1:
        b.bus(O.STORE, BC, REG[ins.y] or const(0), "port", port=(0, BC))
    elif ins.z == 2:
        b.move(HL, alu.arithmetic(b, HL, ins.word(), subtract=not ins.y & 1, mode="carry"))
    elif ins.z == 3:
        b.word_transfer(ins.word(), ins.operand, ins.y & 1)
    else:
        b.move(A, alu.arithmetic(b, const(0), A, subtract=True))
    return None
