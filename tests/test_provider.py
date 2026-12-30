"""Execute the emitted operations and compare them to an independent Z80 core."""

from operator import add, lshift, ne, or_, sub
import struct

import pytest
from deity_informant_ir import Address, InstructionEffects, Site
from z80 import Z80Machine

from deity_informant_z80 import Z80

PROVIDER: InstructionEffects = Z80()
PAIRS = ("af", "bc", "de", "hl", "sp")
BINARY = {"INT_ADD": add, "INT_SUB": sub, "INT_OR": or_, "INT_LEFT": lshift, "INT_NOTEQUAL": ne}
SUPPORTED = (
    set(range(0x40, 0x80)) - {0x76}
    | set(range(6, 0x40, 8))
    | set(range(1, 0x40, 16))
    | set(range(3, 0x40, 16))
    | {0, 0x10, 0x18, 0x32, 0x3A, 0xCD, 0xC9, 0xD3, 0xDB}
)


def _site(pc):
    return Site(Address("m", pc), "flat", 0)


def _registers(cpu):
    return struct.pack("<5H", *(getattr(cpu, name) for name in PAIRS))


def _execute(ins, registers, ram, ports):
    spaces = {"r": registers, "u": bytearray(8)}
    accesses = {a.operation: a for a in ins.accesses if a.direction != "fetch"}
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
            return op.aux if args[0] else fall
        if op.opcode == "RETURN":
            return args[0]
        if i in accesses:
            access = accesses[i]
            at = get(access.address)
            assert at == args[0] and access.width == 1
            port = access.role == "port"
            if access.direction == "write":
                if port:
                    ports.append(("out", at, args[1]))
                else:
                    ram[at] = args[1]
                continue
            if port:
                ports.append(("in", at))
            put(op.output, 0xA5 if port else ram[at])
        elif op.opcode in {"COPY", "INT_ZEXT"}:
            put(op.output, args[0])
        else:
            put(op.output, BINARY[op.opcode](*args))
    raise AssertionError("missing transfer")


@pytest.mark.parametrize("code", range(256))
def test_base_encoding(code):
    site = _site(0xFFFE)
    encoded = bytes((code, 0xFC, 0x83))
    if code not in SUPPORTED:
        with pytest.raises(NotImplementedError):
            PROVIDER.effects(site, encoded)
        return
    ins = PROVIDER.effects(site, encoded)
    cpu = Z80Machine()
    cpu.pc, cpu.af, cpu.bc, cpu.de, cpu.hl, cpu.sp = 0xFFFE, 0xB651, 0x3123, 0xFFFF, 0x1234, 0x0100
    cpu.memory[-2:], cpu.memory[0] = encoded[:2], encoded[2]
    cpu.memory[0x1234], cpu.memory[0x83FC] = 0x42, 0x87
    cpu.memory[0x100:0x102] = bytes.fromhex("bc 9a")
    actual, expected = [], []
    cpu.set_input_callback(lambda port: expected.append(("in", port)) or 0xA5)
    cpu.set_output_callback(lambda port, value: expected.append(("out", port, value)))
    registers = bytearray(_registers(cpu))
    ram = bytearray(cpu.memory)
    pc = _execute(ins, registers, ram, actual)
    cpu.ticks_to_stop = 1
    cpu.run()
    assert (pc, registers, ram, actual) == (cpu.pc, _registers(cpu), bytes(cpu.memory), expected)


def test_call_return_wrap_and_little_endian():
    registers = bytearray(10)
    registers[8] = 1
    ram = bytearray(65536)
    call = PROVIDER.effects(_site(0x127F), bytes.fromhex("cd cd ab"))
    assert _execute(call, registers, ram, []) == 0xABCD
    assert registers[8:] == b"\xff\xff"
    assert (ram[0], ram[-1]) == (0x12, 0x82)
    ret = PROVIDER.effects(_site(0xABCD), b"\xc9")
    assert _execute(ret, registers, ram, []) == 0x1282
    assert registers[8:] == b"\x01\x00"


@pytest.mark.parametrize(
    ("counter", "target", "after"), [(0, 0xFFFF, 255), (1, 1, 0), (2, 0xFFFF, 1)]
)
def test_djnz(counter, target, after):
    registers = bytearray(10)
    registers[3] = counter
    ins = PROVIDER.effects(_site(0xFFFF), b"\x10\xfe")
    assert _execute(ins, registers, bytearray(), []) == target
    assert registers[3] == after


@pytest.mark.parametrize(
    ("pc", "data"), [(-1, b"\x00"), (65536, b"\x00"), (0, b""), (0, b"\x10"), (0, b"\xcd\x01")]
)
def test_malformed(pc, data):
    with pytest.raises(ValueError):
        PROVIDER.effects(_site(pc), data)


def test_loop_into_distinct_io_space():
    code = bytes.fromhex("01 00 03 21 ff 3f 7e d3 34 23 10 fa c9")
    ram = bytearray(65536)
    ram[0x3FFF:0x4002] = bytes.fromhex("11 22 33")
    ram[0:2] = bytes.fromhex("ab cd")
    ports = []
    registers = bytearray(10)
    pc = 0x100
    for _ in range(15):
        ins = PROVIDER.effects(_site(pc), code[pc - 0x100 :])
        pc = _execute(ins, registers, ram, ports)
    assert pc == 0xCDAB
    assert registers[6:8] == b"\x02\x40"
    assert ports == [("out", 0x1134, 0x11), ("out", 0x2234, 0x22), ("out", 0x3334, 0x33)]
    assert not any(ram[at] for _, at, _ in ports)
