"""Byte-addressed Z80 registers, instruction fetch and IR emission."""

from deity_informant_ir import Access, Address, Instruction, Op, Opcode as O, Span, Value

MOD = 65536
PAIRS = ("af", "bc", "de", "hl", "sp", "ix", "iy", "alt_af", "alt_bc", "alt_de", "alt_hl")
CONTROL = ("i", "int_mode", "iff1", "iff2")
AF, BC, DE, HL, SP, IX, IY, AF2, BC2, DE2, HL2 = (
    Value("r", 2 * i, 2, ()) for i in range(len(PAIRS))
)
I, IM, IFF1, IFF2 = (Value("r", 2 * len(PAIRS) + i, 1, ()) for i in range(len(CONTROL)))


def byte(value, index=0):
    return Value(value.space, value.offset + index, 1, ())


F, A, C, B, E, D, L, H = (Value("r", i, 1, ()) for i in range(8))
REG = (B, C, D, E, H, L, None, A)


def const(value, width=1):
    return Value("c", value % (1 << (width * 8)), width, ())


class Builder:
    def __init__(self, site, data, opcodes):
        self.site = site
        self.ops = []
        self.accesses = []
        self.next_temp = 0
        pc = site.pc.offset
        self.fall = (pc + len(data)) % MOD
        self.spans = (Span(site.pc, min(len(data), MOD - pc)),)
        if pc + len(data) > MOD:
            self.spans += (Span(Address(site.pc.space, 0), self.fall),)
        for i in range(len(data)):
            at = Address(site.pc.space, (pc + i) % MOD)
            role = "opcode" if i in opcodes else "operand"
            self.accesses.append(Access(0, i, "fetch", role, 1, const(at.offset, 2), MOD, at))

    def immediate(self, data, start):
        if not data:
            return None
        origins = tuple(a.base for a in self.accesses[start:])
        return Value("c", int.from_bytes(data, "little"), len(data), origins)

    def word_transfer(self, pair, address, read):
        for index in (0, 1):
            at = Value("c", (address.offset + index) % MOD, 2, address.origins)
            self.bus(O.LOAD if read else O.STORE, at, byte(pair, index))

    def finish(self, transfer):
        last = transfer or Op(O.BRANCH, (), aux=self.fall)
        return Instruction(self.site, self.spans, (*self.ops, last), tuple(self.accesses))

    def temp(self, width=1):
        value = Value("u", self.next_temp, width, ())
        self.next_temp += width
        return value

    def op(self, opcode, left, right=None, *, dst=None):
        if isinstance(right, int):
            right = const(right, left.width)
        inputs = (left,) if right is None else (left, right)
        if dst is None:
            predicate = opcode in (O.INT_EQUAL, O.INT_NOTEQUAL, O.INT_LESS)
            dst = self.temp(1 if predicate else left.width)
        self.ops.append(Op(opcode, inputs, dst))
        return dst

    def move(self, dst, src):
        self.op(O.COPY, src, dst=dst)

    def mask(self, value, bits):
        return self.op(O.INT_AND, value, bits)

    def shift(self, value, count):
        if not count:
            return value
        return self.op(O.INT_LEFT if count > 0 else O.INT_RIGHT, value, const(abs(count)))

    def join(self, first, *rest):
        for value in rest:
            first = self.op(O.INT_OR, first, value)
        return first

    def test(self, value, bits, *, clear=False):
        return self.op(O.INT_EQUAL if clear else O.INT_NOTEQUAL, self.mask(value, bits), 0)

    def adjust(self, value, delta):
        self.op(O.INT_ADD, value, delta, dst=value)

    def bus(self, opcode, address, value, role="data", *, port=None):
        index = len(self.ops)
        read = opcode == O.LOAD
        base = Address("m", address.offset) if address.space == "c" else None
        if port is not None:
            base = Address("io", port[0])
        self.accesses.append(
            Access(
                index,
                0 if index else len(self.accesses),
                "read" if read else "write",
                role,
                1,
                address,
                MOD,
                base,
                port[1] if port else None,
            )
        )
        self.ops.append(Op(opcode, (address,), value) if read else Op(opcode, (address, value)))

    def load(self, address, role="data"):
        value = self.temp()
        self.bus(O.LOAD, address, value, role)
        return value

    def exchange(self, left, right):
        saved = self.op(O.COPY, left)
        self.move(left, right)
        self.move(right, saved)

    def push(self, pair):
        for index in (1, 0):
            self.adjust(SP, -1)
            value = byte(pair, index) if pair.space != "c" else const(pair.offset >> (8 * index))
            self.bus(O.STORE, SP, value, "stack")

    def pop(self, pair):
        for index in (0, 1):
            self.bus(O.LOAD, SP, byte(pair, index), "stack")
            self.adjust(SP, 1)
