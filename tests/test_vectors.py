"""Independent checks of sparse state, active bus phases and vector selection."""

from fixturecache import Manifest
import pytest

from .vectors import MANIFEST, check, files


def test_file_groups():
    names = files("all")
    assert len(names) == len(set(names)) == 1597
    assert len(files("original")) == 88
    assert set(files("original")) < set(files("base"))
    assert {"db", "ed b0", "fd cb __ 46", "dd 21"} <= set(names)
    pinned = Manifest.load(MANIFEST)
    assert set(pinned) == set(names)
    assert {entry.filename for entry in pinned.values()} == {f"{name}.json" for name in names}


def test_vector_input():
    initial = dict.fromkeys("afbcdehl", 0)
    initial.update(
        pc=0xFFFF,
        sp=0,
        ix=0,
        iy=0,
        af_=0,
        bc_=0,
        de_=0,
        hl_=0,
        i=0,
        im=0,
        iff1=0,
        iff2=0,
        a=0x44,
        ram=[[65535, 0xDB], [0, 0x20]],
    )
    vector = {
        "name": "wrapping IN",
        "initial": initial,
        "final": dict(initial, pc=1, a=0x75),
        "ports": [[0x4420, 0x75, "r"]],
        "cycles": [
            [65535, None, "r-m-"],
            [None, None, "----"],
            [0, None, "r-m-"],
            [0x4420, None, "r--i"],
        ],
    }
    check(vector)
    vector["final"]["a"] ^= 1
    with pytest.raises(AssertionError, match="wrapping IN"):
        check(vector)
    vector["final"]["a"] ^= 1
    vector["cycles"].reverse()
    with pytest.raises(AssertionError, match="wrapping IN"):
        check(vector)
