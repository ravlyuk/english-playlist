import re
from functools import lru_cache

_BOILERPLATE_PATTERNS = (
    r"АНГЛИЙСКИЙ\s+ЯЗЫК\s+(С\s+НУЛЯ\s+)?ДО\s+АВТОМАТИЗМА",
    r"УРОКИ\s+АНГЛИЙСКОГО\s+ЯЗЫКА",
    r"АНГЛИЙСКИЙ\s+ДЛЯ\s+НАЧИНАЮЩИХ",
    r"АНГЛИЙСКИЙ\s+С\s+НУЛЯ",
)
_BOILERPLATE_RE = re.compile("|".join(_BOILERPLATE_PATTERNS), re.IGNORECASE)
_SUBLESSON_RE = re.compile(r"\b(УРОК)\s+(\d+)\s+(\d+)\b", re.IGNORECASE)
_SEPARATOR_RE = re.compile(r"(\s*[-.·]\s*){2,}|\s{2,}")
_EDGE_PUNCTUATION = " -.·,"


_SENTENCE_START = re.compile(r"(^|[.!?]\s+)(\w)")


def readable_title(title: str) -> str:
    """Turn an all-caps YouTube title into a readable one without dropping words."""
    softened = _soften_caps(title.strip())
    return _SENTENCE_START.sub(lambda match: match.group(1) + match.group(2).upper(), softened)


def _soften_caps(text: str) -> str:
    words = [word.lower() if word.isupper() and word != "I" else word for word in text.split(" ")]
    softened = " ".join(words)
    return softened[:1].upper() + softened[1:]


@lru_cache(maxsize=4096)
def make_short_title(title: str) -> str:
    """Strip repetitive channel boilerplate.

    'КОНТРОЛЬНАЯ 131 АНГЛИЙСКИЙ ЯЗЫК ДО АВТОМАТИЗМА УРОК 124 3' -> 'Контрольная 131 · урок 124.3'
    """
    short = _SUBLESSON_RE.sub(r"\1 \2.\3", title)
    short = _BOILERPLATE_RE.sub(" · ", short)
    short = _SEPARATOR_RE.sub(lambda match: " · " if "·" in match.group(0) else " ", short)
    short = re.sub(r"\s*·\s*(·\s*)+", " · ", short).strip(_EDGE_PUNCTUATION)
    return _soften_caps(short) if short else title
