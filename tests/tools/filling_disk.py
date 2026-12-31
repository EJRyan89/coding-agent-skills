"""A disk that fills between two writes of tracked files, for the suites of the tools that write several."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path, PurePath
from typing import Any
from unittest import mock

import atomic_file

REASON = "the disk is full"


@contextlib.contextmanager
def filling_disk() -> Iterator[None]:
    """Let atomic_file.replace_tracked replace one file, and fail every later one with an OSError saying REASON."""
    replace, made = atomic_file.replace_tracked, list[PurePath]()

    def filling(root: Path, relative: PurePath, content: str | bytes, **options: Any) -> None:
        if made:
            raise OSError(REASON)
        replace(root, relative, content, **options)
        made.append(relative)

    with mock.patch.object(atomic_file, "replace_tracked", filling):
        yield
