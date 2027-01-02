"""Byte-addressed Z80 registers, instruction fetch and IR emission."""

from deity_informant_ir import Address, Opcode as O, Value
from deity_informant_ir.provider import Builder as _Builder, const

ADDRESS_BITS = 16
MOD = 1 << ADDRESS_BITS
#: The longest encoding without a repeated prefix, such as DD CB, a displacement and an opcode.
FETCH_BYTES = 4
PAIRS = ("af", "bc", "de", "hl", "sp", "ix", "iy", "alt_af", "alt_bc", "alt_de", "alt_hl")
CONTROL = ("i", "int_mode", "iff1", "iff2")
AF, BC, DE, HL, SP, IX, IY, AF2, BC2, DE2, HL2 = (
    Value("r", 2 * i, 2, ()) for i in range(len(PAIRS))
)
I, IM, IFF1, IFF2 = (Value("r", 2 * len(PAIRS) + i, 1, ()) for i in range(len(CONTROL)))
REGISTER_BYTES = 2 * len(PAIRS) + len(CONTROL)


def byte(value, index=0):
    return Value(value.space, value.offset + index, 1, ())


F, A, C, B, E, D, L, H = (Value("r", i, 1, ()) for i in range(8))
REG = (B, C, D, E, H, L, None, A)


class Builder(_Builder):
    """A little-endian CPU with an I/O port space, whose stack grows down from SP."""

    address_bits = ADDRESS_BITS
    pointer_bytes = 2

    def __init__(self, site, data, opcodes):
        super().__init__(site, data)
        for i in range(len(data)):
            self.fetch("opcode" if i in opcodes else "operand")

    def immediate(self, data, start):
        if not data:
            return None
        origins = tuple(a.base for a in self.accesses[start:])
        return Value("c", int.from_bytes(data, "little"), len(data), origins)

    def word_transfer(self, pair, address, read):
        for index in (0, 1):
            at = Value("c", (address.offset + index) % MOD, 2, address.origins)
            self.bus("read" if read else "write", at, byte(pair, index))

    def test(self, value, bits, *, clear=False):
        return self.op(O.INT_EQUAL if clear else O.INT_NOTEQUAL, self.mask(value, bits), 0)

    def adjust(self, value, delta):
        self.op(O.INT_ADD, value, delta, dst=value)

    def port(self, direction, address, value, number):
        """Transfer a byte with the I/O port ``number``, a low byte and the value of the
        address lines above it."""
        low, high = number
        self.bus(direction, address, value, "port", base=Address("io", low), index=high)

    def load(self, address, role="data"):
        value = self.temp()
        self.bus("read", address, value, role)
        return value

    def exchange(self, left, right):
        saved = self.op(O.COPY, left)
        self.move(left, right)
        self.move(right, saved)

    def push(self, pair):
        for index in (1, 0):
            self.adjust(SP, -1)
            value = byte(pair, index) if pair.space != "c" else const(pair.offset >> (8 * index))
            self.bus("write", SP, value, "stack")

    def pop(self, pair):
        for index in (0, 1):
            self.bus("read", SP, byte(pair, index), "stack")
            self.adjust(SP, 1)
