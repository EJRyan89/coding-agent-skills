"""Regression suite for calendar_date: a YYYY-MM-DD date in ASCII digits that the calendar has, a time in the one form
it reads, and nothing else."""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import calendar_date


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("2026-11-09", date(2026, 11, 9), id="a-day"),
        pytest.param("2028-02-29", date(2028, 2, 29), id="a-leap-day"),
        pytest.param("0001-01-01", date(1, 1, 1), id="the-first-day"),
    ],
)
def test_a_date_written_yyyy_mm_dd_is_read(text: str, expected: date) -> None:
    assert calendar_date.parse(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("\u0662\u0660\u0662\u0666-\u0661\u0661-\u0660\u0669", id="arabic-indic-digits"),
        pytest.param("\uff12\uff10\uff12\uff16-11-09", id="fullwidth-digits"),
        pytest.param("2026-13-45", id="no-such-month"),
        pytest.param("2026-02-30", id="no-such-day"),
        pytest.param("2027-02-29", id="no-leap-day"),
        pytest.param("0000-01-01", id="year-zero"),
        pytest.param("20261109", id="basic-form"),
        pytest.param("2026-W45-1", id="week-date"),
        pytest.param("2026-11-09T00:00", id="a-time-after-it"),
        pytest.param(" 2026-11-09", id="leading-space"),
        pytest.param("2026-11-09\n", id="trailing-newline"),
        pytest.param("2026-1-09", id="one-digit-month"),
        pytest.param("", id="empty"),
    ],
)
def test_any_other_text_is_no_date(text: str) -> None:
    assert calendar_date.parse(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "2026-11-23T10:20:30.123456+00:00", datetime(2026, 11, 23, 10, 20, 30, 123456, UTC), id="isoformat"
        ),
        pytest.param("2026-11-23T10:20:30+00:00", datetime(2026, 11, 23, 10, 20, 30, 0, UTC), id="whole-seconds"),
        pytest.param("2026-11-23T10:20:30Z", datetime(2026, 11, 23, 10, 20, 30, 0, UTC), id="z"),
        pytest.param("2026-11-23T10:20:30.5Z", datetime(2026, 11, 23, 10, 20, 30, 500000, UTC), id="a-tenth"),
        pytest.param(
            "2026-11-23T10:20:30.1234567Z", datetime(2026, 11, 23, 10, 20, 30, 123456, UTC), id="seven-digits"
        ),
        pytest.param("2026-11-23T10:20Z", datetime(2026, 11, 23, 10, 20, 0, 0, UTC), id="no-seconds"),
        pytest.param("2026-11-23 10:20:30Z", datetime(2026, 11, 23, 10, 20, 30, 0, UTC), id="a-space"),
        pytest.param("2026-11-23T10:20:30", datetime(2026, 11, 23, 10, 20, 30, 0, UTC), id="no-offset-is-utc"),
        pytest.param("2026-11-23", datetime(2026, 11, 23, 0, 0, 0, 0, UTC), id="a-date-is-its-midnight"),
        pytest.param("2026-11-23T23:30:00-05:00", datetime(2026, 11, 24, 4, 30, 0, 0, UTC), id="west-of-utc"),
        pytest.param("2026-11-23T01:30:00+05:30", datetime(2026, 11, 22, 20, 0, 0, 0, UTC), id="east-of-utc"),
    ],
)
def test_a_time_in_the_one_form_is_read_as_its_utc_moment(text: str, expected: datetime) -> None:
    found = calendar_date.utc_moment(text)
    assert found is not None
    assert found == expected
    assert found.tzinfo is UTC
    assert calendar_date.required_moment(text) == expected


NO_TIME = [
    pytest.param("20261123T102030Z", id="basic-form"),
    pytest.param("2026-11-23T102030Z", id="basic-time"),
    pytest.param("20261123", id="basic-date"),
    pytest.param("2026-W47T10", id="week-with-an-hour"),
    pytest.param("2026-W47-1", id="week-date"),
    pytest.param("2026-W47-1T10:20:30Z", id="week-date-with-a-time"),
    pytest.param("2026-11-23T10Z", id="an-hour-alone"),
    pytest.param("2026-11-23T10:20:30,5Z", id="comma-fraction"),
    pytest.param("2026-11-23T10:20:30.Z", id="empty-fraction"),
    pytest.param("2026-11-23T10:20.5Z", id="fraction-of-a-minute"),
    pytest.param("2026-11-23T10:20:30+0000", id="basic-offset"),
    pytest.param("2026-11-23T10:20:30+00", id="hour-offset"),
    pytest.param("2026-11-23T10:20:30+01:00:30", id="offset-with-seconds"),
    pytest.param("2026-11-23T10:20:30+01:60", id="no-such-offset-minute"),
    pytest.param("2026-11-23T10:20:30+24:00", id="no-such-offset-hour"),
    pytest.param("2026-11-23T10:20:30z", id="lowercase-z"),
    pytest.param("2026-11-23t10:20:30Z", id="lowercase-t"),
    pytest.param("2026-11-23_10:20:30Z", id="another-separator"),
    pytest.param("2026-11-23T10:20:30 Z", id="a-space-before-the-offset"),
    pytest.param("2026-11-23Z", id="a-date-with-an-offset"),
    pytest.param("2026-11-23T24:00:00Z", id="hour-24"),
    pytest.param("2026-11-23T10:60:00Z", id="no-such-minute"),
    pytest.param("2026-11-23T10:20:60Z", id="leap-second"),
    pytest.param("2026-02-30T10:20:30Z", id="no-such-day"),
    pytest.param("0001-01-01T00:00:00+01:00", id="before-the-first-utc-moment"),
    pytest.param("9999-12-31T23:59:59-01:00", id="after-the-last-utc-moment"),
    pytest.param("\u0662\u0660\u0662\u0666-\u0661\u0661-\u0662\u0663T10:20:30Z", id="arabic-indic-digits"),
    pytest.param(" 2026-11-23T10:20:30Z", id="leading-space"),
    pytest.param("2026-11-23T10:20:30Z\n", id="trailing-newline"),
    pytest.param("yesterday", id="a-word"),
    pytest.param("", id="empty"),
]


@pytest.mark.parametrize("text", NO_TIME)
def test_any_other_text_is_no_time(text: str) -> None:
    assert calendar_date.utc_moment(text) is None
    with pytest.raises(ValueError, match=r"^not an ISO 8601 time such as 2026-01-31T10:00:00Z$"):
        calendar_date.required_moment(text)


@pytest.mark.parametrize("text", ["2026-11-23T10:20:30", "2026-11-23 10:20", "2026-11-23"])
def test_a_time_with_no_offset_is_no_time_where_one_is_required(text: str) -> None:
    assert calendar_date.utc_moment(text, offset_required=True) is None


@pytest.mark.parametrize("text", ["2026-11-23T10:20:30Z", "2026-11-23T10:20:30-00:00", "2026-11-23T05:20:30-05:00"])
def test_a_time_with_its_offset_is_read_where_one_is_required(text: str) -> None:
    assert calendar_date.utc_moment(text, offset_required=True) == datetime(2026, 11, 23, 10, 20, 30, 0, UTC)


def test_a_required_date_is_the_date_or_an_error() -> None:
    assert calendar_date.required_date("2026-11-09") == date(2026, 11, 9)
    with pytest.raises(ValueError, match=r"^not a YYYY-MM-DD date$"):
        calendar_date.required_date("20261109")
