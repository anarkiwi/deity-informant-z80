# Z80 instruction effects

`Z80.effects(site, data)` implements the IR v1 `InstructionEffects` protocol.
Supply consecutive bytes in fetch order, including any wrapping tail at address
zero. The provider consumes one instruction and preserves the site's mapping
and variant. A missing opcode, truncated operand or out-of-range PC raises
`ValueError`. Other opcodes, including all prefixes and HALT, raise
`NotImplementedError`.

## Supported encodings

| Instructions | Base opcodes | Effects |
| --- | --- | --- |
| NOP | 00 | Fall through |
| LD dd,nn | 01, 11, 21, 31 | Little-endian immediate into BC, DE, HL or SP |
| INC dd | 03, 13, 23, 33 | Increment a pair modulo 65536 |
| LD r,n | 06 through 3E in steps of 8 | Immediate into a byte register or (HL) |
| LD r,r' | 40 through 7F except 76 | Register copy or one access through HL |
| LD (nn),A and LD A,(nn) | 32, 3A | Absolute memory transfer |
| JR e, DJNZ e | 18, 10 | Signed displacement from the following PC. DJNZ first decrements B modulo 256 and tests the result. |
| CALL nn, RET | CD, C9 | Push the following PC high byte first or pop the destination low byte first |
| OUT (n),A and IN A,(n) | D3, DB | Transfer a byte through the port selected by the incoming A and the immediate low byte |

The [Zilog Z80 CPU User Manual](https://www.zilog.com/docs/z80/um0080.pdf)
defines the instruction semantics. The independent
[z80](https://pypi.org/project/z80/) emulator checks all 88 supported encodings.
Tests require explicit rejection of the remaining 168 base opcodes.

The projection covers AF, BC, DE, HL, SP, PC, RAM and port accesses. These
instructions preserve F. The projection excludes refresh, interrupt handling,
undocumented internal state, bus cycles and timing. The provider implements
instruction effects only. The test evaluator has no public execution API.

## IR conventions

* Values use byte offsets. The little-endian register space `r` lays out
  F, A, C, B, E, D, L, H, SP-low and SP-high at offsets 0 through 9.
  A write of BC covers C and B. A write of B leaves C alone.
  Temporaries in `u` use the same byte order and are local to an instruction.
  Constants use `c`. Immediate values retain their source-byte addresses.
* The PC and stack pointer wrap modulo 65536. Fetch spans split at zero.
  Accesses are ordered by operation and ordinal. Fetches precede the first
  operation's data access, including a read or write at operation zero.
* Data and stack accesses use memory `m`. A port transfer has role `port`
  and an `io` base whose offset is n. Its index is A shifted left eight bits.
  Consumers must select a bus using the access record. The numeric address
  in LOAD or STORE alone cannot distinguish a port from RAM.
* The last operation determines control flow. BRANCH, CBRANCH and CALL use
  `aux` for the destination. An untaken CBRANCH advances by the total length
  of the instruction spans. CALL's input holds the saved address. RETURN
  transfers to its input directly. The stack can cross any page boundary.

## Architecture checks

The [fixture](../tests/test_pipeline.py) serializes a loop that starts at
FFFF, round-trips it through the IR codec and uses the generic
[analysis solver](https://github.com/anarkiwi/deity-informant-analysis)
without its NMOS extra. The graph uses IR sites as node keys. Backwards
liveness tracks overlapping registers with a bit per byte. At loop entry
B and both bytes of HL are live alongside SP. The accumulator becomes live
only after the memory read. The initial pair loads kill the incoming B
and HL bytes.

The shared codec and worklist need no CPU-specific additions for this
fixture. The consumer still needs the register layout, address-space
selection and transfer conventions above. A consumer that indexes registers
as independent scalar slots loses pair aliases. A consumer that wraps a
stack pointer within page one or increments a popped return address changes
Z80 control flow. The NMOS discovery module, whole-program lift, native JIT
and MLIR lowering are outside this test.

## What blocks executable MLIR in DI

The generic worklist accepts this graph. Feeding it to DI's whole-program
compiler requires additional work upstream of the standalone MLIR-to-C
compiler.

1. **Discovery and control flow.** DI's `crates/di-lift/src/lib.rs` plans
   from the NMOS discovery graph. It expects instruction variants, bank
   configurations and page-one stack checks. Add an entry path accepting
   decoded IR sites, transfers and unresolved successors, with a CPU-specific
   strategy for calls, stack guards and deoptimization.
2. **Register storage.** `deity_informant/wholeprog.py` names 6502 register
   indices. Native emission and JIT use that register layout. Provide a
   per-CPU description of register byte ranges and lower partially overlapping
   definitions before scalar optimization. Treating B and BC as unrelated
   values makes this fixture's loop bound incorrect.
3. **Address spaces.** Carry the access identity through the lift and select
   separate memory and port operations when lowering to MLIR. A Z80 port and
   a RAM byte can share an offset. A volatile range in a single memory space
   cannot express that distinction.
4. **Entry and replay.** `deity_informant/cgen/emit.py` and `harness.py`
   assume an accumulator argument and a 6502 stack setup. Supply the initial
   register file, return convention and external effects through the selected
   CPU and host interfaces. A Z80 batch execution service and reference replay
   are still needed to validate emitted modules against machine execution.
