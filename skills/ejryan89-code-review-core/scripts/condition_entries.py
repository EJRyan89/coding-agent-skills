"""The entries a condition script finds, such as the functions no test names, and the answer its route's reviewer
gives for each.

A script writes its entries as data, apart from the text it writes, because that text quotes the pull request: code
shaped like an entry cannot add one that a result must answer, remove one, or renumber one. `read_entries` reads
them, `give` numbers the ones a reviewer is given, `read_answers` holds its result to answering each, and
`read_reviewer_entries` reads the account of them an adapter result and a record hold. Each refusal is the given
reader's, so a caller's own error type and its rule on quoting a value apply."""

from __future__ import annotations

import stat
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from flat_text import flat_text
from review_io import CONTENT_ERRORS, parse_json, read_text_at_most
from typed_fields import FieldReader

# What a script may write. No reviewer reads this file, so it is bounded only to keep a runaway script's out.
ENTRIES_FILE_BYTES = 16 * 1024 * 1024
# What one reviewer is given: at most this many entries, in a file of at most this many bytes, its script's own lines
# included. The rest are named in the report.
ENTRIES_GIVEN = 40
GIVEN_BYTES = 64 * 1024
NAME_CHARACTERS = 200
REASON_CHARACTERS = 200
# How many entries a reviewer was not given the record names; the rest are counted.
NAMED_ENTRIES = 50

Answer = Literal["reported", "clear", "unreported"]
ANSWERS: tuple[Answer, ...] = ("reported", "clear", "unreported")

ANSWERS_FIELD = """
  "answers": [
    {"entry": "<E1>", "answer": "reported | clear | unreported",
      "finding": <index of the finding above that reports it, only when reported>,
      "reason": "<one line of at most 200 characters, only when not reported>"}
  ],"""
ANSWERS_RULE = """

`answers` must contain exactly one item for each entry of CONDITION_FILE, here {entries}; answer
for no other. `reported` names, in `finding`, the 0-based index of the finding in your `findings`
that reports the entry. `clear` says in `reason` why your instructions ask for no finding.
`unreported` says in `reason` what is wrong when no added line can hold the finding, or why you
could not judge the entry."""


class Entry(TypedDict):
    """One thing a condition script found: the changed file and line it is at, the line None for a whole file, a
    one-line name, and the text a reviewer judges it by, None for one the script only names."""

    path: str
    line: int | None
    name: str
    text: str | None


class GivenEntry(TypedDict):
    """An entry a reviewer was given, by the ID its text opens with."""

    id: str
    path: str
    line: int | None
    name: str


class GivenEntries(TypedDict):
    """A reviewer's entries: how many were found in the files it reviews, those it was given, and the names of those it
    was not, at most NAMED_ENTRIES."""

    found: int
    given: list[GivenEntry]
    not_given: list[str]


class EntryAnswer(TypedDict):
    """A reviewer's answer for an entry: `reported`, with the index of its finding, or another with a reason."""

    entry: str
    answer: Answer
    finding: NotRequired[int]
    reason: NotRequired[str]


class RecordedAnswer(TypedDict):
    """An answer with the entry it is for. Its finding is a candidate key in an adapter result and an ID in a record."""

    entry: str
    path: str
    line: int | None
    name: str
    answer: Answer
    finding: NotRequired[str]
    reason: NotRequired[str]


class ReviewerEntries(TypedDict):
    """A reviewer's entries and answers as an adapter result and a record hold them."""

    reviewer: str
    found: int
    not_given: list[str]
    answers: list[RecordedAnswer]


def read_entries(file: Path, changed: Collection[str], reader: FieldReader, name: str) -> list[Entry] | None:
    """The entries a script wrote at `file`, or None when it wrote none. A refusal names them as `name`, and an entry
    in a file that is none of `changed` is refused."""
    try:
        status = file.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(status.st_mode):
        raise reader.fail(name, "a regular file", "something else")
    expected = "a list written as JSON"
    try:
        text = read_text_at_most(file, ENTRIES_FILE_BYTES)
        value = None if text is None else parse_json(text)
    except CONTENT_ERRORS:
        raise reader.fail(name, expected, "text that is not valid JSON") from None
    if text is None:
        raise reader.fail(name, f"{expected} in at most {ENTRIES_FILE_BYTES:,} bytes", "a longer file")
    entries: list[Entry] = []
    for index, item in enumerate(reader.array(value, name)):
        where = f"{name}[{index}]"
        given = reader.json_object(item, where, required={"path", "line", "name"}, optional={"text"})
        path = reader.repository_path(given["path"], f"{where}.path")
        if path not in changed:
            raise reader.fail(f"{where}.path", "a file the change names", reader.describe(path))
        entries.append(
            {
                "path": path,
                "line": _read_line(reader, given["line"], where),
                "name": reader.string(given["name"], f"{where}.name", single_line=True, maximum=NAME_CHARACTERS),
                "text": reader.string(given["text"], f"{where}.text") if "text" in given else None,
            }
        )
    return entries


def _read_line(reader: FieldReader, value: object, where: str) -> int | None:
    return None if value is None else reader.integer(value, f"{where}.line", minimum=1)


def entry_label(entry: Entry | GivenEntry | RecordedAnswer) -> str:
    """An entry as a report names it, on one line: `path:line name`, or `path name` for a whole file's."""
    place = entry["path"] if entry["line"] is None else f"{entry['path']}:{entry['line']}"
    return flat_text(f"{place} {entry['name']}")


def give(entries: Sequence[Entry], files: Collection[str], opening: bytes) -> tuple[bytes, GivenEntries]:
    """The file a reviewer of `files` is given, `opening` and then its entries' text, each numbered, and what it was
    given. An entry that does not fit is only named, and a later one that fits is still given, so one long entry keeps
    no other from the reviewer."""
    own = [entry for entry in entries if entry["path"] in files]
    parts = [opening.removesuffix(b"\n") + b"\n"] if opening else []
    size = sum(map(len, parts))
    given: list[GivenEntry] = []
    left: list[str] = []
    for entry in own:
        identity = f"E{len(given) + 1}"
        text = b"" if entry["text"] is None else f"{identity} {entry['text'].removesuffix('\n')}\n".encode()
        # One byte for the blank line that parts an entry from what stands before it.
        if not text or len(given) == ENTRIES_GIVEN or size + 1 + len(text) > GIVEN_BYTES:
            left.append(entry_label(entry))
            continue
        parts.append(text)
        size += 1 + len(text)
        given.append({"id": identity, "path": entry["path"], "line": entry["line"], "name": entry["name"]})
    return b"\n".join(parts), {"found": len(own), "given": given, "not_given": left[:NAMED_ENTRIES]}


def given_range(given: int) -> str:
    """The IDs of the first `given` entries, as a prompt names them."""
    return "E1" if given == 1 else f"E1 to E{given}"


def answers_rule(given: int, found: int) -> str:
    """The output contract's rule for a reviewer's answers."""
    return ANSWERS_RULE.format(entries=given_range(given) + (f" of the {found:,} found" if found > given else ""))


def read_answers(
    reader: FieldReader, value: object, path: str, given: Sequence[GivenEntry], findings: int
) -> list[EntryAnswer]:
    """A result's answers in the order of the entries it was given, exactly one for each. Each refusal names an answer
    by its position, or a missing one by the ID the prompt gave, and never by text the reviewer or the author wrote."""
    items = reader.array(value, path)
    if items and not given:
        raise reader.fail(path, "left out, since you were given no entries", f"{len(items)} answers")
    known = {entry["id"] for entry in given}
    answers: dict[str, EntryAnswer] = {}
    for index, item in enumerate(items):
        where = f"{path}[{index}]"
        answer = reader.json_object(item, where, required={"entry", "answer"}, optional={"finding", "reason"})
        identity = reader.string(answer["entry"], f"{where}.entry")
        if identity not in known:
            raise reader.fail(f"{where}.entry", "the ID of an entry you were given", reader.describe(identity))
        if identity in answers:
            raise reader.fail(f"{where}.entry", "an entry no earlier answer names", "one that is answered")
        kind: Answer = reader.one_of(answer["answer"], f"{where}.answer", ANSWERS)
        answers[identity] = {"entry": identity, "answer": kind}
        if _names_finding(reader, answer, kind, where):
            finding = reader.integer(answer.get("finding"), f"{where}.finding", minimum=0)
            if finding >= findings:
                raise reader.fail(f"{where}.finding", "the index of one of your findings", f"integer {finding}")
            answers[identity]["finding"] = finding
        else:
            answers[identity]["reason"] = _read_reason(reader, answer, where)
    if missing := [entry["id"] for entry in given if entry["id"] not in answers]:
        raise reader.fail(path, "one answer for each entry you were given", f"none for {', '.join(missing)}")
    return [answers[entry["id"]] for entry in given]


def _names_finding(reader: FieldReader, answer: Mapping[str, Any], kind: Answer, where: str) -> bool:
    """Whether an answer names the finding that reports its entry, once the field its kind does not take is absent."""
    reported = kind == "reported"
    refused = "reason" if reported else "finding"
    if refused in answer:
        raise reader.fail(
            f"{where}.{refused}",
            f"left out of an answer that is {'reported' if reported else 'not reported'}",
            reader.describe(answer[refused]),
        )
    return reported


def _read_reason(reader: FieldReader, answer: Mapping[str, Any], where: str) -> str:
    return reader.string(
        answer.get("reason"), f"{where}.reason", single_line=True, trimmed=True, maximum=REASON_CHARACTERS
    )


def read_reviewer_entries(reader: FieldReader, value: object, path: str, findings: Collection[str]) -> None:
    """Refuse an adapter result's or a record's account of its reviewers' entries that is not one: each reviewer once,
    each answer with its entry, and a reported one naming one of `findings`."""
    seen: set[str] = set()
    for index, item in enumerate(reader.array(value, path)):
        where = f"{path}[{index}]"
        given = reader.json_object(item, where, required={"reviewer", "found", "not_given", "answers"})
        reviewer = reader.string(given["reviewer"], f"{where}.reviewer")
        if reviewer in seen:
            raise reader.fail(f"{where}.reviewer", "named once", "a reviewer an earlier item names")
        seen.add(reviewer)
        found = reader.integer(given["found"], f"{where}.found", minimum=1)
        names = reader.array(given["not_given"], f"{where}.not_given", maximum=NAMED_ENTRIES)
        for position, name in enumerate(names):
            reader.string(name, f"{where}.not_given[{position}]", single_line=True)
        answered = _read_recorded_answers(reader, given["answers"], f"{where}.answers", findings)
        if found < answered + len(names):
            expected = f"at least the {answered + len(names)} entries answered or named"
            raise reader.fail(f"{where}.found", expected, reader.describe(found))


def _read_recorded_answers(reader: FieldReader, value: object, path: str, findings: Collection[str]) -> int:
    """How many answers an account holds, each read."""
    seen: set[str] = set()
    for index, item in enumerate(reader.array(value, path, maximum=ENTRIES_GIVEN)):
        where = f"{path}[{index}]"
        required = {"entry", "path", "line", "name", "answer"}
        answer = reader.json_object(item, where, required=required, optional={"finding", "reason"})
        identity = reader.string(answer["entry"], f"{where}.entry", single_line=True)
        if identity in seen:
            raise reader.fail(f"{where}.entry", "an entry no earlier answer names", "one that is answered")
        seen.add(identity)
        reader.repository_path(answer["path"], f"{where}.path")
        _read_line(reader, answer["line"], where)
        reader.string(answer["name"], f"{where}.name", single_line=True, maximum=NAME_CHARACTERS)
        kind = reader.one_of(answer["answer"], f"{where}.answer", ANSWERS)
        if _names_finding(reader, answer, kind, where):
            if (finding := reader.string(answer.get("finding"), f"{where}.finding")) not in findings:
                raise reader.fail(f"{where}.finding", "a finding listed beside it", reader.describe(finding))
        else:
            _read_reason(reader, answer, where)
    return len(seen)
