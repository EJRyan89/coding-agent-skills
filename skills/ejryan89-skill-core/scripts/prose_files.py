"""Which of a repository's files are read as prose and not as code, by their suffix."""

from __future__ import annotations

from pathlib import PurePosixPath

PROSE_SUFFIXES = frozenset({".md", ".markdown", ".mdx", ".txt", ".rst", ".adoc"})


def is_prose(path: str) -> bool:
    """Whether the file at a repository path is read as prose, by its suffix in any case."""
    return PurePosixPath(path).suffix.lower() in PROSE_SUFFIXES
