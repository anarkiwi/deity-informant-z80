"""Check the emitted IR against pinned SingleStepTests Z80 v1 JSON files."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from urllib.request import urlopen

from deity_informant_ir import Address, Site
from tqdm import tqdm

from deity_informant_z80 import Z80
from .evaluator import Bus, execute

_REV = "ebe1875d48f374bcfd4b505d8eb8ee751568b5f7"
_URL = f"https://raw.githubusercontent.com/SingleStepTests/z80/{_REV}/v1/"
_ORIGINAL = (
    set(range(0x40, 0x80)) - {0x76}
    | set(range(6, 0x40, 8))
    | set(range(1, 0x40, 16))
    | set(range(3, 0x40, 16))
    | {0, 0x10, 0x18, 0x32, 0x3A, 0xCD, 0xC9, 0xD3, 0xDB}
)


def files(group):
    if group == "original":
        return [f"{code:02x}" for code in sorted(_ORIGINAL)]
    if group == "all":
        return [
            name
            for prefix in ("base", "cb", "ed", "dd", "fd", "ddcb", "fdcb")
            for name in files(prefix)
        ]
    if group == "ed":
        codes = [*range(0x40, 0x80), *range(0xA0, 0xC0)]
        codes = [
            c
            for c in codes
            if (c < 0x80 and c % 8 <= 6)
            or (c >= 0xA0 and c % 8 < 4)
            or c in (0x47, 0x57, 0x67, 0x6F)
        ]
    elif group.endswith("cb"):
        codes = range(256)
    else:
        codes = sorted(set(range(256)) - {0x76, 0xCB, 0xDD, 0xED, 0xFD})
    prefix = {"base": "", "ddcb": "dd cb __ ", "fdcb": "fd cb __ "}.get(group, group + " ")
    return [f"{prefix}{code:02x}" for code in codes]


def _fetch(cache, name):
    path = cache / f"{name}.json"
    if not path.exists():
        with urlopen(_URL + quote(path.name), timeout=30) as response:
            payload = response.read()
        with NamedTemporaryFile(dir=cache, delete=False) as temp:
            temp.write(payload)
        Path(temp.name).replace(path)
    return path


def _registers(state):
    return bytearray(
        struct.pack(
            "<8B7H4B",
            *(state[key] for key in "facbedlh"),
            *(state[key] for key in ("sp", "ix", "iy", "af_", "bc_", "de_", "hl_")),
            *(state[key] for key in ("i", "im", "iff1", "iff2")),
        )
    )


def check(test):
    initial, final = test["initial"], test["final"]
    ram = dict(initial["ram"])
    start = initial["pc"]
    data = bytes(ram.get((start + i) & 65535, 0) for i in range(4))
    ins = Z80.effects(Site(Address("m", start), "flat", 0), data)
    registers = _registers(initial)
    io = test.get("ports", [])
    bus = Bus(incoming=io[0][1] if io else None)
    pc = execute(ins, registers, ram, bus)
    expected = _registers(final)
    registers[0] &= 0xD7
    expected[0] &= 0xD7
    assert pc == final["pc"], (test["name"], pc, final["pc"])
    assert registers == expected, (test["name"], registers.hex(), expected.hex())
    assert ram == dict(final["ram"]), (test["name"], ram, final["ram"])
    assert bus.ports == [("in", at) if rw == "r" else ("out", at, data) for at, data, rw in io], (
        test["name"],
        bus.ports,
        io,
    )
    cycles = [(at, pins) for at, _, pins in test["cycles"] if pins != "----"]
    assert bus.trace == cycles, (test["name"], bus.trace, cycles)


def main():
    if not __debug__:
        raise RuntimeError("vector checking needs assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "group",
        nargs="?",
        default="original",
        choices=("original", "base", "cb", "ed", "dd", "fd", "ddcb", "fdcb", "all"),
    )
    parser.add_argument("--cache", type=Path, default=Path("build/vectors"))
    parser.add_argument(
        "--opcode", action="append", help='select a file within the group, e.g. "ed b0"'
    )
    args = parser.parse_args()
    cache = args.cache / _REV
    cache.mkdir(parents=True, exist_ok=True)
    names = files(args.group)
    if args.opcode:
        if not set(args.opcode) <= set(names):
            parser.error("unknown opcode in group")
        names = args.opcode
    total = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = pool.map(lambda name: _fetch(cache, name), names)
        for path in tqdm(paths, total=len(names), unit="file"):
            vectors = json.loads(path.read_bytes())
            if len(vectors) != 1000:
                raise ValueError(f"incomplete vector file {path}")
            for test in vectors:
                check(test)
            total += len(vectors)
    print(f"{total:,} vectors passed at {_REV}")


if __name__ == "__main__":
    main()
