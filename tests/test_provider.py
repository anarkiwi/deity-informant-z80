"""Execute the emitted operations and compare them to an independent Z80 core."""

import pytest
from deity_informant_ir import Address, InstructionEffects, Provider, Site
from z80 import HL

from deity_informant_z80 import Z80
from deity_informant_z80.corpus import REGISTERS
from deity_informant_z80.provider import CONTROL
from deity_informant_z80.reference import Machine

from .evaluator import Bus, execute

PROVIDER: InstructionEffects = Z80()


def _site(pc):
    return Site(Address("m", pc), "flat", 0)


def _compare(encoded, flags, **state):
    cpu = Machine()
    cpu.pc, cpu.af, cpu.bc, cpu.de, cpu.hl, cpu.sp = (
        0xFFFE,
        0xB600 | flags,
        0x3123,
        0xFFFF,
        0x1234,
        0x0100,
    )
    cpu.alt_af, cpu.alt_bc, cpu.alt_de, cpu.alt_hl = 0x12C8, 0x4651, 0x6983, 0xFEAA
    cpu.ix, cpu.iy = 0x1238, 0x8400
    for name, value in state.items():
        setattr(cpu, name, value)
    cpu.memory[-2:], cpu.memory[: len(encoded) - 2] = encoded[:2], encoded[2:]
    cpu.memory[0x1234], cpu.memory[0x83FC] = 0x42, 0x87
    cpu.memory[0x100:0x102] = bytes.fromhex("bc 9a")
    actual, expected = Bus(), []
    cpu.set_input_callback(lambda port: expected.append(("in", port)) or 0xA5)
    cpu.set_output_callback(lambda port, value: expected.append(("out", port, value)))
    ins = PROVIDER.effects(_site(cpu.pc), encoded)
    registers = bytearray(cpu.registers)
    ram = bytearray(cpu.memory)
    pc = execute(ins, registers, ram, actual)
    for _ in range(len(encoded)):
        cpu.ticks_to_stop = 1
        cpu.run()
        if cpu.index_rp_kind is HL:
            break
    assert pc == cpu.pc, encoded.hex()
    assert actual.ports == expected, encoded.hex()
    assert ram == cpu.memory, encoded.hex()
    assert registers[1:] == cpu.registers[1:], encoded.hex()
    mask = 0xD7 if encoded[0] == 0xCB and encoded[1] & 0xC7 == 0x46 else 0xFF
    assert registers[0] & mask == cpu.f & mask, encoded.hex()


@pytest.mark.parametrize("prefix", ("", "dd", "fd", "cb", "ddcbfc", "fdcbfc", "ed"))
@pytest.mark.parametrize("code", range(256))
def test_encoding(prefix, code):
    if prefix in ("", "dd", "fd") and code in (0xCB, 0xDD, 0xED, 0xFD):
        with pytest.raises(ValueError):
            PROVIDER.effects(_site(0), bytes.fromhex(prefix) + bytes((code,)))
        return
    encoded = bytes.fromhex(prefix) + bytes((code, 0xFC, 0x83, 0x45))
    if prefix == "ed":
        supported = (
            (0x40 <= code < 0x80 and code % 8 <= 6)
            or code in (0x47, 0x57, 0x67, 0x6F)
            or code & 0xE4 == 0xA0
        )
    else:
        supported = prefix.endswith(("cb", "fc")) or code != 0x76
    if not supported:
        with pytest.raises(NotImplementedError):
            PROVIDER.effects(_site(0), encoded)
        return
    for flags in (0x51, 0xAE):
        _compare(encoded, flags)


@pytest.mark.parametrize("data", ("f3", "fb", "ed 46", "ed 56", "ed 5e", "ed 47", "ed 57", "ed 45"))
@pytest.mark.parametrize("state", ((0x00, 2, 0, 0), (0xA8, 0, 0, 1), (0x28, 1, 1, 0), (1, 2, 1, 1)))
def test_interrupt_state(data, state):
    """Each enable flag and mode, and every I flag result, from differing prior states."""
    _compare(bytes.fromhex(data) + b"\0\0", 0x51, **dict(zip(CONTROL, state, strict=True)))


def test_call_return_wrap_and_little_endian():
    registers = bytearray(10)
    registers[8] = 1
    ram = bytearray(65536)
    call = PROVIDER.effects(_site(0x127F), bytes.fromhex("cd cd ab"))
    assert execute(call, registers, ram, Bus()) == 0xABCD
    assert registers[8:] == b"\xff\xff"
    assert (ram[0], ram[-1]) == (0x12, 0x82)
    ret = PROVIDER.effects(_site(0xABCD), b"\xc9")
    assert execute(ret, registers, ram, Bus()) == 0x1282
    assert registers[8:] == b"\x01\x00"


@pytest.mark.parametrize(
    ("counter", "target", "after"), [(0, 0xFFFF, 255), (1, 1, 0), (2, 0xFFFF, 1)]
)
def test_djnz(counter, target, after):
    registers = bytearray(10)
    registers[3] = counter
    ins = PROVIDER.effects(_site(0xFFFF), b"\x10\xfe")
    assert execute(ins, registers, bytearray(), Bus()) == target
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
    bus = Bus()
    registers = bytearray(10)
    pc = 0x100
    for _ in range(15):
        ins = PROVIDER.effects(_site(pc), code[pc - 0x100 :])
        pc = execute(ins, registers, ram, bus)
    assert pc == 0xCDAB
    assert registers[6:8] == b"\x02\x40"
    assert bus.ports == [("out", 0x1134, 0x11), ("out", 0x2234, 0x22), ("out", 0x3334, 0x33)]
    assert not any(ram[at] for _, at, _ in bus.ports)


@pytest.mark.parametrize("data", ("dd fd 21 78 56", "fd dd 66 fc", "dd ed b0", "fd dd cb 01 27"))
def test_consecutive_prefixes(data):
    _compare(bytes.fromhex(data), 0x5A)


def test_indexed_fetch_and_operand_origins():
    ins = PROVIDER.effects(_site(0xFFFE), bytes.fromhex("fd 36 80 65 10"))
    assert [a.role for a in ins.accesses] == ["opcode", "opcode", "operand", "operand", "data"]
    offset, store = ins.operations[:2]
    assert offset.inputs[1].origins == (Address("m", 0),)
    assert store.inputs[1].origins == (Address("m", 1),)
    assert [s.length for s in ins.bytes] == [2, 2]


def test_false_conditional_return_has_no_stack_reads():
    registers = bytearray(22)
    registers[0] = 0x40
    ins = PROVIDER.effects(_site(0xFFFF), b"\xc0")
    bus = Bus()
    assert execute(ins, registers, {}, bus) == 0
    assert bus.trace == [(0xFFFF, "r-m-")]


def test_provider_facts():
    assert isinstance(Z80(), Provider) and Z80.name == "z80"
    assert (Z80.register_bytes, Z80.address_bits) == (REGISTERS.size, 16)
    longest = Z80.effects(Site(Address("m", 0), "flat", 0), bytes.fromhex("ddcb0506ff"))
    assert sum(span.length for span in longest.bytes) == Z80.fetch_bytes
