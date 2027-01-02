"""Pin the SHA-256 of each SingleStepTests Z80 v1 file at a revision in tests/vectors.toml."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from urllib.parse import quote
from urllib.request import urlopen

from fixturecache import Entry, Manifest
from tqdm import tqdm

from tests.vectors import MANIFEST, files


def pin(base, name):
    """Hash one file as it streams, keeping nothing."""
    filename = f"{name}.json"
    url = base + quote(filename)
    digest = hashlib.sha256()
    with urlopen(url, timeout=60) as response:
        while block := response.read(1 << 20):
            digest.update(block)
    return name, Entry(digest.hexdigest(), filename, (url,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", help="a SingleStepTests/z80 commit")
    revision = parser.parse_args().revision
    base = f"https://raw.githubusercontent.com/SingleStepTests/z80/{revision}/v1/"
    names = files("all")
    with ThreadPoolExecutor(max_workers=8) as pool:
        entries = pool.map(lambda name: pin(base, name), names)
        Manifest(tqdm(entries, total=len(names), unit="file")).save(MANIFEST)


if __name__ == "__main__":
    main()
