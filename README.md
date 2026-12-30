# Deity Informant Z80

A Python 3.12+ instruction provider for a [subset of the Z80](docs/provider.md).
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
