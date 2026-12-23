"""Every project configuration docs/copilot-support.md says Copilot CLI loads is agent configuration to the review
snapshot's rule, so a pull request's own Copilot configuration never reaches a reviewer as source.

The rule's lists are written from each runtime's pages, and the document's sentence is where this repository states
what Copilot CLI loads from a project; a path the sentence gains that the rule leaves in fails here, unless
LEFT_IN states why it stays source.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from agent_configuration import is_agent_instruction_path
from markdown_sections import code_spans, outside_fences
from text_lines import LINE_BREAK

DOCUMENT = Path(__file__).resolve().parents[2] / "docs" / "copilot-support.md"
# The item of the bounded host's list whose sentence names what Copilot CLI loads from a project.
SENTENCE = "- makes the isolated workspace a git repository of its own"
# Each path the sentence names that the snapshot keeps as source, with the reason it stays.
LEFT_IN: dict[str, str] = {}
# The file a folder the sentence names is probed with: a `.json` file right in it, a form Copilot loads from each such
# folder, and the only one it loads from the hooks folder.
PROBE = "x.json"


def configuration_paths() -> list[str]:
    """The paths the sentence names in code spans, each folder, written with its closing `/`, as PROBE in it."""
    lines = outside_fences(LINE_BREAK.split(DOCUMENT.read_text(encoding="utf-8")))
    sentences = [line for line in lines if line.startswith(SENTENCE)]
    assert len(sentences) == 1, f"{DOCUMENT.name} holds {len(sentences)} items opening {SENTENCE!r}"
    spans = [span.text for span in code_spans(sentences[0]) if span.text.startswith(".")]
    return [span + PROBE if span.endswith("/") else span for span in spans]


def test_the_sentence_names_paths_to_check() -> None:
    # The evidence is the sentence's spans: an item the document rewrites into another form must not pass empty.
    paths = configuration_paths()
    assert ".github/hooks/x.json" in paths
    assert ".mcp.json" in paths


def test_every_project_configuration_copilot_cli_loads_is_agent_configuration_to_the_snapshot() -> None:
    paths = configuration_paths()
    assert [path for path in paths if not is_agent_instruction_path(path) and path not in LEFT_IN] == []


def test_each_path_left_in_is_one_the_sentence_names_and_the_rule_still_keeps() -> None:
    paths = configuration_paths()
    assert [path for path in LEFT_IN if path not in paths or is_agent_instruction_path(path)] == []
