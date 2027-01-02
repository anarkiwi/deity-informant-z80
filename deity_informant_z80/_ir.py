"""Byte-addressed Z80 registers, instruction fetch and IR emission."""

from deity_informant_ir import Address, Opcode as O, Value
from deity_informant_ir.provider import Builder as _Builder, part

PAIRS = ("af", "bc", "de", "hl", "sp", "ix", "iy", "alt_af", "alt_bc", "alt_de", "alt_hl")
CONTROL = ("i", "int_mode", "iff1", "iff2")
AF, BC, DE, HL, SP, IX, IY, AF2, BC2, DE2, HL2 = (
    Value("r", 2 * i, 2, ()) for i in range(len(PAIRS))
)
I, IM, IFF1, IFF2 = (Value("r", 2 * len(PAIRS) + i, 1, ()) for i in range(len(CONTROL)))
F, A, C, B, E, D, L, H = (Value("r", i, 1, ()) for i in range(8))
REG = (B, C, D, E, H, L, None, A)


class Builder(_Builder):
    """A little-endian CPU with an I/O port space, whose stack grows down from SP."""

    address_bits = 16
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
            at = Value("c", (address.offset + index) % self.modulus, 2, address.origins)
            self.bus("read" if read else "write", at, part(pair, index))

    def test(self, value, bits, *, clear=False):
        return self.op(O.INT_EQUAL if clear else O.INT_NOTEQUAL, self.mask(value, bits), 0)

    def port(self, direction, address, value, number):
        """Transfer a byte with the I/O port ``number``, a low byte and the value of the
        address lines above it."""
        low, high = number
        self.bus(direction, address, value, "port", base=Address("io", low), index=high)

    def exchange(self, left, right):
        saved = self.op(O.COPY, left)
        self.move(left, right)
        self.move(right, saved)

    def push(self, pair):
        for index in (1, 0):
            self.adjust(SP, -1)
            self.bus("write", SP, part(pair, index), "stack")

    def pop(self, pair):
        for index in (0, 1):
            self.bus("read", SP, part(pair, index), "stack")
            self.adjust(SP, 1)
