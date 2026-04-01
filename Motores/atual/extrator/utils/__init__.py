"""Utility package for extract_final — pure helper functions and constants."""

from .text import clean, fmt, normalize_date, normalize_name
from .cnpj import _validate_cnpj, _cnpj_find_all
from .dates import MONTHS_PT, parse_dmy, minus5
from .regex_patterns import (
    _MAX_PPP_CHARS,
    _RE_PPP_PERIGOS, _RE_PPP_GRUPO,
    _RE_PPP_ENUM_F, _RE_PPP_ENUM_Q, _RE_PPP_ENUM_B,
    _RE_PPP_RISCO, _RE_PPP_ABSENT, _RE_PPP_FATOR,
    _RE_PPP_RU, _RE_PPP_CALOR, _RE_PPP_FRIO,
    _RE_PPP_UMIDADE, _RE_PPP_VIBRA,
    _RE_PPP_IONIZ, _RE_PPP_NAO_IONIZ,
    _RE_PPP_NOCIVA_RU, _RE_PPP_NOCIVA_CA, _RE_PPP_NOCIVA_QU,
)

__all__ = [
    # text
    'clean', 'fmt', 'normalize_date', 'normalize_name',
    # cnpj
    '_validate_cnpj', '_cnpj_find_all',
    # dates
    'MONTHS_PT', 'parse_dmy', 'minus5',
    # regex_patterns
    '_MAX_PPP_CHARS',
    '_RE_PPP_PERIGOS', '_RE_PPP_GRUPO',
    '_RE_PPP_ENUM_F', '_RE_PPP_ENUM_Q', '_RE_PPP_ENUM_B',
    '_RE_PPP_RISCO', '_RE_PPP_ABSENT', '_RE_PPP_FATOR',
    '_RE_PPP_RU', '_RE_PPP_CALOR', '_RE_PPP_FRIO',
    '_RE_PPP_UMIDADE', '_RE_PPP_VIBRA',
    '_RE_PPP_IONIZ', '_RE_PPP_NAO_IONIZ',
    '_RE_PPP_NOCIVA_RU', '_RE_PPP_NOCIVA_CA', '_RE_PPP_NOCIVA_QU',
]
