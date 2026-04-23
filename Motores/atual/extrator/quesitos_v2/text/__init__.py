"""Utilitários de texto OCR-safe."""
from .normalizer import normalize_text, collapse_whitespace
from .matching import normalize_for_match, normalize_name, tokens_match

__all__ = [
    'normalize_text', 'collapse_whitespace',
    'normalize_for_match', 'normalize_name', 'tokens_match',
]
