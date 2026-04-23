"""Helpers compartilhados entre todos os extractors.

Centraliza utilitários de texto, data e CNPJ que são usados por múltiplos
módulos de extração. Importado por cada extractor individual.

Nota: estas funções TAMBÉM existem em extract_final.py (por compat).
Quando a migração estiver completa, extract_final.py importará daqui.
"""
from __future__ import annotations

import re
from datetime import datetime

from dateutil.relativedelta import relativedelta


# ============================================================
# CONSTANTES
# ============================================================

MONTHS_PT = {
    'janeiro': 1, 'fevereiro': 2, 'março': 3, 'marco': 3,
    'abril': 4, 'maio': 5, 'junho': 6, 'julho': 7,
    'agosto': 8, 'setembro': 9, 'outubro': 10,
    'novembro': 11, 'dezembro': 12,
}

# Categorias internas de documentos
TIPO_CAPA = 'capa'
TIPO_PETICAO = 'peticao'
TIPO_ATA = 'ata'
TIPO_INTIMACAO = 'intimacao'
TIPO_PPP = 'ppp'
TIPO_CONTESTACAO = 'contestacao'
TIPO_DESPACHO = 'despacho'
TIPO_IGNORAR = 'ignorar'


# ============================================================
# UTILITÁRIOS DE TEXTO
# ============================================================

def clean(s: str) -> str:
    """Colapsa whitespace e strip."""
    return re.sub(r'\s+', ' ', s or '').strip()


def fmt(dt) -> str:
    """Formata datetime como DD/MM/YYYY."""
    return dt.strftime('%d/%m/%Y') if dt else ''


def normalize_date(s: str) -> str:
    """Normaliza separadores de data (. → /)."""
    return s.strip().replace('.', '/')


def parse_dmy(day, month_str: str, year) -> str:
    """Parseia dia/mês-texto/ano para DD/MM/YYYY."""
    mon = MONTHS_PT.get(month_str.lower().rstrip('ç').rstrip('c'))
    if not mon:
        mon = MONTHS_PT.get(month_str.lower())
    if mon:
        try:
            return fmt(datetime(int(year), mon, int(day)))
        except Exception:
            pass
    return ''


def minus5(date_str: str) -> str:
    """Subtrai 5 anos de uma data DD/MM/YYYY (prescrição)."""
    try:
        dt = datetime.strptime(date_str, '%d/%m/%Y')
        return fmt(dt - relativedelta(years=5))
    except Exception:
        return ''


# ============================================================
# CNPJ
# ============================================================

def validate_cnpj(cnpj_raw: str) -> str:
    """Valida formato de CNPJ (XX.XXX.XXX/XXXX-XX) e retorna formatado.

    Rejeita 13 dígitos (provável erro de OCR).
    """
    digits = re.sub(r'\D', '', cnpj_raw)
    if len(digits) == 13:
        return ''
    if len(digits) != 14:
        return ''
    return f'{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:14]}'


_CNPJ_PATTERN = re.compile(
    r'CNPJ(?:/MF)?\s*(?:(?:sob|de)\s+(?:o\s+)?)?(?:n[ºo°]?\s*\.?\s*)?[:\s]*'
    r'(\d{2}[.\s]?\d{3}[.\s]?\d{3}[/\\]\d{3,4}[-]?\d{2})',
    re.IGNORECASE,
)


def cnpj_find_all(text: str) -> list[dict]:
    """Encontra todos os CNPJs num texto com contexto (300 chars antes).

    Returns:
        Lista de {'cnpj': str, 'context': str, 'pos': int}
    """
    results = []
    for m in _CNPJ_PATTERN.finditer(text):
        raw = m.group(1)
        formatted = validate_cnpj(raw)
        if formatted:
            start = max(0, m.start() - 300)
            results.append({
                'cnpj': formatted,
                'context': text[start:m.end()],
                'pos': m.start(),
            })
    return results


# ============================================================
# I/O
# ============================================================

def read_txt(path: str) -> str:
    """Lê arquivo de texto com fallback para string vazia."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return ''
