"""Host output contracts for complete routines."""

from dataclasses import replace
import os
from pathlib import Path

import pytest

from deity_informant_z80 import _fixtures
from deity_informant_z80.corpus import REGISTERS, generated, libc, sdcc, stateful, synthetic, zx0
from deity_informant_z80.reference import run


def _check(case):
    result = run(case)
    assert result.pc == case.stop
    assert REGISTERS.unpack(result.registers)[4] == REGISTERS.unpack(case.registers)[4] + 2
    address, expected = case.expected
    assert result.memory[address : address + len(expected)] == expected
    return result


@pytest.mark.parametrize("case", tuple(synthetic()), ids=lambda case: case.name)
def test_generated(case):
    result = _check(case)
    if case.name.startswith("stream-"):
        ports = []
        accumulator = 0x40
        for value in case.inputs:
            ports.extend((("in", accumulator << 8, value), ("out", value << 8, value)))
            accumulator = value
        assert result.ports == tuple(ports)
        assert result.steps == 2 + 5 * len(case.inputs)
    else:
        assert not result.ports
    if "-set-" in case.name:
        assert result.steps == 6
        assert result.registers[14:16] == case.registers[:2]
        assert result.memory[0x4000] == case.expected[1][0]


def test_replay_limits():
    stream = next(synthetic())
    with pytest.raises(TimeoutError, match="instruction limit"):
        run(replace(stream, limit=1))
    with pytest.raises(ValueError, match="exhausted"):
        run(replace(stream, inputs=b""))
    with pytest.raises(ValueError, match="unused"):
        run(replace(stream, inputs=b"ab"))
    with pytest.raises(ValueError, match="prefixes"):
        run(replace(stream, memory=b"\xdd" * 65536))


def test_successive_entries():
    calls = stateful()
    init = next(calls)
    result = _check(init)
    for step in calls:
        assert step.origin == init.entry < step.entry
        assert step.memory == result.memory
        result = _check(replace(step, memory=result.memory))


def test_reject_changed_source(tmp_path, monkeypatch):
    source = tmp_path / "source.tar.gz"
    source.write_bytes(b"unverified archive")
    monkeypatch.setattr(_fixtures, "_URL", source.as_uri())
    cache = tmp_path / "cache"
    with pytest.raises(ValueError, match="checksum"):
        _fixtures.prepare(cache, 0, (), {})
    assert not list(cache.iterdir())


@pytest.fixture(name="cache")
def fixture_cache():
    if "Z80_CORPUS" not in os.environ:
        pytest.skip("set Z80_CORPUS to the prepared cache")
    return Path(os.environ["Z80_CORPUS"])


def test_sdcc(cache):
    for case in sdcc(cache):
        result = _check(case)
        assert not result.ports
        assert result.memory[case.origin : case.origin + len(case.code)] == case.code


def test_zx0(cache):
    for case in zx0(cache):
        result = _check(case)
        after = result.memory[case.entry : case.entry + len(case.code)]
        assert (after != case.code) == case.name.startswith("zx0-turbo-")
        assert not result.ports


def _check_strcmp(case, result):
    _, _, left, right, *_ = REGISTERS.unpack(case.registers)
    af, _, cursor, hl, *_ = REGISTERS.unpack(result.registers)
    a = case.memory[left : case.memory.index(0, left)]
    b = case.memory[right : case.memory.index(0, right)]
    index = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    assert cursor == left + index
    assert bool(af & 1) == (a < b)
    assert bool(af & 64) == (a == b)
    assert hl >> 8 == af >> 8 == (case.memory[left + index] - case.memory[right + index]) & 255


def test_libc(cache):
    for case in libc(cache):
        result = _check(case)
        assert not result.ports
        _, count, dst, src, *_ = REGISTERS.unpack(case.registers)
        af, remaining, end, hl, *_ = REGISTERS.unpack(result.registers)
        if case.name.startswith("libc-strlen-"):
            assert hl == case.memory.index(0, src) - src
            assert remaining == 65535 - hl
            assert bool(af & 64) == (hl == 0)
        elif case.name.startswith("libc-strcmp-"):
            _check_strcmp(case, result)
        else:
            assert hl == dst
            assert end == dst + (count if dst != src else 0)
            assert remaining == (count if dst == src else 0)
            assert not af & 1


@pytest.mark.parametrize(("seed", "depth"), [(0, 1), (1, 4), (12345, 60)])
def test_equivalent_programs(seed, depth):
    cases = tuple(generated(seed, depth))
    assert cases == tuple(generated(seed, depth))
    assert len({c.code for c in cases}) == 4
    assert len({c.expected for c in cases}) == 1
    straight, loop, nested, conditional = results = [_check(c) for c in cases]
    assert len({r.registers for r in results}) == 1
    assert all(not r.ports for r in results)
    start, output = cases[0].expected
    assert output[0] == output[2] != output[1] == output[3]
    data = cases[0].memory[start : start + len(output)]
    assert loop.steps == straight.steps + 1 + len(data)
    assert nested.steps == loop.steps + 4 * len(data)
    assert conditional.steps == nested.steps + len(data) - 2 * sum(x < 128 for x in data)


def test_generator_parameters():
    assert all(a.code != b.code for a, b in zip(generated(0), generated(1), strict=True))
    for seed, depth in ((-1, 1), (1, 0), (1, 61)):
        with pytest.raises(ValueError):
            list(generated(seed, depth))
