"""Marcadores de FIM de petição: após esses padrões, não há mais quesitos."""
import re


_PATTERNS = [
    r'pede\s+(?:e\s+espera\s+)?(?:o\s+)?deferimento',
    r'termos\s+em\s+que',
    r'nestes\s+termos',
    r'pede\s+deferimento',
    r'protesta(?:\s+por)?(?:\s+fim)?[\s,]+pela\s+apresenta[çc][ãa]o',
    r'São\s+Paulo,?\s+\d',  # "São Paulo, 19 de abril..."
]

END_MARKER_RULES = re.compile('|'.join(_PATTERNS), re.IGNORECASE)


def is_end_marker(line: str) -> bool:
    return bool(END_MARKER_RULES.search(line))
