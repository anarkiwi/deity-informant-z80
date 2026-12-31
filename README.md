# Deity Informant Z80

A Python 3.12+ instruction provider for the [Z80 integer instruction set](docs/provider.md).
It emits instructions and ordered access sites in
[Deity Informant IR](https://github.com/anarkiwi/deity-informant-ir).

```sh
pip install -e '.[dev]'
pytest -n auto --dist=worksteal --cov=deity_informant_z80 --cov-fail-under=86
```

```python
from deity_informant_ir import Address, Site
from deity_informant_z80 import Z80

site = Site(Address("m", 0x1000), "flat", 0)
instruction = Z80.effects(site, bytes.fromhex("10 fe"))
assert instruction.operations[-1].aux == 0x1000
```

See [the loop fixture](tests/test_pipeline.py) for a graph, snapshot round trip
and backwards register liveness analysis.

The [machine-independent corpus](docs/corpus.md) includes generated routines,
SDCC kernels, z88dk libc and ZX0 decompression. Install the `reference` extra for
bounded emulator replay. The [provider guide](docs/provider.md) covers
the register projection, unsupported instructions and vector tests.
