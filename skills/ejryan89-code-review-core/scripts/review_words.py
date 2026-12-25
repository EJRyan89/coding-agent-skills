"""The words a comparison of review text reads.

`STOPWORDS` are the function words a comparison leaves out, since two texts share them whatever each says. Both
review_specialists' test of whether two reviewers' findings describe one issue and review-insights' comparison of
guidance rules read them from here.
"""

from __future__ import annotations

from review_shared_paths import WORD

STOPWORDS = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "been", "by", "each", "for", "from", "has", "have", "if", "in"),
        *("into", "is", "it", "its", "of", "on", "or", "so", "than", "that", "the", "their", "them", "then", "there"),
        *("these", "this", "those", "to", "was", "were", "when", "where", "which", "while", "who", "will", "with"),
    }
)
# The fewest letters a content word holds: a shorter word, such as "no", "a test", or the U of U+2028, says little of
# what a finding is about.
MIN_CONTENT_LETTERS = 3


def content_words(text: str) -> set[str]:
    """The words of `text` that say what it is about: each run `WORD` reads in its case-folded form, without its
    leading underscores, at least `MIN_CONTENT_LETTERS` long and not one of `STOPWORDS`.

    `WORD` reads ASCII letters, digits, and underscores, starting at a letter or an underscore, so any other character
    ends a word: a non-ASCII letter is never part of one, and a digit after `+`, as in U+2028, starts none. The text is
    case-folded first, so a letter whose folded form is ASCII, such as the long s or the Kelvin sign, reads as that
    ASCII letter."""
    words = (match.group(0).lstrip("_") for match in WORD.finditer(text.casefold()))
    return {word for word in words if len(word) >= MIN_CONTENT_LETTERS and word not in STOPWORDS}
