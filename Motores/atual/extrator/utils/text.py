"""Utility functions for text cleaning and normalization."""
import re


def clean(s):
    """Remove excessive whitespace and strip."""
    return re.sub(r'\s+', ' ', s or '').strip()


def fmt(dt):
    """Format a datetime object as DD/MM/YYYY, or '' if falsy."""
    return dt.strftime('%d/%m/%Y') if dt else ''


def normalize_date(s):
    """Strip whitespace and replace dots with slashes in date strings."""
    return s.strip().replace('.', '/')


# ── Conjuntos para normalize_name ──
_PREPOSICOES = {
    'de', 'do', 'da', 'dos', 'das', 'e', 'em', 'no', 'na',
    'com', 'por', 'para', 'ao', 'aos', 'à', 'às',
}
_SIGLAS = {
    'LTDA', 'S/A', 'S.A.', 'SA', 'ME', 'EPP', 'EIRELI', 'SS', 'CIA', 'TRT',
}
_SIGLAS_UPPER = {s.upper() for s in _SIGLAS}   # para lookup case-insensitive
_SIGLA_MAP = {s.upper(): s for s in _SIGLAS}   # preservar forma canônica


def normalize_name(text):
    """Normaliza nomes para Title Case ABNT.

    Rules:
    - Title Case: primeira letra maiúscula de cada palavra
    - Preposições/artigos em minúscula: de, do, da, dos, das, e, em, no, na, com, por, para
    - Siglas mantém maiúscula: LTDA, S/A, S.A., ME, EPP, EIRELI, SS, CIA, TRT
    - Primeira palavra sempre maiúscula

    Examples:
    - "SINDICATO DOS ENFERMEIROS DO ESTADO DE SAO PAULO"
      → "Sindicato dos Enfermeiros do Estado de Sao Paulo"
    - "VENDEMMIA COMERCIO INTERNACIONAL LTDA"
      → "Vendemmia Comercio Internacional Ltda"
    """
    if not text or not isinstance(text, str):
        return text  # None / "" passam direto

    text = clean(text)  # remove whitespace excessivo
    if not text:
        return text

    words = text.split()
    result = []
    for i, word in enumerate(words):
        upper = word.upper()
        # Sigla conhecida → forma canônica
        if upper in _SIGLAS_UPPER:
            result.append(_SIGLA_MAP[upper])
        # Preposição/artigo → minúscula (exceto primeira palavra)
        elif word.lower() in _PREPOSICOES and i > 0:
            result.append(word.lower())
        else:
            # Title case: primeira letra maiúscula, resto minúscula
            result.append(word.capitalize())

    return ' '.join(result)
