"""Bounded reference replay using the independent z80 emulator."""

from dataclasses import dataclass, field

from z80 import HL, Z80Machine

from .corpus import REGISTERS, STATE, Case


@dataclass(frozen=True, slots=True)
class Result:
    """State at the stop PC and the ordered, full-width port transcript."""

    pc: int
    registers: bytes
    memory: bytes = field(repr=False)
    ports: tuple[tuple[str, int, int], ...]
    steps: int


class Machine(Z80Machine):
    """The emulator with its registers and interrupt state as one provider register file."""

    @property
    def int_mode(self) -> int:
        return self._Z80State__int_mode[0]

    @int_mode.setter
    def int_mode(self, value: int) -> None:
        self._Z80State__int_mode[0] = value

    @property
    def registers(self) -> bytes:
        return REGISTERS.pack(*(getattr(self, name) for name in STATE))

    @registers.setter
    def registers(self, data: bytes) -> None:
        for name, value in zip(STATE, REGISTERS.unpack(data), strict=True):
            setattr(self, name, value)


def run(case: Case) -> Result:
    """Count each block repeat separately and consume index prefixes with their opcode."""
    cpu = Machine()
    cpu.pc = case.entry
    cpu.memory[:] = case.memory
    cpu.registers = case.registers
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
    return Result(cpu.pc, cpu.registers, bytes(cpu.memory), tuple(ports), steps)
