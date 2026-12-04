"""Spotting topics and titles that repeat one another."""
import re

_FILLER = {'a', 'an', 'and', 'are', 'for', 'in', 'is', 'of', 'on', 'or', 'the', 'to', 'with', 'your', 'uae', 'dubai'}
SIMILARITY = 0.8  # share of meaningful words two titles must have in common


def key_words(text):
    words = re.findall(r'[a-z0-9]+', (text or '').lower())
    # Treat simple plurals as the same word ("reports" and "report").
    words = [w[:-1] if len(w) > 3 and w.endswith('s') and not w.endswith('ss') else w for w in words]
    return frozenset(w for w in words if w not in _FILLER) or frozenset(words)


def find_similar(text, others):
    """The first of `others` that says essentially the same thing as `text`, or None."""
    words = key_words(text)
    if not words:
        return None
    for other in others:
        found = key_words(other)
        if found and len(words & found) / len(words | found) >= SIMILARITY:
            return other
    return None
