"""Bounded reference replay using the independent z80 emulator."""

from dataclasses import dataclass, field

from z80 import HL, Z80Machine

from .corpus import REGISTERS, Case
from .provider import PAIRS


@dataclass(frozen=True, slots=True)
class Result:
    """State at the stop PC and the ordered, full-width port transcript."""

    pc: int
    registers: bytes
    memory: bytes = field(repr=False)
    ports: tuple[tuple[str, int, int], ...]
    steps: int


def run(case: Case) -> Result:
    """Count each block repeat separately and consume index prefixes with their opcode."""
    cpu = Z80Machine()
    cpu.pc = case.entry
    cpu.memory[:] = case.memory
    for name, value in zip(PAIRS, REGISTERS.unpack(case.registers), strict=True):
        setattr(cpu, name, value)
    ports = []
    inputs = iter(case.inputs)
    missing = False

    def read(port):
        nonlocal missing
        value = next(inputs, None)
        if value is None:
            missing = True
            return 0
        ports.append(("in", port, value))
        return value

    cpu.set_input_callback(read)
    cpu.set_output_callback(lambda port, value: ports.append(("out", port, value)))
    steps = 0
    while cpu.pc != case.stop:
        if steps >= case.limit:
            raise TimeoutError(f"{case.name} exceeded instruction limit at {cpu.pc:04x}")
        steps += 1
        for _ in range(65536):
            cpu.ticks_to_stop = 1
            cpu.run()
            if cpu.index_rp_kind is HL:
                break
        else:
            raise ValueError("unterminated index prefixes")
        if missing:
            raise ValueError(f"{case.name} exhausted port inputs")
    if next(inputs, None) is not None:
        raise ValueError(f"{case.name} left unused port inputs")
    registers = REGISTERS.pack(*(getattr(cpu, name) for name in PAIRS))
    return Result(cpu.pc, registers, bytes(cpu.memory), tuple(ports), steps)
