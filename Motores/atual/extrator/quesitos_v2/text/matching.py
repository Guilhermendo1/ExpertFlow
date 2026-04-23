"""Normalização para comparação/dedup/name-matching."""
import re
import unicodedata


_PUNCT = re.compile(r'[^\w\s]')
_MULTI_WS = re.compile(r'\s+')
_NON_LETTER = re.compile(r'[^A-Za-z\s]')


def _strip_accents(text: str) -> str:
    nfd = unicodedata.normalize('NFD', text)
    return ''.join(c for c in nfd if unicodedata.category(c) != 'Mn')


def normalize_for_match(text: str) -> str:
    """Normalização agressiva para comparação de textos (dedup, equality).

    Remove acentos, pontuação e case. Preserva espaços (útil para detectar
    palavras concatenadas por bug de OCR).
    """
    if not text:
        return ''
    text = _strip_accents(text)
    text = _PUNCT.sub('', text)
    text = _MULTI_WS.sub(' ', text).strip().lower()
    return text


def normalize_name(name: str) -> str:
    """Normaliza nome de pessoa para match (uppercase, sem acentos, só letras)."""
    if not name:
        return ''
    name = _strip_accents(name)
    name = _NON_LETTER.sub(' ', name)
    name = _MULTI_WS.sub(' ', name).strip().upper()
    return name


def tokens_match(name_a: str, name_b: str, min_common: int = 2) -> bool:
    """Compara dois nomes por intersecção de tokens.

    Útil para matching de advogados quando o nome no sumário PJe difere
    levemente do nome na capa (ex: "ALINE SIMOES DE MACEDO MACEDO" vs
    "ALINE SIMOES MACEDO DE MACEDO").
    """
    a = normalize_name(name_a)
    b = normalize_name(name_b)
    if not a or not b:
        return False
    if a == b:
        return True
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    return len(tokens_a & tokens_b) >= min_common
