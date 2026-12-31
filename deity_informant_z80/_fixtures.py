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


def _sources(directory):
    with urlopen(_URL, timeout=30) as response:
        archive = response.read()
    if sha256(archive).hexdigest() != _SHA256:
        raise ValueError("ZX0 source checksum mismatch")
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        source.extractall(directory, filter="data")
    return directory / f"ZX0-{_COMMIT}"


def prepare(directory: Path, entry, variants, payloads):
    """Build the native compressor and assemble decoder code at its load address."""
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as workspace:
        root = _sources(Path(workspace))
        _compile_c(Path(workspace), directory, entry)
        compressor = root / "zx0"
        subprocess.run(
            ["cc", "-o", compressor, "zx0.c", "optimize.c", "compress.c", "memory.c"],
            cwd=root / "src",
            check=True,
            timeout=60,
        )
        for variant in tqdm(variants, desc="Assembling ZX0"):
            source = (root / "z80" / f"dzx0_{variant}.asm").read_bytes()
            asm = root / "decoder.asm"
            asm.write_bytes(f"org {entry}\n".encode() + source)
            subprocess.run(
                ["pasmo", "--bin", asm, directory / f"{variant}.bin"], check=True, timeout=30
            )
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
