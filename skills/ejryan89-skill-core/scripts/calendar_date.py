"""The one reader of a date or a time in text a script did not write, such as a record's.

`fromisoformat` alone reads more than the forms the repository writes: the basic form `20261109`, a week date such as
`2026-W45-1`, an hour with no minutes, on some interpreters digits of other scripts, and on some hour 24. A regular
expression on `\\d` passes every script's digits and never asks whether the day exists. Each reader here takes ASCII
digits in one form, whatever the interpreter.

A date is `YYYY-MM-DD`, a day the calendar has. A time is a date alone, its midnight, or a date, `T` or a space, and
`HH:MM`, then `:SS`, which may hold a fraction, then `Z` or an offset as `+HH:MM` or `-HH:MM`; the seconds and the
offset may be left out. A time with no offset is UTC, unless the caller requires one, and a time whose UTC date the
calendar cannot hold is no time.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

# The written form alone: ASCII digits, which `\d` is not, in the extended form with its hyphens.
DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MOMENT_FORMAT = re.compile(
    DATE_FORMAT.pattern + r"(?:[T ](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]+)?)?"
    r"(?P<offset>Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?"
)
# What an error says a time must be, where one with no offset is UTC and where the offset is required.
MOMENT = "an ISO 8601 time such as 2026-01-31T10:00:00Z"
MOMENT_WITH_OFFSET = "an ISO 8601 time with its offset such as 2026-01-31T10:00:00Z"


def parse(text: str) -> date | None:
    """The date `text` writes as YYYY-MM-DD in ASCII digits, or None when it writes another form or a day the calendar
    lacks."""
    if not DATE_FORMAT.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def utc_moment(text: str, *, offset_required: bool = False) -> datetime | None:
    """The time `text` writes, in UTC, or None when it writes no time in the one form, or none with an offset where one
    is required."""
    written = MOMENT_FORMAT.fullmatch(text)
    if written is None or (offset_required and written["offset"] is None):
        return None
    try:
        moment = datetime.fromisoformat(text)
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):  # a day the calendar lacks, or a time whose UTC date it cannot hold
        return None


def required_date(text: str) -> date:
    """The date `parse` reads, or a ValueError where it reads none."""
    found = parse(text)
    if found is None:
        raise ValueError("not a YYYY-MM-DD date")
    return found


def required_moment(text: str) -> datetime:
    """The time `utc_moment` reads, or a ValueError where it reads none."""
    found = utc_moment(text)
    if found is None:
        raise ValueError(f"not {MOMENT}")
    return found
