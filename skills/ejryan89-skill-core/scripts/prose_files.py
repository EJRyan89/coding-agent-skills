"""Which of a repository's files are read as prose and not as code, by their name."""

from __future__ import annotations

from pathlib import PurePosixPath

PROSE_SUFFIXES = frozenset({".md", ".markdown", ".mdx", ".txt", ".rst", ".adoc", ".asciidoc"})
# The documents a repository names in capitals, often with no suffix.
PROSE_NAMES = frozenset({"CHANGELOG", "CONTRIBUTING", "LICENSE", "README"})


def is_prose(path: str) -> bool:
    """Whether the file at a repository path is read as prose: by its suffix in any case, or by its whole name."""
    name = PurePosixPath(path)
    return name.suffix.lower() in PROSE_SUFFIXES or name.name in PROSE_NAMES
