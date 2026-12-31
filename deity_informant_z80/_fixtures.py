"""Build third-party fixtures in an explicit cache outside the installed wheel."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from tqdm import tqdm

_COMMIT = "ecde3a2ae05061fe06469ed46df81a33b7de7d86"
_SHA256 = "f52eef64185c795b9b4080296ba9bc2f5f32fc2c6a1f3f3b264b05d14b08f99a"
_URL = f"https://codeload.github.com/einar-saukas/ZX0/tar.gz/{_COMMIT}"


def _download(url, digest):
    with urlopen(url, timeout=30) as response:
        data = response.read()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"source checksum mismatch for {url}")
    return data


def _sources(directory):
    archive = _download(_URL, _SHA256)
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        source.extractall(directory, filter="data")
    return directory / f"ZX0-{_COMMIT}"


def _assemble(workspace, output, entry, source):
    asm = workspace / "routine.asm"
    asm.write_bytes(f"org {entry}\n".encode() + source)
    subprocess.run(["pasmo", "--bin", asm, output], check=True, timeout=30)


_Z88DK = "b6da0b9a269d03ead7de48cc7a427172ccfceec0"
_LIBC = {
    "strlen": "0f932d15db854b6ccdb65b12470e77efa7062dc926a0df1a7ac66f966c5f205f",
    "strcmp": "3e681c3666a8bf3cca002290c232235e2e83a67da85a3b09912c500eb766f5db",
    "memcpy": "f4ffdf26bdd06f732d88989ecebaea132ed07e721cb9c9eda713b3503c9eb0e0",
    "memmove": "d0457e8e42815fcd278119ae080f4fc0b7d4fbf306dac0ca2772978818237c94",
}
_Z80_CONFIG = b"""__CPU_GBZ80__ EQU 0
__CPU_INTEL__ EQU 0
__CLIB_OPT_UNROLL EQU 0
__CLIB_OPT_UNROLL_MEMCPY EQU 0
"""


def _pasmo_libc(source):
    """Flatten z88dk sections and expand its register-pair pseudo-instruction."""
    directives = (b"SECTION ", b"PUBLIC ", b"EXTERN ", b'INCLUDE "config_private.inc"')
    lines = (line for line in source.splitlines() if not line.lstrip().startswith(directives))
    return b"\n".join(lines).replace(b"ld hl,de", b"ld h,d\n   ld l,e") + b"\n"


def _build_libc(workspace, directory, entry):
    base = f"https://raw.githubusercontent.com/z88dk/z88dk/{_Z88DK}/libsrc/string/z80"
    sources = {}
    for name, digest in tqdm(_LIBC.items(), desc="Fetching z88dk libc"):
        raw = _download(f"{base}/asm_{name}.asm", digest)
        sources[name] = _pasmo_libc(raw)
    for name, source in sources.items():
        if name == "memmove":
            source += sources["memcpy"]
        _assemble(workspace, directory / f"{name}.bin", entry, _Z80_CONFIG + source)


def prepare(directory: Path, entry, variants, payloads):
    """Build C kernels, libc routines, ZX0 decoders and compressed inputs."""
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as workspace:
        root = _sources(Path(workspace))
        _compile_c(Path(workspace), directory, entry)
        _build_libc(Path(workspace), directory, entry)
        compressor = root / "zx0"
        subprocess.run(
            ["cc", "-o", compressor, "zx0.c", "optimize.c", "compress.c", "memory.c"],
            cwd=root / "src",
            check=True,
            timeout=60,
        )
        for variant in tqdm(variants, desc="Assembling ZX0"):
            source = (root / "z80" / f"dzx0_{variant}.asm").read_bytes()
            _assemble(root, directory / f"{variant}.bin", entry, source)
        for name, data in tqdm(payloads.items(), desc="Compressing input pairs"):
            raw = root / name
            raw.write_bytes(data)
            for suffix, options in (("", []), ("_back", ["-b"])):
                subprocess.run(
                    [compressor, "-f", *options, raw, directory / f"{name}{suffix}.zx0"],
                    check=True,
                    timeout=30,
                )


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


def _compile_c(root, directory, entry):
    for name, body in tqdm(_C.items(), desc="Compiling C kernels"):
        source = "void kernel(unsigned char *p) { unsigned char n = *p++;" + body + "}\n"
        (root / "kernel.c").write_text(source, encoding="ascii")
        subprocess.run(
            [
                "sdcc",
                "-mz80",
                "--no-std-crt0",
                "--nostdlib",
                "--code-loc",
                str(entry),
                "--sdcccall",
                "1",
                "kernel.c",
            ],
            cwd=root,
            check=True,
            timeout=30,
        )
        subprocess.run(
            ["makebin", "-p", "-o", str(entry), "kernel.ihx", directory / f"{name}.bin"],
            cwd=root,
            check=True,
            timeout=30,
        )
