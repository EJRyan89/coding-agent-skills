"""audit-ai-config's CLAUDE.md import reader, held to what Claude Code loads.

The reader (read_claude_imports) reads a CLAUDE.md through its port of marked v15.0.0's block lexer, the lexer Claude
Code's own derives from, and the walk Claude Code's import reader takes over its tokens. This suite holds it from three
sides:

- tools/reader_outputs.py records what read_claude_imports returns on a fixed set of documents: a grid of lone tags
  after each kind of heading and break, and in its forms file the rows of the issues the reading closes and earlier
  readings' reproductions. Validation fails while the record is stale, as for every recorded reader.
- tests/fixtures/claude-imports/claude-code-loads.json records what Claude Code loads for each of those documents, and
  port-acceptance.json the same for the rows of the issues the port closes, the rows its reviews asked for, the forms
  where marked v15.0.0 and Claude Code's lexer part, each cut down to what still parts them, a seeded sample of
  generated documents, the documents recorded for the readings before the port, and each line-end form of the import
  form rows test_audit_ai_config.py holds. Both hold Claude Code's outputs only, never its code: each document was read
  offline with the lexer of the Claude Code version it names and its loader's front-matter split, which takes a leading
  byte-order mark off and then the front matter when another `---` stands at the fourth character or later. On every
  document the reader names every path Claude Code loads as loading or unknown, and loads none it does not. The number
  of port-acceptance.json's documents is pinned, so an emptied or shortened file fails rather than passing with nothing
  to read, and both files name the newest Claude Code the README's supported-runtimes table names, so a README that
  raises it fails until both are read again through that version's lexer. To record them again, read every document
  through that version's lexer the same way, and write each document's text and the paths its import reader loads, with
  the version, in each file's shape.
- The generated property: any text joined from the pieces of Markdown's blocks and the characters JavaScript and Python
  read apart lexes without raising, its top-level steps take the text in order up to a blockquote or its end, and its
  tokens' raw text is what those steps took.

Every generated test runs deterministically, as "Generated tests" in docs/dependency-updates.md says. The empty text
is always among the examples, since its reading once raised IndexError.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import HealthCheck, configuration, example, given, settings
from hypothesis import strategies as st
from reader_table import REPOSITORY

sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config
import marked_block

from tools import reader_outputs

FIXTURES = REPOSITORY / "tests" / "fixtures" / "claude-imports"

# The budget: examples per test, with no deadline and no too_slow health check, which fail on wall-clock time, so a slow
# leg is never a failure; derandomize and no database, so every run tries the same examples.
GENERATED = settings(
    derandomize=True,
    database=None,
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@pytest.fixture(autouse=True, scope="module")
def hypothesis_storage() -> Iterator[None]:
    """Hypothesis's own files in a temporary folder of this suite's, never a .hypothesis folder in the checkout."""
    checkout = REPOSITORY / ".hypothesis"
    before = hypothesis_files(checkout)
    with tempfile.TemporaryDirectory(prefix="hypothesis-") as folder:
        configuration.set_hypothesis_home_dir(folder)
        try:
            yield
        finally:
            configuration.set_hypothesis_home_dir(None)
    assert hypothesis_files(checkout) == before, "a generated test wrote into .hypothesis in the checkout"


def hypothesis_files(folder: Path) -> dict[str, tuple[int, int]] | None:
    """Each file in a .hypothesis folder with its size and modification time, or None when there is none: a folder an
    earlier run outside the runner left must stay as it was, as a missing one must stay missing."""
    if not folder.exists():
        return None
    return {
        path.relative_to(folder).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def recorded(name: str) -> list[dict[str, object]]:
    """The documents a fixture file records, in order."""
    documents: list[dict[str, object]] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["documents"]
    return documents


CLAUDE_CODE_LOADS = recorded("claude-code-loads.json")
RECORDED_NAME = "audit_ai_config.read_claude_imports"


def recorded_forms() -> dict[str, str]:
    """The documents tools/reader_outputs.py records read_claude_imports on: its grid, then its forms file."""
    entry = next(entry for entry in reader_outputs.RECORDED if entry.name == RECORDED_NAME)
    return {**entry.grid(), **reader_outputs.reproductions(REPOSITORY, RECORDED_NAME)}


def test_claude_code_s_loads_are_recorded_for_every_recorded_document_once() -> None:
    """Claude Code's loads name each document the reader's output is recorded on, and no other, once each, and are
    the folder's only file."""
    texts = [text for document in CLAUDE_CODE_LOADS if isinstance(text := document["text"], str)]
    assert len(texts) == len(set(texts)) == len(CLAUDE_CODE_LOADS)
    assert sorted(texts) == sorted(recorded_forms().values())
    assert sorted(path.name for path in FIXTURES.iterdir()) == ["claude-code-loads.json", "port-acceptance.json"]


# A version as the README writes one.
VERSION = re.compile(r"\b[0-9]+(?:\.[0-9]+)+\b")


def port_problems(loads: list[str], imports: audit_ai_config.ClaudeImports) -> list[str]:
    """Where a reading parts from what Claude Code loads: a path it loads that the reading names neither as loading nor
    as unknown, and one the reading names as loading that it does not load. The inside-HTML INFO counts as neither."""
    unknown = set(imports.in_unsure_code) | set(imports.in_unsure_markup)
    dropped = [f"drops {path}" for path in loads if path not in imports.loaded and path not in unknown]
    named = [f"loads {path}, which Claude Code does not" for path in dict.fromkeys(imports.loaded) if path not in loads]
    return dropped + named


@pytest.mark.parametrize("name", ["claude-code-loads.json", "port-acceptance.json"])
def test_the_reader_reads_every_recorded_document_as_claude_code_loads_it_or_names_it_unknown(name: str) -> None:
    """The reader on the recorded documents, and on those port-acceptance.json records the same way: the rows of the
    issues it closes, the forms where marked v15.0.0 and Claude Code's lexer part, each cut down to what still parts
    them, a seeded sample of generated documents, the documents recorded for the readings before the port, and the
    import form rows' line-end forms."""
    problems = {}
    for index, document in enumerate(recorded(name)):
        text, loads = document["text"], document["loads"]
        assert isinstance(text, str)
        assert isinstance(loads, list)
        if found := port_problems(loads, audit_ai_config.read_claude_imports(text)):
            problems[index] = found
    assert problems == {}


# The documents port-acceptance.json was written with, as its builders in the measurement notes printed them: the guard
# above reads every one, so a file emptied or cut short fails here rather than passing with nothing to read.
PORT_ACCEPTANCE_DOCUMENTS = 3198


def test_port_acceptance_holds_every_document_it_was_written_with() -> None:
    assert len(recorded("port-acceptance.json")) == PORT_ACCEPTANCE_DOCUMENTS


def test_the_port_s_check_refuses_a_dropped_path_and_one_claude_code_does_not_load() -> None:
    imports = audit_ai_config.ClaudeImports
    assert port_problems(["a.md"], imports(["a.md"], [])) == []
    assert port_problems(["a.md"], imports([], [], ["a.md"])) == []
    assert port_problems(["a.md"], imports([], [], [], ["a.md"])) == []
    assert port_problems([], imports([], [], ["b.md"], ["c.md"])) == []
    assert port_problems(["a.md"], imports([], ["a.md"])) == ["drops a.md"]
    assert port_problems(["a.md"], imports(["a.md", "b.md", "b.md"], [])) == ["loads b.md, which Claude Code does not"]


def newest_claude_code(readme: str) -> str:
    """The newest Claude Code version the README's supported-runtimes table names, in whichever column."""
    row = next(line for line in readme.split("\n") if line.startswith("| Claude Code |"))
    versions: list[str] = [match.group() for match in VERSION.finditer(row)]
    return max(versions, key=lambda version: tuple(int(part) for part in version.split(".")))


def test_claude_code_s_loads_are_recorded_with_the_newest_claude_code_the_readme_names() -> None:
    """A README naming a newer Claude Code fails this until every document is read again through its lexer and the
    port compared with it again."""
    newest = newest_claude_code((REPOSITORY / "README.md").read_text(encoding="utf-8"))
    for name in ("claude-code-loads.json", "port-acceptance.json"):
        assert json.loads((FIXTURES / name).read_text(encoding="utf-8"))["claude_code"] == newest, name


def test_the_newest_version_is_read_from_any_column_of_the_claude_code_row() -> None:
    readme = "| Runtime | a | b |\n|---|---|---|\n| Claude Code | 2.1.340 | 2.1.99 |\n| Codex CLI | 9.9.9 | 9.9.9 |\n"
    assert newest_claude_code(readme) == "2.1.340"


# Characters JavaScript and Python read apart, and the pieces of Markdown's blocks, which a generated text joins.
JS_APART = (
    "\x1c",
    "\x1f",
    "\x85",
    "\u00a0",
    "\u2028",
    "\u2029",
    "\ufeff",
    "\u017f",
    "\u212a",
    "\u0661",
    "\r",
    "\r\n",
    "\v",
    "\U0001d11e",
    "\\\U0001d11e",
)
BLOCK_PIECES = (
    "- ",
    "* ",
    "1. ",
    "2) ",
    "> ",
    "# ",
    "===",
    "---",
    "```",
    "~~~",
    "    ",
    "  ",
    "\t",
    "<!--",
    "-->",
    "<div>",
    "<pre>",
    "</pre>",
    "<a b='c'>",
    "<?",
    "<!X",
    "[x]: /u",
    "[x]",
    "[@a.md]",
    "*",
    "_",
    "`",
    "\\",
    "@a.md",
    "@b_c.md",
    "a",
    " ",
    "\n",
    "\n\n",
)


@GENERATED
@given(text=st.lists(st.sampled_from(BLOCK_PIECES + JS_APART), max_size=40).map("".join))
@example(text="")
def test_the_port_lexes_any_text_whole_up_to_a_blockquote_and_never_raises(text: str) -> None:
    """The top-level steps take the text from its start to the blockquote, or its end, each where the one before it
    stopped, so every @ stands in one token or after the blockquote; the tokens' raws are those steps' text but the
    definitions', a space of one character after a token written as the line feed marked merges into it; and the
    reading never raises."""
    audit_ai_config._port_imports(text)
    lexed = marked_block.lex(audit_ai_config._lexed_body(text), lambda work: None)
    end = len(lexed.src) if lexed.quote_at is None else lexed.quote_at
    assert [start for _, start, _ in lexed.consumed] == [0, *(stop for _, _, stop in lexed.consumed)][:-1]
    assert (lexed.consumed[-1][2] if lexed.consumed else 0) == end
    taken: list[str] = []
    for kind, start, stop in lexed.consumed:
        if kind != "def":
            taken.append("\n" if kind == "space" and stop - start == 1 and taken else lexed.src[start:stop])
    assert "".join(token.raw for token in lexed.tokens) == "".join(taken)
