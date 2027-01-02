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
python tools/corpus.py "$Z80_CORPUS"
pytest tests/test_corpus.py -n auto --dist=worksteal
```

Only the preparation command downloads source. With `Z80_CORPUS` set, missing
cache files fail the tests. Without it, pytest skips the SDCC, z88dk and ZX0 tests.

## Progression

| Generator | Workload | Output check |
| --- | --- | --- |
| `synthetic()` | Wrapping instruction fetch, immediate I/O, zero and nonzero loop counts, conditional subroutine calls across a wrapping stack | Byte stream, ordered 16-bit ports, modular negation |
| `synthetic()` | Alternate registers and indexed SET with signed displacements, overlapping LDIR and LDDR | Bit masks and propagated bytes |
| `synthetic()` | Indirect jump through a RAM table, writes to a later opcode or operand | Selected arithmetic result and patched loop output |
| `stateful()`, included in `synthetic()` | One initializer and repeated calls to a second entry in the same image | Accumulating byte with wrap, RAM carried between calls |
| `generated(seed, depth)` | Equivalent straight-line, loop, nested call and conditional call programs | Byte transform and complete return registers |
| `sdcc(path)` | C prefix sum and insertion sort over length-prefixed byte arrays, compiled without startup code or a runtime library | Python prefix sums modulo 256 and sorted bytes |
| `libc(path)` | z88dk `strlen`, `strcmp`, `memcpy` and `memmove` | String lengths, byte comparisons, register and flag results, copies with guarded destinations |
| `zx0(path)` | Standard, backwards and self-modifying turbo decoders on literals, runs and repeated spans | Original decompressed bytes |

The SDCC functions take the buffer pointer in HL under `__sdcccall(1)`.
The [fixture builder](../tools/corpus.py) is not part of the installed package. It
resolves the sources in `tools/fixtures.toml` through
[pyfixturecache](https://github.com/anarkiwi/pyfixturecache), which checks the archive
and each file of a [pinned ZX0 revision](https://github.com/einar-saukas/ZX0/tree/ecde3a2ae05061fe06469ed46df81a33b7de7d86)
against its SHA-256. It then builds the C compressor and assembles the decoder
sources with Pasmo. Generated code and compressed streams stay in the cache.

## Composed programs

`generated(seed=0, depth=4)` uses a local random stream seeded by a non-negative
integer. It chooses input bytes, arithmetic and XOR operations, and their
immediate operands. Depth controls the number of operations per byte. The
signed displacement of `DJNZ` permits depths from 1 through 60.

Each of four programs clears the high bit of every input byte, applies the
same operations modulo 256 and writes the result in place. The first unrolls
the work. The next uses a counted loop. The third calls a subroutine that
calls a masking helper. The fourth checks the sign and calls a helper only
for bytes with the high bit set. The inputs exercise both paths. A Python
model supplies the expected buffer. Tests also compare all register bytes
across the four forms. The different call sites leave distinct return
addresses below the restored stack pointer.

## z88dk libc

The manifest also pins the SHA-256 of each of the [z88dk string routines](https://github.com/z88dk/z88dk/tree/b6da0b9a269d03ead7de48cc7a427172ccfceec0/libsrc/string/z80).
Pasmo selects the Z80 path with unrolling disabled. The builder removes section
and linkage directives, supplies the configuration symbols and expands
`ld hl,de` to `ld h,d` followed by `ld l,e` per the [z88dk encoding tests](https://github.com/z88dk/z88dk/blob/b6da0b9a269d03ead7de48cc7a427172ccfceec0/src/z80asm/dev/cpu/cpu_test_z80_ok.asm).
The `memmove` image includes `memcpy` for its shared entry points.

Each call starts directly at the routine's register entry. For `strlen` and
`strcmp`, `case.expected` covers the unchanged input and the tests check the
return registers separately. The comparison checks the first differing byte,
carry and zero flags for unsigned input including high-bit bytes. Copy cases
check the destination pointer, remaining count and the entire test region.
The overlap oracle takes a snapshot of the source before copying.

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
