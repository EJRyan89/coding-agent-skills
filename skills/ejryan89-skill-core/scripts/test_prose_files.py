"""prose_files: which files are read as prose."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prose_files import is_prose


@pytest.mark.parametrize(
    "path", ["docs/a.md", "a.MARKDOWN", "a.mdx", "prompts/a.txt", "a.rst", "a.adoc", "docs/guide.asciidoc"]
)
def test_a_document_is_prose_by_its_suffix_in_any_case(path: str) -> None:
    assert is_prose(path)


@pytest.mark.parametrize("path", ["README", "docs/README", "CHANGELOG", "CONTRIBUTING", "LICENSE"])
def test_a_document_named_as_one_is_prose_with_no_suffix(path: str) -> None:
    assert is_prose(path)


@pytest.mark.parametrize(
    "path",
    [
        "a.py",
        "docs.md/a.py",
        "docs.md/a",
        ".md",
        "md",
        "a.pdf",
        "a.docx",
        "a.md.bak",
        "readme",
        "README.py",
        "README/a",
    ],
)
def test_any_other_file_is_not(path: str) -> None:
    assert not is_prose(path)
