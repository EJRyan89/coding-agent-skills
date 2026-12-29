"""Leads to changes in code the base branch already ran, for the reviewer of each to check for a missing feature gate.

A change that adds a condition, a return, or a write inside a function every deployment already runs changes what
every deployment does, whether or not it uses the feature the change is for. `prepare` finds such changes by rule and
gives each to the reviewer whose scope holds it as a lead: a hunk of a file the change modifies, which keeps lines the
base had, whose header names the function git found around it, one of whose added lines holds a word or an operator
that adds behavior, and whose function's name another file the base already had also holds. A lead is never a
verdict, and a change no lead names can still be ungated: a hunk whose header names no function, such as one in a
language whose functions git does not find, or a function no other file names, is never a lead.

Every name, header, and path here is the pull request author's text, which the prompt quotes as JSON strings.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import whole_number
from diff_paths import HUNK_HEADER

# The request's key for the leads, present only when there is one, or one the run left unchecked.
SHARED_PATH_LEADS: Final = "shared_path_leads"
# The most leads a role's prompt names, the most functions a run searches for callers, and the most callers a lead
# names; the suite fixes them.
MAX_LEADS_PER_ROLE = 15
MAX_CHECKED_PER_RUN = 40
MAX_CALLER_LOCATIONS = 3
# The longest header a lead quotes, and the longest name it searches for.
MAX_HEADER_CHARACTERS = 200
MAX_NAME_CHARACTERS = 100
# The words and operators an added line holds when it adds behavior: control flow and conditions, matched as written,
# and the statements that write data, matched in any case, as SQL takes them.
CONTROL_WORDS = frozenset(
    {"if", "else", "elif", "when", "case", "switch", "return", "throw", "raise", "continue", "break", "goto", "yield"}
)
CONDITION_WORDS = frozenset({"not"})
WRITE_WORDS = frozenset({"update", "delete", "insert", "merge", "set", "where", "and", "or", "exec"})
OPERATORS = ("&&", "||", "!", "?")
# A word a header can hold before its first parenthesis that names no function: a statement's keyword, a declaration's,
# or an anonymous function's.
NOT_A_NAME = frozenset(
    {
        "if",
        "for",
        "foreach",
        "while",
        "switch",
        "catch",
        "using",
        "lock",
        "return",
        "function",
        "func",
        "fn",
        "def",
        "sub",
        "new",
        "await",
        "async",
        "typeof",
        "sizeof",
        "nameof",
        "with",
        "else",
        "elif",
        "when",
        "case",
        "class",
    }
)
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A SQL routine's header names it after its kind, perhaps schema-qualified and bracketed or quoted.
SQL_ROUTINE = re.compile(
    r"\b(?:PROCEDURE|PROC|FUNCTION|TRIGGER)\s+((?:[\[\"`]?[^\W\d]\w*[\]\"`]?\.)*[\[\"`]?([^\W\d]\w*))",
    re.IGNORECASE,
)

# A type's name, qualified or not, and a type's declaration before its header's first parenthesis, with its type
# parameters taken out: a type's keyword and the name it declares, then the constructor, the bases, or the value that
# follow a declared name. A name another word or a `*` follows is the type a function returns, as in C's
# `struct node *new_node(int value)`. `object` is also a C# type, so it declares one only before its bases.
TYPE_NAME = r"[^\W\d][\w$.]*+(?:::[\w$]++)*+"
TYPE_HEADER = re.compile(
    rf"\b(?:class|enum|interface|record|struct|trait|type|union)\s+(?:(?:extends|implements)\b|{TYPE_NAME}\s*"
    r"(?:[(=@]|:(?!:)|(?:constructor|extends|final|implements|internal|permits|private|protected|public|with)\b))"
    rf"|\bobject\s+{TYPE_NAME}\s*(?::(?!:)|extends\b)"
    r"|\bdelegate\s+\w"
)
# Visual Basic's generic type, whose type parameters stand in the header's first parentheses, and its delegate.
VISUAL_BASIC_TYPE = re.compile(r"\b(?:Class|Interface|Structure)\s+\w+\s*\(\s*Of\b|\bDelegate\s+(?:Function|Sub)\b")
# Rust's restricted visibility, whose parentheses come before what the header declares.
RUST_VISIBILITY = re.compile(r"\Apub\s*\([^()]*\)")
# A bracket, or an arrow, whose `>` closes no list.
BRACKET = re.compile(r"[-=]>|[()<>\[\]]")
OPENERS = {")": "(", ">": "<", "]": "["}


class Hunk(NamedTuple):
    """A candidate hunk: its file, the function its header names, the header, and the lines it adds."""

    path: str
    function: str
    header: str
    added: tuple[int, ...]


class CallerLocation(TypedDict):
    path: str
    line: int


class SharedPathLead(TypedDict):
    path: str
    function: str
    header: str
    added_lines: list[int]
    callers: int
    callers_complete: bool
    caller_locations: list[CallerLocation]


class SharedPathLeads(TypedDict):
    leads: list[SharedPathLead]
    unchecked: list[str]


Search = Callable[[str], tuple[Sequence[tuple[str, str, str]], bool]]


class SearchError(Exception):
    """A caller search that could not finish."""


def split_at_parenthesis(text: str) -> tuple[str, str] | None:
    """The text on each side of its first parenthesis outside a list in angle or square brackets, with the lists before
    that parenthesis taken out; None when it has none, such as a header git cut inside a list."""
    before: list[str] = []
    start = 0
    opened: list[str] = []
    for match in BRACKET.finditer(text):
        bracket = match.group()
        if bracket in OPENERS.values():
            if not opened:
                before.append(text[start : match.start()])
                if bracket == "(":
                    return " ".join(before), text[match.end() :]
            opened.append(bracket)
        elif opened and bracket in OPENERS:
            while bracket != ">" and opened[-1:] == ["<"]:  # an operator, such as Scala's `<:`, which opened no list
                opened.pop()
            if opened[-1:] == [OPENERS[bracket]]:
                opened.pop()
            if not opened:
                start = match.end()
    return None


def function_name(header: str) -> str | None:
    """The function a hunk header names: a SQL routine's name after its kind, else the last word before the header's
    first parenthesis outside a type parameter list, past a Go method's receiver; None when it names none, such as a
    type's header, whatever its bases or constructor, a statement's, or one git cut inside a type parameter list."""
    if VISUAL_BASIC_TYPE.search(header):
        return None
    routine = SQL_ROUTINE.search(header)
    if routine is not None:
        name = routine.group(2)
    else:
        sides = split_at_parenthesis(RUST_VISIBILITY.sub("", header))
        if sides is not None and WORD.findall(sides[0])[-1:] == ["func"] and ")" in sides[1]:
            sides = split_at_parenthesis(sides[1].partition(")")[2])  # a Go method, whose receiver precedes its name
        words = WORD.findall(sides[0]) if sides is not None else []
        if sides is None or not words or TYPE_HEADER.search(f"{sides[0]}("):
            return None
        name = words[-1]
    if name.casefold() in NOT_A_NAME or len(name) > MAX_NAME_CHARACTERS:
        return None
    return name


def adds_behavior(text: str) -> bool:
    """Whether an added line holds a word or an operator that adds behavior."""
    words = WORD.findall(text)
    if any(word in CONTROL_WORDS or word in CONDITION_WORDS for word in words):
        return True
    if any(word.casefold() in WRITE_WORDS for word in words):
        return True
    return any(operator in text for operator in OPERATORS)


def hunks(path: str, block: str) -> list[Hunk]:
    """The candidate hunks of one modified file's diff block, in order: each keeps a line the base had, names a
    function in its header, and adds a line that adds behavior. Hunks of one function are joined."""
    found: dict[str, Hunk] = {}
    header: str | None = None
    kept = behaves = False
    added: list[int] = []
    new_line = 0

    def finish() -> None:
        name = function_name(header) if header is not None else None
        if header is None or name is None or not kept or not behaves or not added:
            return
        earlier = found.get(name)
        lines = (*earlier.added, *added) if earlier is not None else tuple(added)
        found[name] = Hunk(path, name, earlier.header if earlier else header[:MAX_HEADER_CHARACTERS], lines)

    for raw in block.split("\n"):
        line = raw.removesuffix("\r")
        match = HUNK_HEADER.match(line)
        if match is not None:
            finish()
            header = line[match.end() :].strip()
            kept = behaves = False
            added = []
            start = whole_number.parse(match.group(1))
            if start is None:  # git numbers a hunk in ASCII digits; one it did not write names no line to read
                header = None
                continue
            new_line = start
            continue
        if header is None:
            continue
        if line.startswith("+"):
            added.append(new_line)
            behaves = behaves or adds_behavior(line[1:])
            new_line += 1
        elif line.startswith(" ") or line == "":
            kept = kept or line.startswith(" ")
            new_line += 1
        elif line.startswith("-"):
            kept = True
    finish()
    return list(found.values())


def search_pattern(name: str) -> str:
    """An extended regular expression matching `name` as a whole word; a name is letters, digits, and underscores."""
    return f"(^|[^A-Za-z0-9_]){name}([^A-Za-z0-9_]|$)"


def gather(
    blocks: Mapping[str, str],
    *,
    new_files: Collection[str],
    reviewed: Collection[str] | None,
    search: Search,
    held: Mapping[str, str] | None = None,
) -> SharedPathLeads:
    """The leads of a change, from each modified file's diff block in `blocks`, in diff order: a file in `new_files`,
    which the change adds, has none, and on an incremental re-review only the files in `reviewed` give them. Each
    candidate's function is searched for, as `source-search` searches the head, until MAX_CHECKED_PER_RUN searches; a
    lead is one another file names, past the hunk's own file and the files the change adds. A search may name a file by
    its repository path or, for one in `held`, by the path `held` gives, where the snapshot holds it. A candidate not
    searched, at the limit or because its search failed, is listed by path under `unchecked`."""
    held = held or {}
    leads: list[SharedPathLead] = []
    unchecked: list[str] = []
    checked = 0
    added = {*new_files, *(held[path] for path in new_files if path in held)}
    for path, block in blocks.items():
        if path in new_files or (reviewed is not None and path not in reviewed):
            continue
        for hunk in hunks(path, block):
            if checked >= MAX_CHECKED_PER_RUN:
                unchecked.append(path)
                continue
            checked += 1
            try:
                matches, more = search(search_pattern(hunk.function))
            except SearchError:
                unchecked.append(path)
                continue
            own = {path, held.get(path, path)}
            callers = [(found, line) for found, line, _ in matches if found not in own and found not in added]
            if not callers:
                continue
            leads.append(
                {
                    "path": path,
                    "function": hunk.function,
                    "header": hunk.header,
                    "added_lines": sorted(set(hunk.added)),
                    "callers": len(callers),
                    "callers_complete": not more,
                    "caller_locations": [
                        {"path": found, "line": int(line)} for found, line in callers[:MAX_CALLER_LOCATIONS]
                    ],
                }
            )
    return {"leads": leads, "unchecked": unchecked}


def role_leads(leads: SharedPathLeads | None, files: Iterable[str]) -> tuple[list[SharedPathLead], int]:
    """The leads in a role's files, at most MAX_LEADS_PER_ROLE, and how many more of its candidates its prompt leaves
    out: leads past that limit and candidates the run did not search."""
    if leads is None:
        return [], 0
    scope = set(files)
    own = [lead for lead in leads["leads"] if lead["path"] in scope]
    unchecked = sum(1 for path in leads["unchecked"] if path in scope)
    return own[:MAX_LEADS_PER_ROLE], len(own[MAX_LEADS_PER_ROLE:]) + unchecked
