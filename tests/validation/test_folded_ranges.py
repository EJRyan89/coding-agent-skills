"""Fixture tests for tests/validation/folded_ranges.py.

The policy fails a pattern whose class holds a range of ASCII letters that also takes a letter folding to one of them,
and passes each remedy it names.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import folded_ranges
from folded_ranges import folded_range_problems, unread_python

# Pinned here as a literal, not read back from the policy.
REFUSAL = (
    "gives re a class with a range of ASCII letters that ignores case, so U+017F, U+212A, U+0131, and U+0130 are "
    "judged as the letters they fold to; read the class in ASCII with (?a:...), spell both cases in (?-i:...), pass "
    "re.ASCII, or take any "
    r"letter with [^\W\d], or state why in FOLDED_RANGE_ALLOWED"
)


def problems(root: Path, source: str, name: str = "tools/sample.py") -> list[str]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return folded_range_problems(root, [path])


def compiled(pattern: str, flags: str = "re.IGNORECASE") -> str:
    return f"import re\nP = re.compile(r'{pattern}', {flags})\n"


REFUSED = {
    "a lowercase range": compiled("[a-z]+"),
    "an uppercase range": compiled("[A-Z]+"),
    "both cases": compiled("[A-Za-z0-9_.-]"),
    "a range holding only s": compiled("[p-t]"),
    "a negated class": compiled("[^a-z]"),
    "a range over the letters that ends at none": compiled("[!-~]"),
    "a range that ends at a letter": compiled("[0-z]"),
    "a range from a control character": compiled(r"[\x00-\x7f]"),
    "a negated range over ASCII": compiled(r"[^\x00-\x7f]"),
    "the short flag": compiled("[a-z]", "re.I"),
    "the flag beside another": compiled("[a-z]", "re.MULTILINE | re.I"),
    "the flag by keyword": "import re\nP = re.compile('[a-z]', flags=re.I)\n",
    "the pattern by keyword": "import re\nP = re.compile(flags=re.I, pattern='[a-z]')\n",
    "the inline flag": "import re\nP = re.compile('(?i)[a-z]')\n",
    "the flag of a group": "import re\nP = re.compile('x(?i:[a-z])')\n",
    "a class outside its case-sensitive group": compiled("(?-i:[a-z])[a-z]"),
    "a group ignoring case again": compiled("(?-i:x(?i:[a-z]))"),
    "Unicode inside an ASCII pattern": compiled("(?u:[a-z])", "re.I | re.ASCII"),
    "a repeat": compiled("(?:x[a-z]){2,}?"),
    "a possessive repeat": compiled("[a-z]++"),
    "an atomic group": compiled("(?>x[a-z])"),
    "a lookahead": compiled("x(?![a-z])"),
    "a lookbehind": compiled("(?<=[a-z])x"),
    "an alternation": compiled("x|y[a-z]"),
    "a conditional group": compiled("(x)?(?(1)y|[a-z])"),
    "a conditional group with no other branch": compiled("(x)?(?(1)[a-z])"),
    "a match": "import re\nre.match('[a-z]', t, re.I)\n",
    "a search": "import re\nre.search('[a-z]', t, re.I)\n",
    "a fullmatch": "import re\nre.fullmatch('[a-z]', t, re.I)\n",
    "a findall": "import re\nre.findall('[a-z]', t, re.I)\n",
    "a finditer": "import re\nre.finditer('[a-z]', t, re.I)\n",
    "a split": "import re\nre.split('[a-z]', t, 0, re.I)\n",
    "a sub": "import re\nre.sub('[a-z]', '', t, 0, re.I)\n",
    "a subn": "import re\nre.subn('[a-z]', '', t, 0, re.I)\n",
    "re under another name": "import re as r\nP = r.compile('[a-z]', r.I)\n",
    "a function of re under another name": "from re import I, compile as c\nP = c('[a-z]', I)\n",
    "flags no reader can tell": "import re\n\n\ndef f(flags):\n    return re.compile('[a-z]', flags)\n",
    "a name bound to the range": "import re\nWORD = '[a-z]+'\nP = re.compile(WORD, re.I)\n",
    "a percent format": "import re\nP = re.compile('x%s' % '[a-z]', re.I)\n",
    "a format call": "import re\nP = re.compile('x{}'.format('[a-z]'), re.I)\n",
    "a name in an f-string": "import re\nWORD = '[a-z]+'\nP = re.compile(rf'x{WORD}', re.I)\n",
    "an f-string holding a value no reader can tell": (
        "import re\nfrom names import OTHER\nP = re.compile(rf'{OTHER}+[a-z]', re.I)\n"
    ),
    "a concatenation holding one": "import re\nfrom names import OTHER\nP = re.compile(OTHER + '[a-z]', re.I)\n",
    "a concatenation with an escaped value": (
        "import re\n\n\ndef f(x):\n    return re.compile(re.escape(x) + '[a-z]', re.I)\n"
    ),
    "a percent format given one": (
        "import re\nfrom names import OTHER\nP = re.compile('%s[a-z]%s' % (OTHER, 'x'), re.I)\n"
    ),
    "a percent format of the range beside one": (
        "import re\nfrom names import OTHER\nP = re.compile('%s%s' % (OTHER, '[a-z]'), re.I)\n"
    ),
    "a percent format of a number": ("import re\nfrom names import OTHER\nP = re.compile('[a-z]{%d}' % OTHER, re.I)\n"),
    "a percent format given a mapping": (
        "import re\nfrom names import OTHER\nP = re.compile('[a-z]%(x)s' % OTHER, re.I)\n"
    ),
    "a percent format with a percent sign": (
        "import re\nfrom names import OTHER\nP = re.compile('%%%d[a-z]' % OTHER, re.I)\n"
    ),
    "a format call given one": (
        "import re\nfrom names import OTHER\nP = re.compile('{}[a-z]{x}'.format(OTHER, x='x'), re.I)\n"
    ),
    "a format call of the range beside one": (
        "import re\nfrom names import OTHER\nP = re.compile('{}{x}'.format(OTHER, x='[a-z]'), re.I)\n"
    ),
    "a format call of a number": (
        "import re\nfrom names import OTHER\nP = re.compile('[a-z]{{{:d}}}'.format(OTHER), re.I)\n"
    ),
    "a format call given an unpacking": (
        "import re\nfrom names import OTHER\nP = re.compile('[a-z]{x}'.format(**OTHER), re.I)\n"
    ),
    "a percent format of the range beside a number": (
        "import re\nfrom names import OTHER\nP = re.compile('%s{%d}' % ('[a-z]', OTHER), re.I)\n"
    ),
    "a format call of the range beside a number": (
        "import re\nfrom names import OTHER\nP = re.compile('{}{{{:d}}}'.format('[a-z]', OTHER), re.I)\n"
    ),
    "a format call of the range by its place": (
        "import re\nfrom names import OTHER\nP = re.compile('{1}{0:d}'.format(OTHER, '[a-z]'), re.I)\n"
    ),
    "a format call of the range beside an unpacking": (
        "import re\nfrom names import OTHER\nP = re.compile('{x}{y}'.format(x='[a-z]', **OTHER), re.I)\n"
    ),
    "a tuple joined with one": (
        "import re\nfrom names import OTHER\nP = re.compile('|'.join((rf'{OTHER}', '[a-z]')), re.I)\n"
    ),
    "a name bound to a pattern holding one": (
        "import re\nfrom names import OTHER\nPART = rf'{OTHER}[a-z]'\nP = re.compile(rf'x{PART}', re.I)\n"
    ),
}


@pytest.mark.parametrize("source", REFUSED.values(), ids=REFUSED)
def test_a_range_that_takes_a_folded_letter_is_refused(tmp_path: Path, source: str) -> None:
    line = next(number for number, text in enumerate(source.split("\n"), 1) if re.search(r"\b(?:r|re|c)[.(]", text))
    scope = "f " if "def f" in source else "P " if "P =" in source else "<module> "
    found = problems(tmp_path, source)
    assert found == [f"tools/sample.py:{line} {scope}{REFUSAL}"]


PASSED = {
    "a class read in ASCII": compiled("(?a:[a-z]+)"),
    "a class in both cases that counts them": compiled("(?-i:[A-Za-z]+)"),
    "a pattern in ASCII": compiled("[a-z]+", "re.I | re.ASCII"),
    "a pattern in ASCII by its short flag": compiled("[a-z]+", "re.I | re.A"),
    "an inline ASCII flag": "import re\nP = re.compile('(?ai)[a-z]')\n",
    "any letter": compiled(r"[^\W\d]\w*"),
    "a pattern that counts case": "import re\nP = re.compile('[A-Za-z]')\n",
    "a range no letter folds into": compiled("[a-f0-9]"),
    "digits": compiled("[0-9]"),
    "a range over the letters read in ASCII": compiled("(?a:[!-~])"),
    "a negated range over ASCII read in ASCII": compiled(r"(?a:[^\x00-\x7f])"),
    "a range that takes the letters whatever their case": compiled(r"[\x00-\uffff]"),
    "a class in ASCII in a percent format given one": (
        "import re\nfrom names import OTHER\nP = re.compile('(?a:[a-z]%s)' % OTHER, re.I)\n"
    ),
    "a class in ASCII in a format call given one": (
        "import re\nfrom names import OTHER\nP = re.compile('(?a:[a-z]{})'.format(OTHER), re.I)\n"
    ),
    "a class that takes every letter": compiled(r"[\wa-z]"),
    "a class that names the folded letters": compiled("[a-z\u017f\u212a\u0131\u0130]"),
    # The stated limits.
    "a letter alone": compiled("github"),
    "letters listed": compiled("normali[sz]e"),
    "a range another module holds": "import re\nfrom names import RANGE\nP = re.compile(RANGE, re.I)\n",
    "a pattern of bytes": "import re\nP = re.compile(b'[a-z]', re.I)\n",
}


@pytest.mark.parametrize("source", PASSED.values(), ids=PASSED)
def test_each_remedy_and_each_stated_limit_passes(tmp_path: Path, source: str) -> None:
    assert problems(tmp_path, source) == []


def test_the_letters_that_fold_to_an_ascii_letter_are_the_ones_re_folds() -> None:
    folding = {
        chr(point) for point in range(0x80, sys.maxunicode + 1) if re.fullmatch("[a-z]", chr(point), re.IGNORECASE)
    }
    assert folding == {"\u017f", "\u212a", "\u0131", "\u0130"} == set(folded_ranges.FOLDED_LETTERS)


def test_an_allowance_sanctions_its_scope_and_one_that_holds_nothing_is_reported(tmp_path: Path) -> None:
    allowed = 'FOLDED_RANGE_ALLOWED = {"P": "the other program folds these letters too"}\n'
    assert problems(tmp_path, compiled("[a-z]") + allowed) == []
    assert problems(tmp_path, compiled("(?a:[a-z])") + allowed) == [
        "tools/sample.py: FOLDED_RANGE_ALLOWED allows P, which holds nothing it sanctions; remove the entry"
    ]


def test_a_pattern_re_refuses_as_it_was_read_is_reported_rather_than_passed(tmp_path: Path) -> None:
    found = problems(tmp_path, "import re\nfrom names import OPEN\nP = re.compile(OPEN + '[a-z])', re.I)\n")
    assert len(found) == 1, found
    assert found[0].startswith("tools/sample.py:3 P gives re a pattern the policy cannot read, "), found


def test_a_listing_that_holds_no_module_is_reported(tmp_path: Path) -> None:
    empty = ["no Python file was read, so the folded range policy could not judge anything"]
    assert folded_range_problems(tmp_path, []) == empty
    assert problems(tmp_path, compiled("[a-z]"), "tools/test_sample.py") == empty
    assert problems(tmp_path, compiled("[a-z]"), "tests/fixtures/sample.py") == empty


def test_a_module_that_does_not_parse_is_named(tmp_path: Path) -> None:
    found = problems(tmp_path, "def f(:\n")
    assert len(found) == 1, found
    assert found[0].startswith("tools/sample.py"), found


def test_the_scope_names_a_module_the_policy_would_not_read(tmp_path: Path) -> None:
    with mock.patch.object(folded_ranges, "read_modules", return_value=[]):
        found = unread_python(tmp_path, [tmp_path / "tools" / "sample.py"])
    assert any("tools/sample.py" in problem for problem in found), found


PRIVATE_READER = "a private module of the standard library this policy reads patterns with"


def test_a_python_release_without_the_private_reader_fails_naming_it(tmp_path: Path) -> None:
    with mock.patch.object(importlib, "import_module", side_effect=ModuleNotFoundError("re._parser")):
        found = problems(tmp_path, compiled("[a-z]"))
    assert len(found) == 1, found
    assert "re._parser" in found[0], found
    assert PRIVATE_READER in found[0], found


def parser_of(*items: tuple[str, object]) -> SimpleNamespace:
    """A private reader that parses every pattern to these items."""
    return SimpleNamespace(
        parse=lambda pattern, flags: SimpleNamespace(data=list(items), state=SimpleNamespace(flags=flags))
    )


@pytest.mark.parametrize(
    ("parser", "change"),
    [
        pytest.param(SimpleNamespace(), "parse", id="no parse function"),
        pytest.param(SimpleNamespace(parse=lambda pattern, flags: SimpleNamespace()), "data", id="another shape"),
        pytest.param(parser_of(("NEW_FORM", None)), "NEW_FORM", id="an item it has no name for"),
        pytest.param(parser_of(("IN", [("NEW_MEMBER", None)])), "NEW_MEMBER", id="a class's item it has no name for"),
        pytest.param(parser_of(("IN", [("CATEGORY", "CATEGORY_NEW")])), "CATEGORY_NEW", id="a new category"),
        pytest.param(parser_of(), "[a-z]", id="a reading that finds no range"),
    ],
)
def test_a_python_release_that_changes_the_private_reader_fails_naming_it(
    tmp_path: Path, parser: SimpleNamespace, change: str
) -> None:
    # Given a conforming module, so that a change read silently would pass it.
    with mock.patch.object(importlib, "import_module", return_value=parser):
        found = problems(tmp_path, compiled("(?a:[a-z])"))
    assert len(found) == 1, found
    assert "re._parser" in found[0], found
    assert PRIVATE_READER in found[0], found
    assert change in found[0], found
