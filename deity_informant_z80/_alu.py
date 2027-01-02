"""Z80 arithmetic and flag construction in integer IR."""

from deity_informant_ir import Opcode as O
from deity_informant_ir.provider import const, part

from ._ir import A, F

S, Z, Y, H, X, PV, N, C = (1 << n for n in reversed(range(8)))
XY = X | Y
SZPV = S | Z | PV


def parity(b, value):
    for count in (4, 2, 1):
        value = b.op(O.INT_XOR, value, b.shift(value, -count))
    return b.shift(b.test(value, 1, clear=True), 2)


def sz(b, value, *, xy=None):
    high = value if value.width == 1 else part(value, 1)
    sign = b.mask(high, S | XY if xy is None else S)
    flags = b.join(sign, b.shift(b.op(O.INT_EQUAL, value, 0), 6))
    return flags if xy is None else b.join(flags, b.mask(xy, XY))


def logical(b, value, extra):
    b.move(F, b.join(sz(b, value), parity(b, value), extra))


def _carries(b, left, right, result, subtract):
    """Return half carry, signed overflow and carry from the operand and result signs."""
    if left.width == 2:
        left, right, result = (part(v, 1) for v in (left, right, result))
    different = b.op(O.INT_XOR, left, right)
    carries = b.op(O.INT_XOR, different, result)
    signs = different if subtract else b.op(O.INT_XOR, different, S)
    overflow = b.mask(b.op(O.INT_XOR, left, result), signs)
    carry = b.shift(b.op(O.INT_XOR, overflow, carries), -7)
    return b.mask(carries, H), b.shift(b.mask(overflow, S), -5), carry


def arithmetic(b, left, right, *, subtract=False, mode="plain"):
    opcode = O.INT_SUB if subtract else O.INT_ADD
    result = b.op(opcode, left, right)
    if mode == "carry":
        incoming = b.mask(F, C)
        if left.width == 2:
            incoming = b.op(O.INT_ZEXT, incoming, dst=b.temp(2))
        result = b.op(opcode, result, incoming)
    half, overflow, carry = _carries(b, left, right, result, subtract)
    if left.width == 2 and mode == "plain":
        flags = b.join(b.mask(F, SZPV), b.mask(part(result, 1), XY), half, carry)
    else:
        if mode == "inc":
            carry = b.mask(F, C)
        flags = b.join(sz(b, result, xy=right if mode == "cp" else None), half, overflow, carry)
    b.move(F, b.join(flags, N) if subtract else flags)
    return result


def alu(b, kind, src):
    if kind in (4, 5, 6):
        result = b.op((O.INT_AND, O.INT_XOR, O.INT_OR)[kind - 4], A, src)
        logical(b, result, const(H if kind == 4 else 0))
    else:
        mode = "cp" if kind == 7 else "carry" if kind & 1 else "plain"
        result = arithmetic(b, A, src, subtract=kind >= 2, mode=mode)
    if kind != 7:
        b.move(A, result)


def rotate(b, kind, src, *, preserve_szpv=False):
    right = kind & 1
    carry = b.mask(src, C) if right else b.shift(src, -7)
    result = b.shift(src, -1 if right else 1)
    if kind < 4:
        incoming = carry if kind < 2 else b.mask(F, C)
        result = b.join(result, b.shift(incoming, 7 if right else 0))
    elif kind == 5:
        result = b.join(result, b.mask(src, S))
    elif kind == 6:
        result = b.join(result, 1)
    if preserve_szpv:
        b.move(F, b.join(b.mask(F, SZPV), b.mask(result, XY), carry))
    else:
        logical(b, result, carry)
    return result


def bit_test(b, src, bit, xy):
    zero = b.test(src, 1 << bit, clear=True)
    flags = b.join(b.mask(F, C), H, b.mask(xy, XY), b.op(O.INT_MULT, zero, Z | PV))
    b.move(F, b.join(flags, b.mask(src, S)) if bit == 7 else flags)


def _decimal_adjust(b):
    lo = b.join(b.test(F, H), b.op(O.INT_LESS, const(9), b.mask(A, 15)))
    carry = b.join(b.mask(F, C), b.op(O.INT_LESS, const(0x99), A))
    correction = b.join(b.op(O.INT_MULT, lo, 6), b.op(O.INT_MULT, carry, 0x60))
    sign = b.op(O.INT_SUB, const(1), b.mask(F, N))
    result = b.op(O.INT_ADD, A, b.op(O.INT_MULT, correction, sign))
    half = b.mask(b.op(O.INT_XOR, A, result), H)
    logical(b, result, b.join(half, carry, b.mask(F, N)))
    b.move(A, result)


def accumulator(b, kind):
    if kind < 4:
        b.move(A, rotate(b, kind, A, preserve_szpv=True))
    elif kind == 4:
        _decimal_adjust(b)
    elif kind == 5:
        b.op(O.INT_XOR, A, 255, dst=A)
        b.move(F, b.join(b.mask(F, SZPV | C), b.mask(A, XY), N | H))
    else:
        flags = b.join(b.mask(F, SZPV), b.mask(A, XY))
        if kind == 7:
            carry = b.mask(F, C)
            b.move(F, b.join(flags, b.shift(carry, 4), b.op(O.INT_XOR, carry, 1)))
        else:
            b.move(F, b.join(flags, C))
