"""prose_files: which files are read as prose."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prose_files import is_prose


@pytest.mark.parametrize("path", ["docs/a.md", "a.MARKDOWN", "a.mdx", "prompts/a.txt", "a.rst", "a.adoc"])
def test_a_document_is_prose_by_its_suffix_in_any_case(path: str) -> None:
    assert is_prose(path)


@pytest.mark.parametrize("path", ["a.py", "docs.md/a.py", "docs.md/a", ".md", "md", "a.pdf", "a.docx", "a.md.bak"])
def test_any_other_file_is_not(path: str) -> None:
    assert not is_prose(path)
