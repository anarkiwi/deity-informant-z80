# Z80 instruction effects

`Z80` subclasses the IR `Provider` and declares `name`, `register_bytes`, `fetch_bytes`
and `address_bits`. `fetch_bytes` covers every encoding without a repeated prefix.
`Z80.effects(site, data)` implements the IR v1 `InstructionEffects` protocol.
Supply consecutive bytes in fetch order, including any wrapping tail at
address zero. The provider consumes one instruction and preserves the site's
mapping and variant. A missing opcode or truncated operand raises the IR's
`Truncated`, a `ValueError`, and an instruction longer than the address space
or an out-of-range PC raises `ValueError`. Unsupported instructions raise
`NotImplementedError`.

## Supported encodings

| Family | Coverage |
| --- | --- |
| Base | All ordinary opcodes except HALT. CB, ED, DD and FD introduce further bytes. |
| CB | Rotates, shifts including SLL, BIT, RES and SET |
| DD, FD | IX and IY operations, index halves and signed displacements. Repeated prefixes select the last index register. ED ignores an index prefix. |
| DD CB d, FD CB d | Indexed bit operations, including register copies from read-modify-write instructions |
| ED | IN and OUT through BC, ADC/SBC HL, absolute word loads and stores, NEG, RRD, RLD, IM, RETI, RETN, LD between A and I, block transfers, block comparisons and block I/O |

The projection covers the primary and alternate pairs, SP, IX, IY, PC,
I, the interrupt mode and enable flags, documented flags, RAM and ports. It
excludes interrupt acceptance, refresh (so LD between A and R), internal
state such as WZ and Q, cycle timing and exact undocumented flag behavior.
Code that depends on bits 3 and 5 of F can observe differences via PUSH AF.
The [Zilog Z80 CPU User Manual](https://www.zilog.com/docs/z80/um0080.pdf)
describes the documented instruction set.

## IR conventions

* Values use byte offsets. The little-endian register space `r` stores AF,
  BC, DE, HL, SP, IX, IY, AF′, BC′, DE′ and HL′ in that order, then the bytes
  I, interrupt mode, IFF1 and IFF2. The first
  bytes are F, A, C, B. A write to B changes the high byte of BC and
  preserves C. Temporaries in `u` have the same byte order and are local to
  an instruction. Constants use `c`. Immediate values and displacements
  retain their source-byte addresses.
* Addresses wrap modulo 65536. Fetch spans split at zero. Fetches precede
  data accesses in operation and ordinal order. Data and stack accesses use
  memory `m`. CALL and PUSH write high byte first. RET and POP read low
  byte first.
* Port accesses have role `port` and an `io` base. Immediate port operations
  use the incoming A for the high byte and the operand for the low byte.
  Register port operations use the full BC value. Select the bus from the
  access record even when a RAM byte has the same numeric address.
* BRANCH, CBRANCH and CALL use `aux` for the destination. A false CBRANCH
  continues with the next operation or, at the end of an instruction, the
  following PC. Conditional calls and returns branch to the following PC
  before any stack accesses if the condition fails. CALL's input holds
  the saved address. BRANCHIND and RETURN transfer directly to their input.
* DI, EI, IM, RETI and RETN only update the interrupt state. A host that
  delivers interrupts reads it between instructions, and delays them by one
  instruction after EI.
* Block operations perform one iteration. A continuing repeat transfers
  back to the ED byte. Re-fetching allows code writes between iterations.

## Verification

The [instruction tests](../tests/test_provider.py) check the provider with the IR's
conformance suite, run the emitted operations on the IR's reference interpreter and
compare them with the independent [z80](https://pypi.org/project/z80/) emulator. They
exercise each instruction family with complementary incoming flags, index
and register aliases and a wrapping fetch. The [loop test](../tests/test_pipeline.py)
round-trips a graph through the shared IR codec and uses the generic
[analysis solver](https://github.com/anarkiwi/deity-informant-analysis)
to track liveness by register byte. See the [routine corpus](corpus.md)
for complete programs.

After installing the development dependencies, run the optional vector
checks from the checkout.

```sh
python -m tests.vectors                       # original 88 encodings
python -m tests.vectors ed --opcode 'ed b0'   # LDIR
python -m tests.vectors ddcb                  # indexed CB through IX
python -m tests.vectors all                   # all supported files
```

The [runner](../tests/vectors.py) resolves the selected
[SingleStepTests Z80 v1 files](https://github.com/SingleStepTests/z80/tree/ebe1875d48f374bcfd4b505d8eb8ee751568b5f7/v1)
through [pyfixturecache](https://github.com/anarkiwi/pyfixturecache), which checks each
download against its SHA-256 in `tests/vectors.toml` and keeps it under `build/vectors`.
`python -m tools.pin_vectors <commit>` rewrites the pins for another revision. The files
are emulator-generated and MIT-licensed. Checks compare PC, register bytes
with F masked to D7h, sparse RAM, port transactions and the sequence of
memory and I/O addresses and directions. The runner ignores idle and
refresh cycles. Available groups are `original`, `base`, `cb`, `ed`, `dd`,
`fd`, `ddcb`, `fdcb` and `all`.
