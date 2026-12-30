"""A flag-preserving subset of the Z80, with byte-addressed register aliases."""

from deity_informant_ir import Access, Address, Instruction, Op, Opcode, Site, Span, Value

_MOD = 1 << 16
_A = Value("r", 1, 1, ())
_B = Value("r", 3, 1, ())
_HL = Value("r", 6, 2, ())
_SP = Value("r", 8, 2, ())
_BYTES = (
    _B,
    Value("r", 2, 1, ()),
    Value("r", 5, 1, ()),
    Value("r", 4, 1, ()),
    Value("r", 7, 1, ()),
    Value("r", 6, 1, ()),
    None,
    _A,
)
_PAIRS = (Value("r", 2, 2, ()), Value("r", 4, 2, ()), _HL, _SP)


def _const(value, width=2):
    return Value("c", value, width, ())


def _length(code):
    if code in (0x32, 0x3A, 0xCD) or code & 0xCF == 0x01:
        return 3
    if code in (0x10, 0x18, 0xD3, 0xDB) or code & 0xC7 == 0x06:
        return 2
    if code in (0x00, 0xC9) or code & 0xCF == 0x03 or 0x40 <= code <= 0x7F and code != 0x76:
        return 1
    raise NotImplementedError(f"unsupported Z80 opcode {code:02x}")


class _Effects:
    def __init__(self, site, data):
        self.ops = []
        self.accesses = []
        self.next_temp = 0
        pc = site.pc.offset
        self.fall = (pc + len(data)) % _MOD
        addresses = tuple(Address(site.pc.space, (pc + i) % _MOD) for i in range(len(data)))
        self.spans = (Span(site.pc, min(len(data), _MOD - pc)),)
        if pc + len(data) > _MOD:
            self.spans += (Span(addresses[_MOD - pc], self.fall),)
        for i, at in enumerate(addresses):
            self.accesses.append(
                Access(0, i, "fetch", "operand" if i else "opcode", 1, _const(at.offset), _MOD, at)
            )
        self.operand = (
            Value("c", int.from_bytes(data[1:], "little"), len(data) - 1, addresses[1:])
            if len(data) > 1
            else None
        )

    def temp(self, width):
        value = Value("u", self.next_temp, width, ())
        self.next_temp += width
        return value

    def bus(self, opcode, address, byte, role="data", *, port_index=None):
        index = len(self.ops)
        read = opcode == Opcode.LOAD
        base = Address("m", address.offset) if address.space == "c" else None
        if port_index is not None:
            base = Address("io", self.operand.offset)
        self.accesses.append(
            Access(
                index,
                0 if index else len(self.accesses),
                "read" if read else "write",
                role,
                1,
                address,
                _MOD,
                base,
                port_index,
            )
        )
        self.ops.append(Op(opcode, (address,), byte) if read else Op(opcode, (address, byte)))

    def move(self, dst, src):
        if dst is None:
            self.bus(Opcode.STORE, _HL, src)
        elif src is None:
            self.bus(Opcode.LOAD, _HL, dst)
        else:
            self.ops.append(Op(Opcode.COPY, (src,), dst))

    def port(self, code):
        high, address = self.temp(2), self.temp(2)
        self.ops.append(Op(Opcode.INT_ZEXT, (_A,), high))
        self.ops.append(Op(Opcode.INT_LEFT, (high, _const(8, 1)), high))
        low = Value("c", self.operand.offset, 2, self.operand.origins)
        self.ops.append(Op(Opcode.INT_OR, (high, low), address))
        self.bus(
            Opcode.LOAD if code == 0xDB else Opcode.STORE, address, _A, "port", port_index=high
        )

    def call(self):
        for byte in self.fall.to_bytes(2, "big"):
            self.ops.append(Op(Opcode.INT_SUB, (_SP, _const(1)), _SP))
            self.bus(Opcode.STORE, _SP, _const(byte, 1), "stack")
        return Op(Opcode.CALL, (_const(self.fall),), aux=self.operand.offset)

    def ret(self):
        target = self.temp(2)
        for i in range(2):
            self.bus(Opcode.LOAD, _SP, Value("u", target.offset + i, 1, ()), "stack")
            self.ops.append(Op(Opcode.INT_ADD, (_SP, _const(1)), _SP))
        return Op(Opcode.RETURN, (target,))

    def relative(self, code):
        displacement = self.operand.offset
        target = (self.fall + displacement - ((displacement & 128) << 1)) % _MOD
        if code == 0x18:
            return Op(Opcode.BRANCH, (), aux=target)
        taken = self.temp(1)
        self.ops.append(Op(Opcode.INT_SUB, (_B, _const(1, 1)), _B))
        self.ops.append(Op(Opcode.INT_NOTEQUAL, (_B, _const(0, 1)), taken))
        return Op(Opcode.CBRANCH, (taken,), aux=target)

    def lift(self, code):
        if code in (0x10, 0x18):
            return self.relative(code)
        if code == 0xCD:
            return self.call()
        if code == 0xC9:
            return self.ret()
        if code in (0xD3, 0xDB):
            self.port(code)
        elif code in (0x32, 0x3A):
            self.bus(Opcode.LOAD if code == 0x3A else Opcode.STORE, self.operand, _A)
        elif code & 0xCF == 0x03:
            pair = _PAIRS[code >> 4]
            self.ops.append(Op(Opcode.INT_ADD, (pair, _const(1)), pair))
        elif code & 0xCF == 0x01:
            self.move(_PAIRS[code >> 4], self.operand)
        elif code & 0xC7 == 0x06:
            self.move(_BYTES[code >> 3], self.operand)
        elif code != 0:
            self.move(_BYTES[(code >> 3) & 7], _BYTES[code & 7])
        return Op(Opcode.BRANCH, (), aux=self.fall)


class Z80:
    """Lift a single instruction at a caller-supplied site."""

    @staticmethod
    def effects(site: Site, data: bytes) -> Instruction:
        """Consume exactly one instruction from the beginning of data."""
        if not 0 <= site.pc.offset < _MOD:
            raise ValueError("PC outside Z80 address space")
        if not data:
            raise ValueError("missing opcode")
        size = _length(data[0])
        if len(data) < size:
            raise ValueError("truncated instruction")
        effect = _Effects(site, data[:size])
        transfer = effect.lift(data[0])
        return Instruction(site, effect.spans, (*effect.ops, transfer), tuple(effect.accesses))
