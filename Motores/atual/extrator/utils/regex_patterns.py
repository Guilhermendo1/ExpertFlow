"""Pre-compiled regex patterns for PPP/LTCAT/GHE agent extraction.

These patterns are compiled once at import time to avoid recompilation
inside loops in _ppp_agents() and related functions.
"""
import re

# Cap máximo de texto PPP analisado por _ppp_agents().
# Nos 11 processos reais, o último match útil aparece em até ~1.14 MB (1001424).
# O maior PPP sem nenhum match (1000239) tem 5.7 MB — 100% de scan desnecessário.
# 1.2 MB cobre todos os casos com match real e elimina o desperdício.
_MAX_PPP_CHARS = 1_200_000

# ─── Patterns pré-compilados para _ppp_agents() ───────────────────────────────
# Compilados uma vez no import; evita recompilação dentro de loops finditer.
_RE_PPP_PERIGOS    = re.compile(r'perigos?/fatores?\s+de\s+risco', re.IGNORECASE)
_RE_PPP_GRUPO      = re.compile(r'\b(Qu[ií]mico|F[ií]sico|Biol[oó]gico)\b', re.IGNORECASE)
_RE_PPP_ENUM_F     = re.compile(r'F[ií]sico', re.IGNORECASE)
_RE_PPP_ENUM_Q     = re.compile(r'Qu[ií]mico', re.IGNORECASE)
_RE_PPP_ENUM_B     = re.compile(r'Biol[oó]gico', re.IGNORECASE)
_RE_PPP_RISCO      = re.compile(
    r'RISCO\s+(F[ÍI]SICO|QU[ÍI]MICO|BIOL[OÓ]GICO)\s*[-–\s]+([^\n]{1,80})',
    re.IGNORECASE)
_RE_PPP_ABSENT     = re.compile(
    r'não\s+(?:há|foram?\s+encontr|encontr|se\s+aplica)|ausente|sem\s+(?:exposição|fonte|incidência)',
    re.IGNORECASE)
_RE_PPP_FATOR      = re.compile(r'Fator\s+de\s+Risco:\s*([^\n]{1,60})', re.IGNORECASE)
_RE_PPP_RU         = re.compile(r'ru[ií]do', re.IGNORECASE)
_RE_PPP_CALOR      = re.compile(r'\bcalor\b', re.IGNORECASE)
_RE_PPP_FRIO       = re.compile(r'\bfrio\b|câmara\s+fri', re.IGNORECASE)
_RE_PPP_UMIDADE    = re.compile(r'umidade', re.IGNORECASE)
_RE_PPP_VIBRA      = re.compile(r'vibra', re.IGNORECASE)
_RE_PPP_IONIZ      = re.compile(r'radia[çc].*ionizante', re.IGNORECASE)
_RE_PPP_NAO_IONIZ  = re.compile(r'radia[çc].*n[ãa]o.*ionizante', re.IGNORECASE)
_RE_PPP_NOCIVA_RU  = re.compile(r'ru[ií]do\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)
_RE_PPP_NOCIVA_CA  = re.compile(r'calor\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)
_RE_PPP_NOCIVA_QU  = re.compile(
    r'agentes?\s+qu[ií]micos?\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)
