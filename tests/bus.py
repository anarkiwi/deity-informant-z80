"""The Z80's memory and port buses under the reference interpreter, with their cycles."""

from dataclasses import dataclass, field

from deity_informant_ir import reference

from deity_informant_z80 import Z80


@dataclass
class Bus:
    """RAM by address, the byte every port read answers, and the port and bus cycles seen."""

    ram: bytearray | dict
    incoming: int | None = 0xA5
    ports: list = field(default_factory=list)
    trace: list = field(default_factory=list)

    def __call__(self, access, address, value=None):
        port = access.role == "port"
        self.trace.append((address, ("r-" if value is None else "-w") + ("-i" if port else "m-")))
        if not port:
            if value is not None:
                self.ram[address] = value
            return self.ram[address]
        self.ports.append(("in", address) if value is None else ("out", address, value))
        return self.incoming if value is None else value

    def execute(self, instruction, data, registers):
        """Check one instruction decoded from ``data`` and run it. Return the next PC."""
        block = reference.check(instruction, data, Z80)
        fetches = (a for a in instruction.accesses if a.direction == "fetch")
        self.trace += [(a.address.offset, "r-m-") for a in fetches]
        return reference.step(block, registers, self, 1 << Z80.address_bits)[0]
