"""Build the SDCC, z88dk and ZX0 corpus binaries from the sources pinned in fixtures.toml."""

import argparse
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from fixturecache import Cache, Manifest
from tqdm import tqdm

from deity_informant_z80.corpus import ENTRY, PAYLOADS, VARIANTS

_MANIFEST = Path(__file__).with_name("fixtures.toml")
_LIBC = ("strlen", "strcmp", "memcpy", "memmove")
_Z80_CONFIG = b"""__CPU_GBZ80__ EQU 0
__CPU_INTEL__ EQU 0
__CLIB_OPT_UNROLL EQU 0
__CLIB_OPT_UNROLL_MEMCPY EQU 0
"""
_C = {
    "prefix": """
        unsigned char acc = 0;
        while (n--) {
            acc += *p;
            *p++ = acc;
        }
    """,
    "sort": """
        for (unsigned char i = 1; i < n; ++i) {
            unsigned char j = i;
            unsigned char value = p[i];
            while (j && p[j - 1] > value) {
                p[j] = p[j - 1];
                --j;
            }
            p[j] = value;
        }
    """,
}


def _assemble(workspace, output, source):
    asm = workspace / "routine.asm"
    asm.write_bytes(f"org {ENTRY}\n".encode() + source)
    subprocess.run(["pasmo", "--bin", asm, output], check=True, timeout=30)


def _pasmo_libc(source):
    """Flatten z88dk sections and expand its register-pair pseudo-instruction."""
    directives = (b"SECTION ", b"PUBLIC ", b"EXTERN ", b'INCLUDE "config_private.inc"')
    lines = (line for line in source.splitlines() if not line.lstrip().startswith(directives))
    return b"\n".join(lines).replace(b"ld hl,de", b"ld h,d\n   ld l,e") + b"\n"


def _build_libc(workspace, directory):
    sources = {name: _pasmo_libc((workspace / f"asm_{name}.asm").read_bytes()) for name in _LIBC}
    for name, source in tqdm(sources.items(), desc="Assembling z88dk libc"):
        if name == "memmove":
            source += sources["memcpy"]
        _assemble(workspace, directory / f"{name}.bin", _Z80_CONFIG + source)


def _compile_c(workspace, directory):
    for name, body in tqdm(_C.items(), desc="Compiling C kernels"):
        source = "void kernel(unsigned char *p) { unsigned char n = *p++;" + body + "}\n"
        (workspace / "kernel.c").write_text(source, encoding="ascii")
        subprocess.run(
            [
                "sdcc",
                "-mz80",
                "--no-std-crt0",
                "--nostdlib",
                "--code-loc",
                str(ENTRY),
                "--sdcccall",
                "1",
                "kernel.c",
            ],
            cwd=workspace,
            check=True,
            timeout=30,
        )
        subprocess.run(
            ["makebin", "-p", "-o", str(ENTRY), "kernel.ihx", directory / f"{name}.bin"],
            cwd=workspace,
            check=True,
            timeout=30,
        )


def _build_zx0(workspace, directory):
    compressor = workspace / "zx0"
    subprocess.run(
        ["cc", "-o", compressor, "zx0.c", "optimize.c", "compress.c", "memory.c"],
        cwd=workspace,
        check=True,
        timeout=60,
    )
    for variant in tqdm(VARIANTS, desc="Assembling ZX0"):
        source = (workspace / f"dzx0_{variant}.asm").read_bytes()
        _assemble(workspace, directory / f"{variant}.bin", source)
    for name, data in tqdm(PAYLOADS.items(), desc="Compressing input pairs"):
        raw = workspace / name
        raw.write_bytes(data)
        for suffix, options in (("", []), ("_back", ["-b"])):
            subprocess.run(
                [compressor, "-f", *options, raw, directory / f"{name}{suffix}.zx0"],
                check=True,
                timeout=30,
            )


def prepare(directory: Path):
    """Resolve every pinned source, then build C kernels, libc routines and ZX0 pairs."""
    cache = Cache()
    sources = [
        (entry.filename, cache.resolve(entry))
        for entry in tqdm(Manifest.load(_MANIFEST).values(), desc="Resolving pinned sources")
    ]
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as workspace:
        workspace = Path(workspace)
        for filename, path in sources:
            shutil.copyfile(path, workspace / filename)
        _compile_c(workspace, directory)
        _build_libc(workspace, directory)
        _build_zx0(workspace, directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    prepare(parser.parse_args().directory)
