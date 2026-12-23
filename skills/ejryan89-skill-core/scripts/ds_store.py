"""The one test of whether a file is the `.DS_Store` macOS Finder wrote, for every walk of a folder a user names.

Finder keeps a folder's view settings, such as its icon positions and sort order, in a file named `.DS_Store` in that
folder, and writes one into each folder it opens, on any volume. The file is Finder's own store, which opens with an
alignment word and a magic number, eight bytes, big-endian: 0x00000001 (`00 00 00 01`), then `Bud1` (`42 75 64 31`).

`.DS_Store` is a legal name on every platform, so a name alone never decides it. `is_ds_store` takes a file for
Finder's only when it is named exactly `.DS_Store` and opens with the whole header. One that cannot be opened or read,
or is shorter than the header, is not taken for Finder's: it stays the caller's file, whose own reader reports what it
cannot read.
"""

from __future__ import annotations

from pathlib import Path

NAME = ".DS_Store"
HEADER = b"\x00\x00\x00\x01Bud1"

# The presence reads here that read a file they cannot open or read as not Finder's, each with why that is the answer
# it should give.
PRESENCE_ALLOWED = {
    "is_ds_store": "a file whose header cannot be read is kept as the caller's file, never dropped, so the caller's "
    "own read of it reports the failure",
}


def is_ds_store(path: Path) -> bool:
    """Whether the regular file `path` is the `.DS_Store` Finder wrote: its name is exactly `NAME` and it opens with
    `HEADER`. Only a file whose name passes is opened."""
    if path.name != NAME:
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(len(HEADER)) == HEADER
    except OSError:
        return False
