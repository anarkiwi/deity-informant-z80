"""Deterministic whole-routine inputs and independent output contracts."""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import accumulate, product
from operator import add, sub, xor
from pathlib import Path
from random import Random
import struct

from .provider import CONTROL, PAIRS

_ENTRY = 0x2000
_BUFFER = 0x4000
_OUTPUT = 0x8000
_STOP = 0x1234
STATE = PAIRS + CONTROL
REGISTERS = struct.Struct(f"<{len(PAIRS)}H{len(CONTROL)}B")


@dataclass(frozen=True, slots=True)
class Case:  # pylint: disable=too-many-instance-attributes
    """A flat memory image and an exact port input stream for a bounded call."""

    name: str
    code: bytes
    entry: int
    stop: int
    registers: bytes
    memory: bytes = field(repr=False)
    origin: int
    inputs: bytes = b""
    limit: int = 65536
    expected: tuple[int, bytes] | None = None


def _case(name, code, *, entry=_ENTRY, data=b"", expected=None, **pairs):
    pairs.setdefault("sp", 0xF000)
    pairs.setdefault("hl", _BUFFER)
    memory = bytearray(65536)
    for offset, byte in enumerate(code):
        memory[(entry + offset) & 65535] = byte
    memory[_BUFFER : _BUFFER + len(data)] = data
    struct.pack_into("<H", memory, pairs["sp"], _STOP)
    registers = REGISTERS.pack(*(pairs.get(name, 0) for name in STATE))
    return Case(name, code, entry, _STOP, registers, bytes(memory), origin=entry, expected=expected)


def _loops() -> Iterator[Case]:
    for length in (1, 4, 256):
        data = (bytes((0, 0x7F, 0x80, 0xFF)) * 64)[:length]
        count = length % 256
        # LD B,n / IN A,(n) / OUT (n),A / LD (HL),A / INC HL / DJNZ / RET
        stream = _case(
            f"stream-{length}",
            bytes((6, count)) + bytes.fromhex("db 00 d3 00 77 23 10 f8 c9"),
            entry=0xFFFF,
            af=0x4055,
            expected=(_BUFFER, data),
        )
        yield replace(stream, inputs=data)
        # LD A,(HL) / OR A / CALL NZ,negate / LD (HL),A / INC HL / DJNZ / RET
        body = bytes.fromhex("7e b7 c4") + struct.pack("<H", _ENTRY + 10)
        yield _case(
            f"negate-{length}",
            body + bytes.fromhex("77 23 10 f7 c9 ed 44 c9"),
            bc=count << 8,
            sp=1,
            data=data,
            expected=(_BUFFER, bytes(-value & 255 for value in data)),
        )


def _indexed() -> Iterator[Case]:
    # EXX / EX AF,AF' / SET b,(index+d) / LD A,(index+d) / LD (HL),A / RET
    for prefix, index in ((0xDD, "ix"), (0xFD, "iy")):
        for bit, displacement in enumerate((-128, -2, -1, 0, 1, 2, 126, 127)):
            disp = displacement & 255
            code = bytes(
                (0xD9, 8, prefix, 0xCB, disp, 0xC6 | bit << 3, prefix, 0x7E, disp, 0x77, 0xC9)
            )
            yield _case(
                f"{index}-set-{bit}",
                code,
                alt_hl=_OUTPUT,
                af=0x1234,
                alt_af=0xABCD,
                expected=(_OUTPUT, bytes((1 << bit,))),
                **{index: _BUFFER - displacement},
            )


def _dispatch() -> Iterator[Case]:
    # LD E,(HL) / INC HL / LD D,(HL) / EX DE,HL / JP (HL)
    dispatch = bytes.fromhex("5e 23 56 eb e9")
    handlers = (bytes.fromhex("3c"), bytes.fromhex("3d"), bytes.fromhex("cb 3f"))
    code = bytearray(dispatch)
    table = bytearray()
    for handler in handlers:
        table.extend(struct.pack("<H", _ENTRY + len(code)))
        code.extend(handler + bytes.fromhex("32 00 80 c9"))
    for value, slot in product((0, 0x80, 0xFF), range(len(handlers))):
        result = (value + 1, value - 1, value >> 1)[slot] & 255
        yield _case(
            f"dispatch-{slot}-{value}",
            bytes(code),
            data=table,
            hl=_BUFFER + 2 * slot,
            af=value << 8,
            expected=(_OUTPUT, bytes((result,))),
        )


def _patches() -> Iterator[Case]:
    # LD A,(HL) / LD (site),A / XOR A / site: LD A,n / LD (DE),A / INC HL / INC DE / DJNZ
    for kind, site, patch, data, result in (
        ("operand", 6, b"\x3e\x00", b"ABC", b"ABC"),
        ("opcode", 5, b"\x00", b"\x3c\x3d\x3c", b"\x01\xff\x01"),
    ):
        body = bytes.fromhex("7e 32") + struct.pack("<H", _ENTRY + site) + b"\xaf" + patch
        body += bytes.fromhex("12 23 13")
        yield _case(
            f"patch-{kind}",
            body + bytes((0x10, 254 - len(body), 0xC9)),
            data=data,
            de=_OUTPUT,
            bc=len(data) << 8,
            expected=(_OUTPUT, result),
        )


def stateful() -> Iterator[Case]:
    """Initialize one persistent byte, then update it from successive C arguments."""
    init = bytes.fromhex("36 00 c9")
    code = init + bytes.fromhex("7e 81 77 c9")
    yield _case("state-init", code, data=b"\xff", expected=(_BUFFER, b"\x00"))
    value = 0
    for number, delta in enumerate((0x7F, 1, 0x80, 1)):
        before = bytes((value,))
        value = (value + delta) & 255
        step = _case(
            f"state-step-{number}",
            code,
            bc=delta,
            data=before,
            expected=(_BUFFER, bytes((value,))),
        )
        yield replace(step, entry=step.origin + len(init))


def synthetic() -> Iterator[Case]:
    """Generate loops, conditional calls, indexed records and overlapping copies."""
    yield from _loops()
    yield from _indexed()
    yield from _dispatch()
    yield from _patches()
    yield from stateful()
    for backward in (False, True):
        for size in (2, 257):
            start = _BUFFER + size - 1 if backward else _BUFFER
            yield _case(
                f"{'lddr' if backward else 'ldir'}-{size}",
                bytes((0xED, 0xB8 if backward else 0xB0, 0xC9)),
                hl=start,
                de=start - 1 if backward else start + 1,
                bc=size - 1,
                data=bytes(size - 1) + b"Z" if backward else b"Z",
                expected=(_BUFFER, b"Z" * size),
            )


_TRANSFORMS = ((0xC6, add), (0xD6, sub), (0xEE, xor))
_CALL = struct.Struct("<BH")


def _loop_end(body_size):
    # DJNZ back to the first instruction of the body, then RET.
    return struct.pack("<BbB", 0x10, -(body_size + 2), 0xC9)


def _call_after(prefix, suffix, opcode=0xCD):
    target = _ENTRY + len(prefix) + _CALL.size + len(suffix)
    return prefix + _CALL.pack(opcode, target) + suffix


def _forms(count, operations):
    read = b"\x7e"  # LD A,(HL)
    mask = b"\xe6\x7f"  # AND 127
    tail = operations + b"\x77\x23"  # LD (HL),A / INC HL
    step = read + mask + tail
    counter = bytes((6, count))  # LD B,count
    yield "straight", step * count + b"\xc9"
    yield "loop", counter + step + _loop_end(len(step))
    main = _call_after(counter, _loop_end(_CALL.size))
    yield "nested", _call_after(main + read, tail + b"\xc9") + mask + b"\xc9"
    # OR A / CALL M,clear / ... / clear: XOR 128 / RET
    yield "conditional", _call_after(main + read + b"\xb7", tail + b"\xc9", 0xFC) + b"\xee\x80\xc9"


def generated(seed: int = 0, depth: int = 4) -> Iterator[Case]:
    """Compose reversible byte operations after stripping each input's high bit."""
    if seed < 0:
        raise ValueError("seed must be non-negative")
    # The counted loop needs seven fixed bytes and two per immediate operation.
    if not 1 <= depth <= (128 - 7) // 2:
        raise ValueError("depth must be between 1 and 60 for DJNZ")
    rng = Random(seed)
    data = b"\x00\x7f\x80\xff" + rng.randbytes(2)
    output = bytes(value & 127 for value in data)
    operations = bytearray()
    for _ in range(depth):
        opcode, transform = rng.choice(_TRANSFORMS)
        operand = rng.randrange(1, 256)
        operations.extend((opcode, operand))
        output = bytes(transform(value, operand) & 255 for value in output)
    for kind, code in _forms(len(data), bytes(operations)):
        yield _case(
            f"generated-{seed}-{depth}-{kind}",
            code,
            data=data,
            expected=(_BUFFER, output),
        )


_VARIANTS = ("standard", "standard_back", "turbo")
_PAYLOADS = {
    "literal": bytes(range(256)),
    "run": b"A" * 257,
    "mixed": bytes(range(160)) * 2 + b"xyxyxyxy" * 5 + bytes(range(160)),
}


def zx0(directory: Path) -> Iterator[Case]:
    """Read locally built ZX0 decoders and streams, with no network access."""
    for variant in _VARIANTS:
        code = (directory / f"{variant}.bin").read_bytes()
        backward = variant.endswith("_back")
        for name, original in _PAYLOADS.items():
            stream = (directory / f"{name}{'_back' if backward else ''}.zx0").read_bytes()
            yield _case(
                f"zx0-{variant}-{name}",
                code,
                hl=_BUFFER + (len(stream) - 1 if backward else 0),
                de=_OUTPUT + (len(original) - 1 if backward else 0),
                data=stream,
                expected=(_OUTPUT, original),
            )


def sdcc(directory: Path) -> Iterator[Case]:
    """Generate inputs for C kernels on length-prefixed arrays via the SDCC register ABI."""
    for kernel in ("prefix", "sort"):
        code = (directory / f"{kernel}.bin").read_bytes()
        for label, values in (
            ("empty", b""),
            ("single", b"\xff"),
            ("descending", bytes(range(15, -1, -1))),
            ("duplicates", b"\xff\x00\x80\x7f" * 4),
        ):
            length = bytes((len(values),))
            output = (
                bytes(n & 255 for n in accumulate(values))
                if kernel == "prefix"
                else bytes(sorted(values))
            )
            yield _case(
                f"sdcc-{kernel}-{label}",
                code,
                data=length + values,
                expected=(_BUFFER, length + output),
            )


def _copy_cases(directory: Path) -> Iterator[Case]:
    for name in ("memcpy", "memmove"):
        code = (directory / f"{name}.bin").read_bytes()
        for count in (0, 1, 257):
            offsets = (count + 1,) if name == "memcpy" else (-1, 0, 1)
            for delta in offsets:
                src = 2
                dst = src + delta
                size = max(src, dst) + count + 1
                data = bytes(i & 255 for i in range(size))
                result = bytearray(data)
                result[dst : dst + count] = data[src : src + count]
                yield _case(
                    f"libc-{name}-{count}-{delta:+d}",
                    code,
                    data=data,
                    hl=_BUFFER + src,
                    de=_BUFFER + dst,
                    bc=count,
                    expected=(_BUFFER, bytes(result)),
                )


def libc(directory: Path) -> Iterator[Case]:
    """Call pinned z88dk string and memory routines at their register entry points."""
    code = (directory / "strlen.bin").read_bytes()
    for length in (0, 1, 255, 256, 257):
        data = b"x" * length + b"\0!"
        yield _case(f"libc-strlen-{length}", code, data=data, expected=(_BUFFER, data))

    code = (directory / "strcmp.bin").read_bytes()
    strings = (b"", b"a", b"ab", b"\xff")
    for left, right in product(strings, repeat=2):
        data = left + b"\0" + right + b"\0!"
        yield _case(
            f"libc-strcmp-{left.hex()}-{right.hex()}",
            code,
            data=data,
            hl=_BUFFER + len(left) + 1,
            de=_BUFFER,
            expected=(_BUFFER, data),
        )
    yield from _copy_cases(directory)


if __name__ == "__main__":
    import argparse

    from ._fixtures import prepare

    parser = argparse.ArgumentParser(description="Build SDCC, z88dk and ZX0 test fixtures")
    parser.add_argument("directory", type=Path)
    prepare(parser.parse_args().directory, _ENTRY, _VARIANTS, _PAYLOADS)
