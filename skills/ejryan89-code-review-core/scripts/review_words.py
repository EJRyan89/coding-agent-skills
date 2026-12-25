"""The words a comparison of review text reads, and the function words it leaves out."""

from __future__ import annotations

from review_shared_paths import WORD

STOPWORDS = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "been", "by", "each", "for", "from", "has", "have", "if", "in"),
        *("into", "is", "it", "its", "of", "on", "or", "so", "than", "that", "the", "their", "them", "then", "there"),
        *("these", "this", "those", "to", "was", "were", "when", "where", "which", "while", "who", "will", "with"),
    }
)
MIN_CONTENT_LETTERS = 3


def content_words(text: str) -> set[str]:
    """The words of `text` that say what it is about, case-folded: each a `WORD` of at least `MIN_CONTENT_LETTERS`
    characters that is not one of `STOPWORDS`."""
    words = (match.group(0).lstrip("_") for match in WORD.finditer(text.casefold()))
    return {word for word in words if len(word) >= MIN_CONTENT_LETTERS and word not in STOPWORDS}
