"""Turkish-aware case folding."""


def fold(value: str) -> str:
    """Case-fold for matching.

    ``"İ".casefold()`` yields "i" plus a combining dot, so "İstanbul" would
    never match "istanbul". Mapping it first keeps both spellings equal.
    """
    return value.replace("İ", "i").casefold()
