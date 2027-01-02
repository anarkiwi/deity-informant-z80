"""Execute the emitted operations and compare them to an independent Z80 core."""

import pytest
from deity_informant_ir import Address, InstructionEffects, Site, reference
from deity_informant_ir.provider import Truncated
from deity_informant_ir.testing import conform
from z80 import HL

from deity_informant_z80 import Z80
from deity_informant_z80.corpus import REGISTERS
from deity_informant_z80.provider import CONTROL
from deity_informant_z80.reference import Machine

from .bus import Bus

PROVIDER: InstructionEffects = Z80()
PREFIXES = ("", "dd", "fd", "cb", "ddcbfc", "fdcbfc", "ed")


def _supported(prefix, code):
    if prefix == "ed":
        return (
            (0x40 <= code < 0x80 and code % 8 <= 6)
            or code in (0x47, 0x57, 0x67, 0x6F)
            or code & 0xE4 == 0xA0
        )
    return prefix.endswith(("cb", "fc")) or code not in (0x76, 0xCB, 0xDD, 0xED, 0xFD)


def _execute(pc, data, registers, bus):
    return bus.execute(PROVIDER.effects(_site(pc), data), data, registers)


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
    expected = []
    cpu.set_input_callback(lambda port: expected.append(("in", port)) or 0xA5)
    cpu.set_output_callback(lambda port, value: expected.append(("out", port, value)))
    registers = bytearray(cpu.registers)
    ram = bytearray(cpu.memory)
    actual = Bus(ram)
    pc = actual.execute(PROVIDER.effects(_site(cpu.pc), encoded), encoded, registers)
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


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("code", range(256))
def test_encoding(prefix, code):
    if prefix in ("", "dd", "fd") and code in (0xCB, 0xDD, 0xED, 0xFD):
        with pytest.raises(ValueError):
            PROVIDER.effects(_site(0), bytes.fromhex(prefix) + bytes((code,)))
        return
    encoded = bytes.fromhex(prefix) + bytes((code, 0xFC, 0x83, 0x45))
    if not _supported(prefix, code):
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
    registers = bytearray(Z80.register_bytes)
    registers[8] = 1
    ram = bytearray(65536)
    assert _execute(0x127F, bytes.fromhex("cd cd ab"), registers, Bus(ram)) == 0xABCD
    assert registers[8:10] == b"\xff\xff"
    assert (ram[0], ram[-1]) == (0x12, 0x82)
    assert _execute(0xABCD, b"\xc9", registers, Bus(ram)) == 0x1282
    assert registers[8:10] == b"\x01\x00"


@pytest.mark.parametrize(
    ("counter", "target", "after"), [(0, 0xFFFF, 255), (1, 1, 0), (2, 0xFFFF, 1)]
)
def test_djnz(counter, target, after):
    registers = bytearray(Z80.register_bytes)
    registers[3] = counter
    assert _execute(0xFFFF, b"\x10\xfe", registers, Bus(bytearray())) == target
    assert registers[3] == after


@pytest.mark.parametrize(
    ("pc", "data"), [(-1, b"\x00"), (65536, b"\x00"), (0, b""), (0, b"\x10"), (0, b"\xcd\x01")]
)
def test_malformed(pc, data):
    with pytest.raises(ValueError):
        PROVIDER.effects(_site(pc), data)


def test_longer_than_the_address_space():
    with pytest.raises(ValueError, match="invalid instruction length") as error:
        PROVIDER.effects(_site(0), b"\xdd" * 65535 + b"\x21\x00\x00")
    assert not isinstance(error.value, Truncated)


def test_loop_into_distinct_io_space():
    code = bytes.fromhex("01 00 03 21 ff 3f 7e d3 34 23 10 fa c9")
    ram = bytearray(65536)
    ram[0x3FFF:0x4002] = bytes.fromhex("11 22 33")
    ram[0:2] = bytes.fromhex("ab cd")
    ram[0x100 : 0x100 + len(code)] = code
    registers = bytearray(Z80.register_bytes)
    result = reference.run(Z80, ram, registers, 0x100, 0xCDAB, limit=15)
    assert result.steps == 15
    assert result.registers[6:8] == b"\x02\x40"
    assert result.ports == (("out", 0x1134, 0x11), ("out", 0x2234, 0x22), ("out", 0x3334, 0x33))
    assert not any(result.memory[at] for _, at, _ in result.ports)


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
    registers = bytearray(Z80.register_bytes)
    registers[0] = 0x40
    bus = Bus({})
    assert _execute(0xFFFF, b"\xc0", registers, bus) == 0
    assert bus.trace == [(0xFFFF, "r-m-")]


def _encodings():
    """Each supported opcode behind each prefix, then a run of prefixes longer than the first
    request."""
    tail = bytes.fromhex("fc 83 45")
    for prefix in PREFIXES:
        for code in filter(lambda code, prefix=prefix: _supported(prefix, code), range(256)):
            yield reference.decode(Z80, bytes.fromhex(prefix) + bytes((code,)) + tail, 0).code
    yield bytes.fromhex("dd fd dd fd 36 05 77")


def test_conformance():
    seen = conform(Z80, _encodings())
    assert Z80.register_bytes == REGISTERS.size
    assert {"LOAD", "STORE", "CALL", "RETURN", "BRANCHIND", "CBRANCH", "INT_MULT"} <= set(seen)


@pytest.mark.parametrize("data", ("", "dd", "dd cb 05", "cd 01", "dd fd dd fd 36 05"))
def test_truncated(data):
    with pytest.raises(Truncated):
        PROVIDER.effects(_site(0), bytes.fromhex(data))
