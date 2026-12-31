# Z80 routine corpus

Each case is a bounded call over a flat 16-bit address space. A return to
`case.stop` ends execution. The caller supplies initial register pairs, a memory
image containing the code and return address, and an exact input byte stream.
The only external effects are port transfers. No ROM, firmware or device model
is required.

## Run

Install development dependencies with `pip install -e '.[dev]'`. The synthetic
cases run offline. For the full corpus, install the system packages `gcc`,
`libc6-dev`, `pasmo` and `sdcc`, then build the cache once.

```sh
export Z80_CORPUS="$PWD/build/corpus"
python -m deity_informant_z80.corpus "$Z80_CORPUS"
pytest tests/test_corpus.py -n auto --dist=worksteal
```

Only the preparation command downloads source. With `Z80_CORPUS` set, missing
cache files fail the tests. Without it, pytest skips the SDCC and ZX0 tests.

## Progression

| Generator | Workload | Output check |
| --- | --- | --- |
| `synthetic()` | Wrapping instruction fetch, immediate I/O, zero and nonzero loop counts, conditional subroutine calls across a wrapping stack | Byte stream, ordered 16-bit ports, modular negation |
| `synthetic()` | Alternate registers and indexed SET with signed displacements, overlapping LDIR and LDDR | Bit masks and propagated bytes |
| `synthetic()` | Indirect jump through a RAM table, writes to a later opcode or operand | Selected arithmetic result and patched loop output |
| `stateful()`, included in `synthetic()` | One initializer and repeated calls to a second entry in the same image | Accumulating byte with wrap, RAM carried between calls |
| `sdcc(path)` | C prefix sum and insertion sort over length-prefixed byte arrays, compiled without startup code or a runtime library | Python prefix sums modulo 256 and sorted bytes |
| `zx0(path)` | Standard, backwards and self-modifying turbo decoders on literals, runs and repeated spans | Original decompressed bytes |

The SDCC functions take the buffer pointer in HL under `__sdcccall(1)`.
The fixture builder checks the archive SHA-256 for a [pinned ZX0 revision](https://github.com/einar-saukas/ZX0/tree/ecde3a2ae05061fe06469ed46df81a33b7de7d86)
before extracting it, builds its C compressor and assembles its decoder
sources with Pasmo. Generated code and compressed streams stay in the cache.

## Reference replay

```python
from deity_informant_z80.corpus import synthetic
from deity_informant_z80.reference import run

for case in synthetic():
    result = run(case)
    start, data = case.expected
    assert result.memory[start : start + len(data)] == data
```

Code starts at `case.origin`, wraps modulo 65536 and can have an interior
`case.entry`. Register bytes follow [the provider layout](provider.md).
The independent `z80` emulator returns final PC, register bytes, all RAM,
the ordered `("in" | "out", port, value)` transcript and the instruction count.
Index prefixes belong to the following instruction. A repeating block operation
counts once per iteration. Replay rejects exhausted or unused inputs and raises
`TimeoutError` if the case exceeds its instruction budget.
