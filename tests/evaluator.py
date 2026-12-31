"""Evaluate the projected state and bus accesses in provider tests."""

from dataclasses import dataclass, field
from operator import add, and_, eq, lshift, lt, mul, ne, or_, rshift, sub, xor

BINARY = {
    "INT_ADD": add,
    "INT_SUB": sub,
    "INT_OR": or_,
    "INT_LEFT": lshift,
    "INT_NOTEQUAL": ne,
    "INT_AND": and_,
    "INT_XOR": xor,
    "INT_RIGHT": rshift,
    "INT_EQUAL": eq,
    "INT_LESS": lt,
    "INT_MULT": mul,
}


@dataclass
class Bus:
    incoming: int | None = 0xA5
    ports: list = field(default_factory=list)
    trace: list = field(default_factory=list)


def execute(ins, registers, ram, bus):
    spaces = {
        "r": registers,
        "u": bytearray(sum(op.output.width for op in ins.operations if op.output is not None)),
    }
    accesses = {a.operation: a for a in ins.accesses if a.direction != "fetch"}
    bus.trace.extend((a.address.offset, "r-m-") for a in ins.accesses if a.direction == "fetch")
    fall = (ins.site.pc.offset + sum(s.length for s in ins.bytes)) & 65535

    def get(value):
        if value.space == "c":
            return value.offset
        start = value.offset
        return int.from_bytes(spaces[value.space][start : start + value.width], "little")

    def put(dst, result):
        data = (result % (1 << (8 * dst.width))).to_bytes(dst.width, "little")
        spaces[dst.space][dst.offset : dst.offset + dst.width] = data

    for i, op in enumerate(ins.operations):
        args = tuple(map(get, op.inputs))
        if op.opcode in {"BRANCH", "CALL"}:
            return op.aux
        if op.opcode == "CBRANCH":
            if args[0]:
                return op.aux
            continue
        if op.opcode in {"RETURN", "BRANCHIND"}:
            return args[0]
        if i in accesses:
            access = accesses[i]
            at = get(access.address)
            assert at == args[0] and access.width == 1
            port = access.role == "port"
            bus.trace.append(
                (at, ("-w" if access.direction == "write" else "r-") + ("-i" if port else "m-"))
            )
            if access.direction == "write":
                if port:
                    bus.ports.append(("out", at, args[1]))
                else:
                    ram[at] = args[1]
                continue
            if port:
                bus.ports.append(("in", at))
            put(op.output, bus.incoming if port else ram[at])
        elif op.opcode in {"COPY", "INT_ZEXT"}:
            put(op.output, args[0])
        else:
            put(op.output, BINARY[op.opcode](*args))
    assert ins.operations[-1].opcode == "CBRANCH"
    return fall
