"""Keep a record of what each hand-written reader RECORDED names returns on its forms, so that a change to a reader
fails validation until every output it moved is written again and explained.

Usage:
  python tools/reader_outputs.py           report each missing, stale, or extra record, each on a STALE <problem> line
  python tools/reader_outputs.py --write   write every record again and remove the extra ones, printing a MOVED
                                           <summary> line for each record it changed, then report each record still
                                           not current on a STALE <problem> line

Exit status:
  0  every record is current, with or without --write
  1  a STALE line for a missing, stale, or extra record
  2  a usage error, or a FAILED <reason> line when a reader raises outside its contract, a forms file cannot be read
     or names no recorded reader, a record would pass RECORD_CAP, or a record cannot be read or written

The malformed-input harness under tests/malformed_input/ holds each reader to its refusals on malformed input; nothing
there holds what a reader returns on good input, so a fix tested on its own case can move what the reader returns on
forms it was not about. A record holds the reader's output on each of its forms, one `== <form>` section each, at
tests/fixtures/reader-outputs/<module>.<function>.txt, and the stale check fails while a record differs from what the
reader returns now, naming the reader and each form whose output moved. A pull request that moves a record says why
each move is right, on a line `pull_request_body.py` requires for each record it changes.

A reader's forms are generated, never read from the working tree, so an edit to a file no reader is about moves no
record: a bounded grid of the reader's constructs, which this module builds, and the reproductions of the reader's past
defects, kept in tests/fixtures/reader-outputs/forms/<module>.<function>.json as each form's name, starting with its
issue (`#3590 a 99-term + chain`), mapped to its lines. A fix to a reader appends its reproduction there. A record is
printable ASCII with each value as JSON writes it, and a refusal is recorded by its type, with the message only where
the message is the repository's own, by the name of the reader's constant that words it where one does: a parser's own
error text differs between Python versions. Each MOVED and STALE line names the moved forms, a past defect's
reproduction first, up to NAMED_MOVES of them, and how many lines the record adds and removes.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import json
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import atomic_file
import catalogue_tests
import file_presence
import frontmatter
import json_reader
import python_reader
from console import run_main

from tools.checkout import checkout_root
from tools.stale_lines import report

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
RECORDS = Path("tests") / "fixtures" / "reader-outputs"
FORMS = RECORDS / "forms"
RECORD_SUFFIX = ".txt"
FORMS_SUFFIX = ".json"
WRITE_HINT = "run python tools/reader_outputs.py --write and say in the pull request why each move is right"
# The most bytes a record may hold: a reader whose forms pass it narrows its grid.
RECORD_CAP = 256 * 1024
HEADER = "# What {name} returns on each of its forms. Written by python tools/reader_outputs.py --write."
FORM_MARK = "== "
# The most moved forms a STALE line names before it says how many more moved.
NAMED_MOVES = 10
# A reproduction's name: the issue whose reproduction it is, then what it is.
REPRODUCTION_NAME = re.compile(r"#[1-9][0-9]* \S.*")
PRINTABLE = re.compile(r"[ -~]*")


class OutputError(RuntimeError):
    """A record that cannot be built, read, or written; never a stale record."""


@dataclass(frozen=True)
class Recorded:
    """One reader: its name as module.function, the grid of forms this module builds for it, and its output on one
    form's text as the record's lines. The output catches the refusals the reader's contract names and records them;
    anything else it raises is a FAILED line, never an output."""

    name: str
    grid: Callable[[], dict[str, str]]
    output: Callable[[str], list[str]]


def as_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True)


def refused(error: Exception, own: bool = True) -> str:
    """A refusal's line: its type, and its message when the message is the repository's own."""
    return f"REFUSED {type(error).__name__}: {as_json(str(error))}" if own else f"REFUSED {type(error).__name__}"


def constant_name(module: ModuleType, text: str) -> str | None:
    """The name of the module's upper-case text constant that holds `text`, read from the module as it stands, so a
    reader change that renames, adds, or removes a constant moves a record rather than breaking this module."""
    return next(
        (name for name, value in sorted(vars(module).items()) if name.isupper() and value == text),
        None,
    )


# python_reader.parse: each construct that nests one level per link or per level, at lengths around the reader's and
# the parser's limits.
PYTHON_LENGTHS = (50, 99, 150, 199, 250)
PYTHON_CONSTRUCTS: dict[str, Callable[[int], str]] = {
    "+ chain": lambda n: "x = " + " + ".join(["1"] * n) + "\n",
    "elif chain": lambda n: "if x:\n    pass\n" + "elif x:\n    pass\n" * (n - 1),
    "and chain": lambda n: "x = " + " and ".join(["a"] * n) + "\n",
    "comparison chain": lambda n: "x = " + " < ".join(["a"] * n) + "\n",
    "conditional chain": lambda n: "x = " + " if c else ".join(["1"] * n) + "\n",
    "attribute chain": lambda n: "x = a" + ".b" * n + "\n",
    "call chain": lambda n: "x = f" + "()" * n + "\n",
    "subscript chain": lambda n: "x = a" + "[0]" * n + "\n",
    "unary chain": lambda n: "x = " + "-" * n + "1\n",
    "nested lists": lambda n: "x = " + "[" * n + "]" * n + "\n",
    "nested calls": lambda n: "x = " + "f(" * n + ")" * n + "\n",
    "nested lambdas": lambda n: "x = " + "lambda: " * n + "1\n",
    "nested blocks": lambda n: "".join("    " * level + "if x:\n" for level in range(n)) + "    " * n + "pass\n",
}


def python_grid() -> dict[str, str]:
    return {f"{name} of {n}": build(n) for name, build in PYTHON_CONSTRUCTS.items() for n in PYTHON_LENGTHS}


def python_refused(error: python_reader.PythonRefused) -> str:
    """A refusal by the name of the python_reader constant that words it; any other refusal is the parser's own text,
    which differs between Python versions, so it is recorded by its type alone."""
    name = constant_name(python_reader, str(error))
    return f"REFUSED PythonRefused: {name}" if name else refused(error, own=False)


def python_output(text: str) -> list[str]:
    """The kinds of the module's top-level statements, or its refusal."""
    try:
        tree = python_reader.parse(text)
    except python_reader.PythonRefused as error:
        return [python_refused(error)]
    return ["parsed: " + " ".join(type(node).__name__ for node in tree.body)]


# catalogue_tests.refusal: a class pytest may collect, by its name, base, __test__ binding, and constructor, beside the
# suite's own plain and TestCase bases.
CATALOGUE_PREAMBLE = (
    "import unittest\n\n\nclass PlainBase:\n    pass\n\n\nclass CaseBase(unittest.TestCase):\n    pass\n\n\n"
)
CATALOGUE_NAMES = ("TestThing", "Helper")
CATALOGUE_BASES = {
    "no base": "",
    "unittest.TestCase": "(unittest.TestCase)",
    "a plain base": "(PlainBase)",
    "a TestCase base": "(CaseBase)",
}
CATALOGUE_FLAGS = {
    "no __test__": "",
    "__test__ = True": "    __test__ = True\n",
    "__test__ = False": "    __test__ = False\n",
    "__test__: bool = True": "    __test__: bool = True\n",
    "__test__ = 1": "    __test__ = 1\n",
}
CATALOGUE_CONSTRUCTORS = {"no constructor": "", "__init__": "    def __init__(self):\n        pass\n"}


def catalogue_grid() -> dict[str, str]:
    return {
        f"{name}, {base}, {flag}, {constructor}": (
            f"{CATALOGUE_PREAMBLE}class {name}{base_text}:\n{flag_text}{constructor_text}"
            "    def test_one(self):\n        pass\n\n\ndef test_top():\n    pass\n"
        )
        for name in CATALOGUE_NAMES
        for base, base_text in CATALOGUE_BASES.items()
        for flag, flag_text in CATALOGUE_FLAGS.items()
        for constructor, constructor_text in CATALOGUE_CONSTRUCTORS.items()
    }


def catalogue_queries(tree: ast.Module) -> list[str]:
    """Each top-level function's name, and each method's of a top-level class as `Class.method`, with a test name the
    module defines nowhere."""
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef):
            names.extend(
                f"{node.name}.{child.name}"
                for child in node.body
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
            )
    return [*names, "test_missing"]


def catalogue_output(text: str) -> list[str]:
    """Each name the module defines, with whether a reference to it names a test pytest collects."""
    try:
        tree = python_reader.parse(text)
    except python_reader.PythonRefused as error:
        return [python_refused(error)]
    lines = []
    for name in catalogue_queries(tree):
        reason = catalogue_tests.refusal(tree, name)
        shown = "collected" if reason is None else constant_name(catalogue_tests, reason) or as_json(reason)
        lines.append(f"{name}: {shown}")
    return lines


# frontmatter.parse: each blank YAML or str.strip reads, at each place a line's blanks decide how it is read, and each
# form of value.
FRONTMATTER_BLANKS = {
    "space": " ",
    "tab": "\t",
    "U+00A0": "\u00a0",
    "U+3000": "\u3000",
    "U+2028": "\u2028",
    "U+0085": "\u0085",
    "CR": "\r",
    "form feed": "\f",
}
FRONTMATTER_PLACES = {
    "before a key": "{b}name: x",
    "after a key's colon": "name:{b}x",
    "before a comment": "name: x{b}# note",
    "before a value's dash": "name: {b}- x",
    "leading a continued line": "description: a\n{b}b",
    "after a continued line's indentation": "description: a\n  {b}b",
    "leading a sequence item": "tags:\n{b}- a",
    "after a sequence item's indentation": "tags:\n  {b}- a",
    "indenting a block scalar's line": "description: |\n{b}line",
    "alone on a line inside a value": "description: a\n{b}\n  b",
}
FRONTMATTER_VALUES = {
    "plain": "name: plain value",
    "double-quoted with an escape": 'name: "a \\"b\\""',
    "single-quoted with a quote": "name: 'it''s'",
    "plain over two lines": "name: a\n  b",
    "flow sequence": "tags: [a, \"b c\", 'd']",
    "block sequence": "tags:\n  - a\n  - b",
    "literal block": "text: |\n  a\n  b\n",
    "folded block, stripped": "text: >-\n  a\n  b\n",
    "literal block, kept": "text: |+\n  a\n\n",
    "nested mapping": "hooks:\n  pre: x",
    "flow mapping": "name: {a: b}",
    "anchor": "name: &a x",
    "alias": "name: *a",
    "tag": "name: !tag x",
    "a colon and a space": "name: a: b",
    "an indicator first": "name: - a",
    "user only": "disable-model-invocation: TRUE",
    "a repeated key": "name: a\nname: b",
}


def frontmatter_grid() -> dict[str, str]:
    forms = {
        f"{blank} {place}": f"---\n{line.replace('{b}', character)}\n---\nbody\n"
        for blank, character in FRONTMATTER_BLANKS.items()
        for place, line in FRONTMATTER_PLACES.items()
    }
    forms.update(
        {
            f"{blank} ending the opening delimiter": f"---{character}\nname: x\n---\n"
            for blank, character in FRONTMATTER_BLANKS.items()
        }
    )
    forms.update({f"value: {name}": f"---\n{line}\n---\nbody\n" for name, line in FRONTMATTER_VALUES.items()})
    return forms


def frontmatter_output(text: str) -> list[str]:
    """Each key with the value it reads as, or the refusal of the frontmatter or of the key's value."""
    try:
        found = frontmatter.parse(text)
    except frontmatter.FrontmatterError as error:
        return [refused(error)]
    lines = []
    # Frontmatter lists its keys but is no mapping to iterate.
    keys = found.keys()
    for key in keys:
        try:
            lines.append(f"{as_json(key)}: {as_json(found.value(key))}")
        except frontmatter.FrontmatterError as error:
            lines.append(f"{as_json(key)}: {refused(error)}")
    return lines or ["no keys"]


RECORDED: tuple[Recorded, ...] = (
    Recorded("catalogue_tests.refusal", catalogue_grid, catalogue_output),
    Recorded("frontmatter.parse", frontmatter_grid, frontmatter_output),
    Recorded("python_reader.parse", python_grid, python_output),
)


def record_path(name: str) -> Path:
    return RECORDS / f"{name}{RECORD_SUFFIX}"


def forms_path(name: str) -> Path:
    return FORMS / f"{name}{FORMS_SUFFIX}"


def reproductions(root: Path, name: str) -> dict[str, str]:
    """The reader's reproductions from its forms file: each name and the form's lines, joined and ended by LF."""
    relative = forms_path(name).as_posix()
    try:
        value = json_reader.loads((root / forms_path(name)).read_bytes())
    except OSError as error:
        raise OutputError(f"cannot read {relative}: {error}") from error
    except (json_reader.JsonRefused, ValueError) as error:
        raise OutputError(f"{relative} is no JSON object: {error}") from error
    if not isinstance(value, dict):
        raise OutputError(f"{relative} is no JSON object of reproductions")
    forms: dict[str, str] = {}
    for form, lines in value.items():
        if not (REPRODUCTION_NAME.fullmatch(form) and PRINTABLE.fullmatch(form)):
            raise OutputError(
                f"{relative} names a form {as_json(form)}, not `#<issue> <what it is>` in printable ASCII"
            )
        if not (isinstance(lines, list) and all(isinstance(line, str) for line in lines)):
            raise OutputError(f"{relative}'s form {as_json(form)} is no list of lines")
        forms[form] = "".join(f"{line}\n" for line in lines)
    return forms


def record_text(recorded: Recorded, forms: Mapping[str, str]) -> str:
    """The record of the reader's output on each form, in order."""
    lines = [HEADER.format(name=recorded.name)]
    for form, text in forms.items():
        lines.append(f"{FORM_MARK}{form}")
        # A reader's output names the refusals its contract names; anything else it raises is a failure of the
        # reader or the projection, never an output to pin.
        try:
            output = recorded.output(text)
        except Exception as error:
            raise OutputError(f"{recorded.name} raised {type(error).__name__} on {form}: {error}") from error
        bad = next((line for line in output if line.startswith(FORM_MARK) or not PRINTABLE.fullmatch(line)), None)
        if bad is not None:
            raise OutputError(f"{recorded.name}'s output on {form} holds {as_json(bad)}, not one printable ASCII line")
        lines.extend(output)
    text = "".join(f"{line}\n" for line in lines)
    if len(text) > RECORD_CAP:
        raise OutputError(f"{recorded.name}'s record passes {RECORD_CAP} bytes; narrow its grid")
    return text


def expected_records(root: Path, recorded: tuple[Recorded, ...]) -> dict[Path, str]:
    """Every record's text, by its path relative to the repository root; OutputError for a forms file that names no
    recorded reader."""
    names = {entry.name for entry in recorded}
    for path in _listed(root / FORMS, FORMS_SUFFIX):
        if path.name.removesuffix(FORMS_SUFFIX) not in names:
            raise OutputError(f"{(FORMS / path.name).as_posix()} holds the forms of no recorded reader")
    return {
        record_path(entry.name): record_text(entry, {**entry.grid(), **reproductions(root, entry.name)})
        for entry in recorded
    }


def _listed(folder: Path, suffix: str) -> list[Path]:
    """The files directly in a folder with the suffix, or none when there is no folder."""
    try:
        if not file_presence.is_directory(folder):
            return []
        return [
            path
            for path in file_presence.listed(folder)
            if path.name.endswith(suffix) and file_presence.is_present(path, other_is_absent=True)
        ]
    except OSError as error:
        raise OutputError(f"cannot read {folder}: {error}") from error


def sections(text: str) -> dict[str, list[str]]:
    """Each form's output lines in a record."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith(FORM_MARK):
            current = found.setdefault(line.removeprefix(FORM_MARK), [])
        elif current is not None:
            current.append(line)
    return found


def _recorded_text(root: Path, relative: Path) -> str | None:
    """A record's text, None when it is missing, and "" when it is not UTF-8, which every form then moves from."""
    try:
        if not file_presence.is_present(root / relative):
            return None
        return (root / relative).read_bytes().decode("utf-8")
    except UnicodeError:
        return ""
    except OSError as error:
        raise OutputError(f"cannot read {relative.as_posix()}: {error}") from error


def moves(name: str, old: str, new: str) -> str:
    """Which forms a record's change moves, and how many lines it adds and removes."""
    before, after = sections(old), sections(new)
    moved = [
        form
        for form in [*after, *(form for form in before if form not in after)]
        if before.get(form) != after.get(form)
    ]
    added = removed = 0
    for tag, first, last, start, end in difflib.SequenceMatcher(
        a=old.splitlines(), b=new.splitlines(), autojunk=False
    ).get_opcodes():
        if tag != "equal":
            removed += last - first
            added += end - start
    # A past defect's reproduction first, since a move there undoes a fix.
    moved.sort(key=lambda form: not REPRODUCTION_NAME.fullmatch(form))
    more = len(moved) - NAMED_MOVES
    shown = " | ".join(moved[:NAMED_MOVES]) + (f" | and {more} more" if more > 0 else "")
    return f"{name} moved on {len(moved)} forms, {added} lines added and {removed} removed: {shown}"


def problems(root: Path, recorded: tuple[Recorded, ...] | None = None) -> list[str]:
    """Every record that is missing, differs from what its reader returns now, or records no reader; empty when
    current."""
    recorded = RECORDED if recorded is None else recorded
    expected = expected_records(root, recorded)
    found: list[str] = []
    for entry in recorded:
        relative = record_path(entry.name)
        old = _recorded_text(root, relative)
        if old is None:
            found.append(f"{relative.as_posix()} does not exist; {WRITE_HINT}")
        elif old != expected[relative]:
            found.append(f"{relative.as_posix()} is stale: {moves(entry.name, old, expected[relative])}; {WRITE_HINT}")
    found.extend(
        f"{(RECORDS / path.name).as_posix()} is no recorded reader's output; run python tools/reader_outputs.py --write"
        for path in _listed(root / RECORDS, RECORD_SUFFIX)
        if RECORDS / path.name not in expected
    )
    return found


def write(root: Path, recorded: tuple[Recorded, ...] | None = None) -> list[str]:
    """Write each record that differs from its reader's output again and remove the extra ones; each written record's
    moves."""
    recorded = RECORDED if recorded is None else recorded
    expected = expected_records(root, recorded)
    written: list[str] = []
    for entry in recorded:
        relative = record_path(entry.name)
        old = _recorded_text(root, relative)
        if old == expected[relative]:
            continue
        try:
            atomic_file.replace_text(root / relative, expected[relative], mode=atomic_file.TRACKED_FILE_MODE)
        except OSError as error:
            raise OutputError(f"cannot write {relative.as_posix()}: {error}") from error
        written.append(moves(entry.name, old or "", expected[relative]))
    for path in _listed(root / RECORDS, RECORD_SUFFIX):
        if RECORDS / path.name not in expected:
            try:
                path.unlink()
            except OSError as error:
                raise OutputError(f"cannot remove {(RECORDS / path.name).as_posix()}: {error}") from error
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--write", action="store_true", help="write every record again and remove the extra ones")
    parser.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    try:
        if arguments.write:
            for moved in write(arguments.root):
                print(f"MOVED {moved}")
        found = problems(arguments.root)
    except OutputError as error:
        print(f"FAILED {error}", file=sys.stderr)
        return 2
    return report(found)


if __name__ == "__main__":
    run_main(main)
