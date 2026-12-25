"""The words a comparison of review text reads: a title's content words and the function words left out."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from review_words import MIN_CONTENT_LETTERS, STOPWORDS, content_words, flat_words


def test_a_content_word_holds_at_least_three_letters() -> None:
    assert MIN_CONTENT_LETTERS == 3


def test_a_title_s_content_words_are_its_case_folded_words_less_function_words_and_short_ones() -> None:
    assert content_words("New MISSING refusal and exit status 2 in days_old has no test") == {
        "new",
        "missing",
        "refusal",
        "exit",
        "status",
        "days_old",
        "test",
    }


def test_the_function_words_left_out_are_review_insights_rule_comparison_s_own() -> None:
    assert {"and", "has", "the", "with", "which", "there"} <= STOPWORDS
    assert not {"not", "never", "no", "test", "missing"} & STOPWORDS


@pytest.mark.parametrize(
    ("text", "words"),
    [
        # A leading underscore is not part of the word, as code_identifiers reads one.
        ("`_content` replaced", {"content", "replaced"}),
        # A digit after a plus sign starts no word, and the U before it is too short.
        ("passes U+2028 and U+0085", {"passes"}),
        # A non-ASCII letter ends a word and is never part of one.
        ("café renamed", {"caf", "renamed"}),
        # A letter whose case-folded form is ASCII reads as that letter: the long s folds to s, the Kelvin sign to k.
        ("\u017fTRING_AGG \u212aEY", {"string_agg", "key"}),
    ],
)
def test_words_are_ascii_runs_of_the_case_folded_text(text: str, words: set[str]) -> None:
    assert content_words(text) == words


@pytest.mark.parametrize(
    ("text", "digits", "flat"),
    [
        ("  Read_links: CA2000,\nre-tried 3 times! ", True, "read links ca2000 re tried 3 times"),
        ("  Read_links: CA2000,\nre-tried 3 times! ", False, "read links ca re tried times"),
        ("Число повторов: 3", True, "число повторов 3"),
        ("Число повторов: 3", False, "число повторов"),
        ("?! _", True, ""),
    ],
)
def test_flat_words_keeps_the_letters_of_any_script_and_the_digits_when_asked(
    text: str, digits: bool, flat: str
) -> None:
    assert flat_words(text, digits=digits) == flat
