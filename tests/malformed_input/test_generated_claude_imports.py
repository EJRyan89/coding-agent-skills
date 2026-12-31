"""audit-ai-config's CLAUDE.md import reader, held to what Claude Code loads.

The reader (read_claude_imports) places an import only in the forms of a CLAUDE.md that every reading of marked
v15.0.0's rules agrees on, marked being the lexer Claude Code's own derives from, and names every other import as
unknown. This suite holds it from three sides:

- tools/reader_outputs.py records what read_claude_imports returns on a fixed set of documents: a grid of lone tags
  after each kind of heading and break, and in its forms file the rows of the issues the reading closes and earlier
  readings' reproductions. Validation fails while the record is stale, as for every recorded reader.
- tests/fixtures/claude-imports/claude-code-loads.json records what Claude Code loads for each of those documents, and
  port-acceptance.json the same for the rows of the issues the earlier port closed, the rows its reviews asked for, the
  forms where marked v15.0.0 and Claude Code's lexer part, each cut down to what still parts them, a seeded sample of
  generated documents, the documents recorded for the readings before the port, and each line-end form of the import
  form rows test_audit_ai_config.py holds. Both hold what Claude Code's own `/context` lists as loaded with the document
  as the CLAUDE.md of a project holding a file at every path it could name, never Claude Code's code. On every document
  the reader names every path Claude Code loads as loading or unknown, and loads none it does not. The number of
  port-acceptance.json's documents is pinned, so an emptied or shortened file fails rather than passing with nothing to
  read, and both files name the newest Claude Code the README's supported-runtimes table names, so a README that raises
  it fails until tools/claude_import_records.py writes both again with that version.
- The generated property: any text joined from the pieces of Markdown's blocks and the characters JavaScript and Python
  read apart is read without raising, and each import the reader places is written in the text as it names it.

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

import file_presence
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config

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
        for path in file_presence.matching(folder, "**/*")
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
    assert [path.name for path in file_presence.listed(FIXTURES)] == ["claude-code-loads.json", "port-acceptance.json"]


# A version as the README writes one.
VERSION = re.compile(r"\b[0-9]+(?:\.[0-9]+)+\b")


def reading_problems(loads: list[str], imports: audit_ai_config.ClaudeImports) -> list[str]:
    """Where a reading parts from what Claude Code loads: a path it loads that the reading names neither as loading nor
    as unknown, and one the reading names as loading that it does not load. A trailing slash names the same
    file, and the marks an unsure path ends in are ones a release may drop."""
    unsure = {path.rstrip(audit_ai_config.IMPORT_MARKS) for path in imports.unsure}
    named = {path.rstrip("/") for path in (*imports.loaded, *imports.unknown, *imports.unsure, *unsure)}
    dropped = [f"drops {path}" for path in loads if path not in named]
    extra = [
        f"loads {path}, which Claude Code does not"
        for path in dict.fromkeys(imports.loaded)
        if path.rstrip("/") not in loads
    ]
    return dropped + extra


@pytest.mark.parametrize("name", ["claude-code-loads.json", "port-acceptance.json"])
def test_the_reader_reads_every_recorded_document_as_claude_code_loads_it_or_names_it_unknown(name: str) -> None:
    """The reader on the recorded documents, and on those port-acceptance.json records the same way: the rows of the
    issues the port it replaces closed, the forms where marked v15.0.0 and Claude Code's lexer part, each cut down to
    what still parts them, a seeded sample of generated documents, the documents recorded for the readings before the
    port, and the import form rows' line-end forms."""
    problems = {}
    for index, document in enumerate(recorded(name)):
        text, loads = document["text"], document["loads"]
        assert isinstance(text, str)
        assert isinstance(loads, list)
        if found := reading_problems(loads, audit_ai_config.read_claude_imports(text)):
            problems[index] = found
    assert problems == {}


# The documents port-acceptance.json was written with, as its builders in the measurement notes printed them: the guard
# above reads every one, so a file emptied or cut short fails here rather than passing with nothing to read.
PORT_ACCEPTANCE_DOCUMENTS = 3198


def test_port_acceptance_holds_every_document_it_was_written_with() -> None:
    assert len(recorded("port-acceptance.json")) == PORT_ACCEPTANCE_DOCUMENTS


def test_the_reading_check_refuses_a_dropped_path_and_one_claude_code_does_not_load() -> None:
    imports = audit_ai_config.ClaudeImports
    assert reading_problems(["a.md"], imports(["a.md"])) == []
    assert reading_problems(["a.md"], imports([], ["a.md"])) == []
    assert reading_problems([], imports([], ["b.md"], ["b.md"])) == []
    assert reading_problems(["a.md"], imports([], [], ["a.md"])) == ["drops a.md"]
    assert reading_problems(["a", "b.md"], imports(["a/"], unsure=["b.md),"])) == []
    assert reading_problems(["a.md"], imports([], never=["a.md"])) == ["drops a.md"]
    assert reading_problems(["a.md"], imports(["a.md", "b.md", "b.md"])) == ["loads b.md, which Claude Code does not"]


def test_each_ending_the_reader_names_was_seen_to_load_or_not_to() -> None:
    """An ending added to either of the reader's lists needs a recorded document that imports a file so named."""
    loads: set[str] = set()
    written: set[str] = set()
    for document in CLAUDE_CODE_LOADS:
        assert isinstance(document["loads"], list)
        loads.update(document["loads"])
        written.update(str(document["text"]).split())
    for ending in audit_ai_config.IMPORT_LOADED_ENDINGS:
        assert {f"a{ending}", f"a{ending.upper()}"} <= loads, ending
        if ending != ".md":
            assert {f"@a{ending},", f"@a{ending}),"} <= written, ending
            assert not {f"a{ending},", f"a{ending}),"} & loads, ending
    for ending in audit_ai_config.IMPORT_NEVER_ENDINGS:
        assert {f"@a{ending}", f"@a{ending.upper()}"} <= written, ending
        assert not {f"a{ending}", f"a{ending.upper()}"} & loads, ending


DEFINITE = re.compile(r"Import (\S+(?:(?<=\\) \S+)*) (?:loads nothing: Claude Code never loads|names a folder, )")


# An import as written with no markup: from its @ to a space, the text's end, a #, or a backslash that escapes nothing,
# where Claude Code ends every path; an _ inside a word is no markup.
UNMARKED_IMPORT = re.compile(
    rf"(?=@((?:[^{audit_ai_config.JS_SPACE}#*_\[\]()<>!`\\]|(?<=[^\W_])_(?=[^\W_]))+)"
    rf"(?:[{audit_ai_config.JS_SPACE}#]|\\(?![ -/:-@\[-`{{-~])|\Z))"
)


def guessed_warnings(root: Path, text: str) -> list[str]:
    """The paths a WARNING says never load, or are a folder, for `text` as the CLAUDE.md of the folder `root`, that the
    reader only guessed: neither one it places nor one written with no markup, a mark after .md that a release drops
    apart."""
    claude_md = root / "CLAUDE.md"
    claude_md.write_bytes(text.encode("utf-8", "surrogatepass"))
    read = audit_ai_config.read_text_or_none(root, claude_md)
    assert read is not None
    sure = {*UNMARKED_IMPORT.findall(read), *audit_ai_config._claude_reading(read).placed}
    sure |= {path.rstrip(audit_ai_config.IMPORT_MARKS) for path in sure}
    named = [match.group(1) for row in audit_ai_config._claude_memory(root) if (match := DEFINITE.match(row.message))]
    return [path for path in named if path not in {audit_ai_config._as_written(path) for path in sure}]


@pytest.mark.parametrize("name", ["claude-code-loads.json", "port-acceptance.json"])
@pytest.mark.parametrize("folder", [False, True])
def test_no_warning_that_an_import_loads_nothing_names_a_guessed_path(
    name: str, folder: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the audit prints for each recorded document, with a folder at no path and then at every one: a WARNING that
    an import never loads, or names a folder, rests on no cut at markup, which is one guess at where a path ends."""
    monkeypatch.setattr(audit_ai_config, "_names_folder", lambda root, rel, name: folder)
    texts = [str(document["text"]) for document in recorded(name)]
    assert {text: guessed for text in texts if (guessed := guessed_warnings(tmp_path, text))} == {}


def test_the_guess_check_names_a_cut_at_markup_and_no_path_written_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reading = audit_ai_config.ClaudeImports([], never=["a.png", "b.png"])
    monkeypatch.setattr(audit_ai_config, "read_claude_imports", lambda text: reading)
    assert guessed_warnings(tmp_path, "> *@a.png* and @b.png#x now\n") == ["@a.png"]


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
def test_the_reader_reads_any_text_and_places_only_an_import_written_in_it(text: str) -> None:
    """The reading never raises, and each path it places stands in the text after an @ as written, its spaces escaped,
    so it never places a path its rules made up."""
    body = audit_ai_config._lexed_body(text).replace("\r\n", "\n").replace("\r", "\n")
    for path in audit_ai_config.read_claude_imports(text).loaded:
        assert "@" + path.replace(" ", "\\ ") in body, path
