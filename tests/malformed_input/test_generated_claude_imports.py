"""audit-ai-config's CLAUDE.md import reader, held to recorded readings.

tests/fixtures/claude-imports/main-reading.json records what the reader returned, before any of #3978's gates, on a
fixed corpus: the issue rows of #3949, #3950, and #3951, the inputs of both gap reviews of #3978, the rows of #3977
and #3979, and documents chosen because they fire each gate or none. The reading without the gates must reproduce it
exactly, so a change meant for the gated lines cannot move any other reading.
"""

from __future__ import annotations

import json
import sys

import pytest
from reader_table import REPOSITORY

sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config

FIXTURES = REPOSITORY / "tests" / "fixtures" / "claude-imports"


def recorded(name: str) -> list[dict[str, object]]:
    """The documents a fixture file records, in order."""
    documents: list[dict[str, object]] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["documents"]
    return documents


def reading(imports: audit_ai_config.ClaudeImports) -> dict[str, list[str]]:
    """A reading as the fixtures record it."""
    return {
        "loaded": imports.loaded,
        "in_html": imports.in_html,
        "in_unsure_code": imports.in_unsure_code,
        "in_unsure_markup": imports.in_unsure_markup,
    }


MAIN_READING = recorded("main-reading.json")


@pytest.mark.parametrize("document", MAIN_READING, ids=[f"document-{index}" for index in range(len(MAIN_READING))])
def test_the_reading_without_the_gates_is_main_s(document: dict[str, object]) -> None:
    """Each recorded document reads, without the gates, exactly as main read it."""
    text = document["text"]
    assert isinstance(text, str)
    assert reading(audit_ai_config.read_claude_imports(text)) == document["reading"]


def test_the_fixture_folder_holds_only_the_recorded_readings() -> None:
    """The fixtures this suite reads are the only files in their folder, so none goes unread."""
    assert sorted(path.name for path in FIXTURES.iterdir()) == ["main-reading.json"]


def test_the_fixture_documents_are_distinct() -> None:
    """No document is recorded twice, so a reading cannot be held to two different records."""
    texts = [document["text"] for document in MAIN_READING]
    assert len(texts) == len(set(texts))
