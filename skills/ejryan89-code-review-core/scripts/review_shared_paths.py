"""Leads to changes in code the base branch already ran, for the reviewer of each to check for a missing feature gate.

A change that adds a condition, a return, or a write inside a function every deployment already runs changes what
every deployment does, whether or not it uses the feature the change is for. `prepare` finds such changes by rule and
gives each to the reviewer whose scope holds it as a lead: a hunk of a file the change modifies, which keeps lines the
base had, whose header names the function git found around it, one of whose added lines holds a word or an operator
that adds behavior, and whose function's name another file the base already had also holds. A lead is never a
verdict, and a change no lead names can still be ungated: a hunk whose header does not read as a function's
declaration, such as one in a language whose functions git does not find, or a function no other file names, is never a
lead.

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
from review_documents import is_prose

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
# The words and operators an added line holds when it adds behavior: control flow, conditions, and the statements that
# write data, matched in any case, as SQL takes them and as Visual Basic and PowerShell write them.
BEHAVIOR_WORDS = frozenset(
    {
        *("if", "else", "elif", "when", "case", "switch", "return", "throw", "raise", "continue", "break", "goto"),
        *("yield", "not", "and", "or", "update", "delete", "insert", "merge", "set", "where", "exec"),
    }
)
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
        "elseif",
        "elsif",
        "except",
        "when",
        "case",
        "class",
    }
)
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A word that stands before a parenthesis and is never the name a header declares, as written: a modifier, the keyword
# of a group or of PowerShell's parameters, an operator C++ spells as a word, or one of SQL's. Written otherwise, as in
# C#'s `Import(`, or after a function's keyword, as in Python's `def export(`, it is a name.
RESERVED = frozenset(
    {
        *(
            "abstract",
            "const",
            "default",
            "export",
            "extern",
            "import",
            "internal",
            "let",
            "override",
            "private",
            "protected",
        ),
        *("public", "readonly", "sealed", "static", "unsafe", "var", "virtual", "param", "Param"),
        *("and", "not", "or"),
        *("AND", "AS", "BY", "EXISTS", "FROM", "IN", "KEY", "NOT", "ON", "OR", "TABLE", "VALUES", "WHERE"),
    }
)
FUNCTION_KEYWORD = re.compile(r"\b(?:def|fn|fun|func|function|sub)\s")
# The modifiers C# lets stand before the parentheses of a tuple a method returns.
TUPLE_MODIFIERS = frozenset(
    {
        *("abstract", "extern", "internal", "new", "override", "partial", "private", "protected", "public", "readonly"),
        *("ref", "sealed", "static", "unsafe", "virtual"),
    }
)

# A routine's name after its kind, whole: past its schema, its type, or a scope, perhaps bracketed or quoted, and with
# the hyphens a PowerShell or a shell name holds. A colon parts a Lua method from its table, whose header opens no brace
# after the parameters; where one does, the colon is in a shell function's name.
ROUTINE_NAME = (
    r"(?:(?:\[[^\]]+\]|\"[^\"]+\"|`[^`]+`|[^\W\d]\w*)(?:\.|::|(?i:(?<=global)|(?<=local)|(?<=private)|(?<=script)):"
    r"|:(?=\w+\s*\((?!\s*\)\s*\{))))*+"
    r"(?P<quote>[\[\"`])?(?P<name>[^\W\d]\w*+(?:-\w++)*+)(?(quote)[\]\"`])"
)
# The header of a SQL statement that creates or alters what it names, and of one that does so to a routine. Up to two
# words stand between, such as `OR REPLACE`'s `TEMPORARY`; `ALTER TABLE Orders ENABLE TRIGGER` has more.
SQL_STATEMENT = re.compile(r"(?:ALTER|CREATE)\s+\w", re.IGNORECASE)
SQL_ROUTINE = re.compile(
    r"(?:ALTER|CREATE)\s+(?:OR\s+(?:ALTER|REPLACE)\s+)?(?:DEFINER\s*=\s*\S+\s+)?(?:\w+\s+){0,2}?"
    rf"(?:FUNCTION|PROC|PROCEDURE|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?{ROUTINE_NAME}(?=[\s(;]|\Z)",
    re.IGNORECASE,
)
# A header that opens with a routine's kind, past JavaScript's modifiers, Pascal's `class`, or Fortran's type with an
# argument, and past the outputs MATLAB writes before the name. What follows the name tells a declaration from prose
# about a function, and a colon that parts it from its type from one in a shell function's name.
ROUTINE = re.compile(
    r"(?:class\s+|(?:(?:async|declare|default|export)\s+)+"
    r"|(?:\w+\s+)*?(?:character|class|complex|integer|logical|real|type)\s*\([^()]*\)\s*(?:\w+\s+)*?)?"
    r"(?:FILTER|FUNCTION|PROC|PROCEDURE)\s+(?:(?:\w+|\[[^\]]*\])\s*=\s*(?=\w))?"
    rf"{ROUTINE_NAME}(?!:[\w:.-]++\s*(?:[({{#]|\Z))\s*(?:\Z|[({{;:<#%]|(?<=\s)(?:--?\w|(?:AS|IS|RETURN)\b))",
    re.IGNORECASE,
)

# The most bytes of a line git writes in a hunk header; it then trims the spaces the cut leaves at the end.
GIT_HEADER_BYTES = 80

# What a name holds, which the search for its callers reads as it is: no character that means another in an expression.
NAME = re.compile(r"[^\W\d]\w*+(?:-\w++)*+")

# What may stand before a function's parameters, once the lists and the specifiers' arguments before them are out:
# words, perhaps qualified, and the marks of a pointer, a reference, a nullable type, or an annotation, then the name,
# perhaps with Ruby's or Scala's mark. Any other mark opens a base, a body, a value, or a second declaration.
DECLARATION = re.compile(
    r"(?:\"[^\"]*\"|::|[\w\s$.@*&?^~#])*?(?<![\w$])\$?(?P<name>[^\W\d]\w*+)(?:[?!]?\s*|(?<=\w)=)\Z"
)
# A function that a name is given, as JavaScript writes one: the mark that gives it, then the function's keyword, an
# arrow function's one parameter, or the parenthesis its parameters open with. An object's property is given one by a
# colon, which a type's member also has, so only `async`, the keyword, or a body tells it.
ASSIGNED = re.compile(
    r"=\s*(?:(?:async\s+)?(?P<keyword>function)(?![\w$.])(?:\s*\*?\s*(?P<own>[\w$]++)\s*(?:[(<]|\Z))?"
    r"|async\s+[\w$]++\s*=?\Z|(?P<waits>async\b\s*)?(?:[\w$]++\s*=>|(?:<[^()]*>\s*)?(?P<opens>\()))"
)
PROPERTY = re.compile(
    r"\$?(?P<name>[^\W\d]\w*+)\s*:\s*(?:(?:async\s+)?function(?![\w$.])|async\s*\(|(?:async\s+)?[\w$]++\s*=>\s*\{"
    r"|\((?:[^()]|\([^()]*\))*+\)[^=]*=>\s*\{)"
)
# What a function is given to: a name, past its modifiers, its decorators, a type before it, what it is a member of, and
# the targets before it, perhaps with its own type.
TARGET = re.compile(
    r"(?:@[\w.$]++(?:\([^()]*\))?\s+)*(?P<words>(?:[\w$]++\s+)*(?:[\w$.]++(?:<[^()=]*>)?[\[\]?]*\s+)?)"
    r"(?:[\w$.]++\s*=\s*)*(?:[\w$]++\.)*#?\$?(?P<name>[^\W\d]\w*+)[?!]?(?P<type>\s*:(?!:).*)?"
)
# The first of an arrow function's parameters, which tells it from a value's group where the parenthesis does not close.
FIRST_PARAMETER = re.compile(r"\s*(?:\Z|[{\[]|\.{3}|[\w$]+\s*(?:,|\??\s*:|=(?![=>])))")
# What stands for a module and not a name its callers write, as in `module.exports = (order) => {`.
MODULE_NAMES = frozenset({"default", "exports"})
# The declarator of a function pointer, or of a function that returns one, whose name is inside the parentheses, or as
# much of it as git left, and the type before one that stands on the next line.
POINTED_TYPE = re.compile(r"\b(?:bool|char|double|float|int|long|short|signed|unsigned|void)\s+\Z")
POINTER = re.compile(r"\s*[*^&][\s*]*(?:const\b\s*)?\w*\s*(?:\)\s*(?:\(|\Z)|[(\[]|\Z)")

# A type's declaration in what stands before a header's parameters, where no other rule refuses it. A keyword that only
# declares a type does so whatever word follows it, apart from Swift's `class func` and C++'s
# `class Gate *make(int value)`. C's `struct`, `enum`, and `union` also stand before the type a function returns, as in
# `struct node *new_node(int value)`, so those declare a type only when its name ends the declaration. Haskell's
# `instance` needs a capital, as a variable's type may be one.
TYPE_NAME = r"[^\W\d][\w$.]*+(?:::[\w$]++)*+"
TYPE_HEADER = re.compile(
    r"(?<![\w@$.:-])(?:(?:delegate|record|trait|type|typedef)\s+\w"
    rf"|class\s+(?!func\b|{TYPE_NAME}\s*[*&])\w|instance\s+[A-Z]|(?:enum|struct|union)\s+{TYPE_NAME}\s*\Z)"
    r"|@(?:implementation|interface)\b"
)
# A header whose type's keyword stands right before a parenthesis: Go's group of types, OCaml's type parameters,
# Haskell's constraint, MATLAB's attributes, the receiver of C#'s and Scala's extensions, or a delegate's tuple.
OPENING_TYPE = re.compile(r"(?:\A(?:classdef|extension|instance|type)|\bdelegate)\s+\Z")
# Visual Basic's generic type, whose type parameters stand in the header's first parentheses, and its delegate.
VISUAL_BASIC_TYPE = re.compile(
    r"\b(?:Class|Interface|Structure)\s+\w+\s*\(\s*(?:Of\b|O?\Z)|\bDelegate\s+(?:Function|Sub)\b"
)
# What no function's declaration holds before its name: a word of a statement, of a type's clause, or of SQL, in lower
# or in upper case, as `Select` may be a type; an article or another word of prose, whose `A` may be a type where no
# space stands before the parenthesis; an operator's keyword, whose operator is no name a caller writes, apart from
# Kotlin's modifier; the parameters F# and OCaml write without parentheses; and nothing but a name past a dot, which
# calls a method.
STATEMENT_WORDS = (
    "and|assert|await|by|case|delete|elif|else|exec|execute|extends|for|foreach|from|if|implements|in|insert|into|is"
    "|join|not|or|permits|print|raise|return|select|throw|unless|until|when|where|while|with|yield"
)
NOT_A_DECLARATION = re.compile(
    rf"(?<![\w$.@])(?:(?:{STATEMENT_WORDS}|{STATEMENT_WORDS.upper()}|a|an|of|that|the|to|As|The)\s+[\w$@\"]"
    r"|operator\b(?!\s+(?:\w+\s+)*?fun\b))"
    r"|\A(?:new\s|An?\s.*\s\Z|(?i:declare)\s+@|let\s+(?:(?:inline|internal|mutable|private|public|rec)\s+)*+\w+\s+\w"
    r"|[\w$]+(?:\.[\w$]+)+\s*\Z)"
)
# A specifier, or an attribute, whose parentheses hold an argument and come before what the header declares.
SPECIFIERS = frozenset({"__attribute__", "__declspec", "alignas", "decltype", "explicit"})
# A tuple a C# method with no modifier returns, as an interface declares one.
BARE_TUPLE = re.compile(r"\A\([^(),]*,[^()]*\)[?\[\]]*\s*(?=\w)")
ATTRIBUTE = re.compile(r"@[\w.]+\s*\Z")
TEMPLATE = re.compile(r"(?:export\s+)?template\b")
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


def opens_an_argument(text: str, before: str) -> bool:
    """Whether the parenthesis after `before`, the text since the last list, comes before what the header declares: it
    holds the argument of one of SPECIFIERS, of an attribute, or of Rust's `pub`, a C++ template's constraint, or a
    tuple a C# method returns."""
    words = WORD.findall(before)
    if (words[-1:] and words[-1] in SPECIFIERS) or ATTRIBUTE.search(before):
        return True
    if TEMPLATE.match(text):
        return words[-1:] == ["requires"] or before.strip() in {"&&", "||"}
    return words == ["pub"] or (bool(words) and before[-1:].isspace() and TUPLE_MODIFIERS.issuperset(words))


def split_at_parenthesis(text: str) -> tuple[str, str | None]:
    """The text on each side of its first parenthesis outside a list in angle or square brackets and past a specifier's
    argument, with those lists and arguments before it taken out; None after when it has none, such as a header git cut
    inside a list."""
    before: list[str] = []
    start = 0
    opened: list[str] = []
    for match in BRACKET.finditer(text):
        bracket = match.group()
        if bracket in OPENERS.values():
            if not opened:
                part = text[start : match.start()]
                if bracket == "(":
                    if not opens_an_argument(text, part):
                        return " ".join([*before, part]), text[match.end() :]
                    part = part[: part.rfind(WORD.findall(part)[-1])] if WORD.search(part) else ""
                before.append(part)
            opened.append(bracket)
        elif opened and bracket in OPENERS:
            while bracket != ">" and opened[-1:] == ["<"]:  # an operator, such as Scala's `<:`, which opened no list
                opened.pop()
            if opened[-1:] == [OPENERS[bracket]]:
                opened.pop()
            if not opened:
                start = match.end()
    return " ".join(before if opened else [*before, text[start:]]), None


def opens_an_arrow(text: str, cut: bool, declared: bool) -> bool:
    """Whether `text`, which follows a parenthesis a value opens with, goes on as an arrow function: its parameters
    close before an arrow or its return type, or, where the header ends first and a `declared` variable takes the
    value, the first of them is one."""
    depth = 1
    for match in re.finditer(r"[()]", text):
        depth += 1 if match.group() == "(" else -1
        if depth == 0 and not (cut and match.end() == len(text)):
            return re.match(r"\s*(?:=>|:)", text[match.end() :]) is not None
    return declared and FIRST_PARAMETER.match(text) is not None and (bool(text.strip()) or not cut)


def assigned_name(header: str, cut: bool) -> tuple[bool, str | None]:
    """Whether the header gives a value to a name, and the name when the value is a function. A function's own name is
    known only inside it, so it counts only where a module takes the function."""
    value = ASSIGNED.search(header)
    if value is None:
        member = PROPERTY.match(header)
        return member is not None, member["name"] if member is not None else None
    left = header[: value.start()].rstrip()
    target = TARGET.fullmatch(left)
    if target is None:
        # A default stands past the mark that opens a function's parameters or a template's.
        return "(" not in left and left.count("<") <= left.count(">"), None
    if value["opens"]:
        declared = re.search(r"\b(?:const|let|var)\s", target["words"]) is not None and target["type"] is None
        if not opens_an_arrow(header[value.end() :], cut, declared or bool(value["waits"])):
            return FUNCTION_KEYWORD.match(header) is None, None  # Ruby's `def total=(value)` is a method
    whole = not cut or value.end() < len(header)
    if TYPE_HEADER.search(target["words"] + "x") or NOT_A_DECLARATION.search(target["words"] + "x"):
        return True, None
    if target["name"] in MODULE_NAMES:
        return True, value["own"] if whole else None
    return True, target["name"] if whole or value["keyword"] is None or value["own"] else None


def declared_name(header: str, cut: bool) -> str | None:
    """The function a header names before its parameters, past a specifier's argument, a returned tuple, and a Go
    method's receiver; None when what stands before them does not read as a function's declaration, or when git may have
    cut what would tell."""
    before, rest = split_at_parenthesis(BARE_TUPLE.sub("", header))
    if WORD.findall(before)[-1:] == ["func"] and rest is not None and ")" in rest:
        before, rest = split_at_parenthesis(rest.partition(")")[2])  # a Go method, whose receiver precedes its name
    if rest is None or OPENING_TYPE.search(before):
        return None
    if TYPE_HEADER.search(before) or NOT_A_DECLARATION.search(before):
        return None
    if POINTER.match(rest) and not FUNCTION_KEYWORD.search(before):  # Python's `def total(*items` is no pointer
        return None
    if not rest.strip() and (POINTED_TYPE.search(before) or (cut and before[-1:].isspace())):
        return None  # a function pointer's declarator may follow
    declaration = DECLARATION.match(before)
    return declaration["name"] if declaration is not None else None


def function_name(header: str) -> str | None:
    """The function a hunk header names, whole: a routine's name after its kind, hyphens included, else the name before
    the header's parameters. None when the header does not read as a function's declaration, such as a type's, whatever
    its base, its constraints, or its body holds, or one git cut inside or before the name: a missing name costs a
    reviewer a lead, and a wrong one sends them to other code. A statement or a line of prose gives none only where its
    words or marks show it is one: a call on its own, such as `register(loader)`, and a short line of prose with a
    parenthesis read as a declaration does, and give the word before the parenthesis."""
    if VISUAL_BASIC_TYPE.search(header):
        return None
    cut = len(header.encode(errors="replace")) >= GIT_HEADER_BYTES - 1
    routine = SQL_ROUTINE.match(header) or ROUTINE.match(header)
    name: str | None = None
    if routine is not None:
        name = None if cut and routine.end("name") == len(header) else routine["name"]
    elif not SQL_STATEMENT.match(header):
        assigned, name = assigned_name(header, cut)
        name = name if assigned else declared_name(header, cut)
    if name is None or NAME.fullmatch(name) is None or len(name) > MAX_NAME_CHARACTERS:
        return None
    if name.casefold() in NOT_A_NAME:
        return None
    return None if name in RESERVED and not FUNCTION_KEYWORD.search(header) else name


def adds_behavior(text: str) -> bool:
    """Whether an added line holds a word or an operator that adds behavior."""
    return any(word.casefold() in BEHAVIOR_WORDS for word in WORD.findall(text)) or any(
        operator in text for operator in OPERATORS
    )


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
    """An extended regular expression matching `name` as a whole word; a name is letters, digits, underscores, and
    hyphens, and one that holds a hyphen does not end at another."""
    other = "[^A-Za-z0-9_-]" if "-" in name else "[^A-Za-z0-9_]"
    return f"(^|{other}){name}({other}|$)"


def gather(
    blocks: Mapping[str, str],
    *,
    new_files: Collection[str],
    reviewed: Collection[str] | None,
    search: Search,
    held: Mapping[str, str] | None = None,
) -> SharedPathLeads:
    """The leads of a change, from each modified file's diff block in `blocks`, in diff order. A file in `new_files`,
    which the change adds, has none, nor does a document, and on an incremental re-review only the files in `reviewed`
    give them. Each candidate's function is searched for, as `source-search` searches the head, until
    MAX_CHECKED_PER_RUN searches; a lead is one another file names, past the hunk's own file and the files the change
    adds. A search may name a file by its repository path or, for one in `held`, by the path `held` gives, where the
    snapshot holds it. A candidate not searched, at the limit or because its search failed, is listed by path under
    `unchecked`."""
    held = held or {}
    leads: list[SharedPathLead] = []
    unchecked: list[str] = []
    checked = 0
    added = {*new_files, *(held[path] for path in new_files if path in held)}
    for path, block in blocks.items():
        if path in new_files or is_prose(path) or (reviewed is not None and path not in reviewed):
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
