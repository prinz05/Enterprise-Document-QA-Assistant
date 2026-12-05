"""Small text utilities shared by keyword search, offline mode and the lexical reranker."""

import hashlib
import re

_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
STOPWORDS = frozenset(
    "a an and are as at be by can do does for from get got has have how i if in is it its "
    "me my of on or our should so that the their this to was we what when where which who "
    "why will with you your am".split()
)


def tokens(text: str) -> list[str]:
    """Lower-cased words without stopwords, with a light plural strip ("days" -> "day").

    Hyphenated identifiers such as policy numbers ("POL-SEC-014") are kept whole, which is
    what makes keyword search useful for exact references.
    """
    words = []
    for w in _WORD.findall(text.lower()):
        if w in STOPWORDS:
            continue
        if len(w) > 3 and w.endswith("s") and "-" not in w:
            w = w[:-1]
        words.append(w)
    return words


def stable_hash(token: str, buckets: int) -> int:
    """A hash that is the same across processes (unlike Python's built-in hash())."""
    return int(hashlib.md5(token.encode()).hexdigest(), 16) % buckets


def overlap(query: str, text: str) -> float:
    """Share of the query's words that appear in the text."""
    q = set(tokens(query))
    return len(q & set(tokens(text))) / len(q) if q else 0.0
