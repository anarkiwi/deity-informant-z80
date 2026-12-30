"""A wrapping copy loop through the IR codec and the generic dataflow solver."""

from hashlib import sha256
import json

import deity_informant_ir as ir
from deity_informant_analysis import Graph, solve
from deity_informant_analysis.lattice import Bits

from deity_informant_z80 import Z80


def _decode_loop():
    # LD BC,0300h / LD HL,4000h / LD A,(HL) / OUT (34h),A / INC HL / DJNZ -6 / RET
    code = bytes.fromhex("01 00 03 21 00 40 7e d3 34 23 10 fa c9")
    image = sha256(code).hexdigest()
    instructions = []
    edges = []
    offset = 0

    def site(pc):
        return ir.Site(ir.Address("m", pc), "flat", 7)

    while offset < len(code):
        ins = Z80.effects(site((0xFFFF + offset) & 65535), code[offset:])
        instructions.append(ins)
        offset += sum(span.length for span in ins.bytes)
        last = ins.operations[-1]
        if last.opcode == ir.Opcode.RETURN:
            edges.append(
                ir.Edge(
                    source=ins.site, ordinal=0, transfer="return", reason="stack target", context=()
                )
            )
        else:
            edges.append(
                ir.Edge(
                    source=ins.site, ordinal=0, transfer="branch", target=site(last.aux), context=()
                )
            )
            if last.opcode == ir.Opcode.CBRANCH:
                edges.append(
                    ir.Edge(
                        source=ins.site,
                        ordinal=1,
                        transfer="fall",
                        target=site((0xFFFF + offset) & 65535),
                        context=(),
                    )
                )
    scope = ir.Scope(
        "z80",
        image,
        (ir.State("initial", image),),
        (ir.Entry(instructions[0].site.pc, ()),),
        (),
        (),
        "flat",
        "port",
        "entry",
        "disabled",
        ir.Finite((1,)),
    )
    return ir.Snapshot(
        version=ir.VERSION,
        scope=scope,
        graph=ir.Graph(
            sha256(b"z80-loop-v1" + code).hexdigest(), tuple(instructions), tuple(edges)
        ),
        evidence=(),
        results=(),
        correspondence=(),
    )


def test_round_trip():
    snapshot = _decode_loop()
    wire = ir.encode(snapshot)
    restored = ir.decode(wire)
    assert restored == snapshot
    assert ir.encode(restored) == wire
    assert json.loads(wire)["scope"]["cpu"] == "z80"
    pair, _, load, out, *_ = restored.graph.instructions
    assert pair.bytes == (ir.Span(ir.Address("m", 65535), 1), ir.Span(ir.Address("m", 0), 2))
    assert pair.operations[0].inputs[0].origins == (ir.Address("m", 0), ir.Address("m", 1))
    assert [(a.direction, a.operation, a.ordinal) for a in load.accesses] == [
        ("fetch", 0, 0),
        ("read", 0, 1),
    ]
    port = out.accesses[-1]
    assert port.base == ir.Address("io", 0x34)
    assert port.role == "port" and port.index == out.operations[1].output
    assert port.address == out.operations[2].output


def _register_mask(value):
    if value is None or value.space != "r":
        return 0
    return ((1 << value.width) - 1) << value.offset


def _live_before(graph):
    successors = {ins.site: [] for ins in graph.instructions}
    for edge in graph.edges:
        if edge.target is not None:
            successors[edge.source].append(edge.target)
    nodes = {ins.site: ins.operations for ins in graph.instructions}
    start, ret = graph.instructions[0].site, graph.instructions[-1].site

    def transfer(node, live):
        for op in reversed(nodes[node]):
            live &= ~_register_mask(op.output)
            for value in op.inputs:
                live |= _register_mask(value)
        return [(None, live)]

    flow = Graph(nodes, successors, [start])
    result = solve(flow, Bits(), transfer, {ret: 0}, direction="backward")
    return {
        node: set(Bits.members(transfer(node, live_after)[0][1]))
        for node, live_after in result.IN.items()
    }


def test_live_register_bytes():
    graph = ir.decode(ir.encode(_decode_loop())).graph
    start, pointer, load, out, advance, count, ret = (ins.site for ins in graph.instructions)
    stack = {8, 9}
    loop = {3, 6, 7} | stack
    assert _live_before(graph) == {
        start: stack,
        pointer: {3} | stack,
        load: loop,
        out: {1} | loop,
        advance: loop,
        count: loop,
        ret: stack,
    }
