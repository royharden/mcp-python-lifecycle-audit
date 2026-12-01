"""Verify a disposable SDK archive against Git objects without modifying upstream."""

import hashlib
from pathlib import Path
import subprocess
import sys

PIN = "d7845c073a2b9ba5ab2817ecf93d3e45ef24cd14"


def verify(upstream: Path) -> None:
    """Fail closed on missing, modified or extra files in the archived snapshot."""
    snapshot = Path(__file__).parent / ".sdk"
    listing = subprocess.run(
        ["git", "-C", str(upstream), "ls-tree", "-r", "-z", PIN],
        check=True, capture_output=True,
    ).stdout
    expected = set()
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        header, raw_name = entry.split(b"\t", 1)
        mode, kind, digest = header.split()
        name = raw_name.decode("utf-8")
        expected.add(name)
        path = snapshot / name
        if kind != b"blob" or path.is_symlink() or not path.is_file():
            raise RuntimeError("Unsupported or missing snapshot entry")
        data = path.read_bytes()
        actual = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()
        if actual != digest.decode("ascii"):
            raise RuntimeError("SDK snapshot differs from pinned Git objects")
    actual_files = {path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file()}
    if actual_files != expected:
        raise RuntimeError("SDK snapshot has unexpected or missing files")
    print(f"Verified SDK archive: {PIN} ({len(expected)} files)")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
