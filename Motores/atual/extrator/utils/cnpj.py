"""CNPJ validation and extraction utilities."""
import re


def _validate_cnpj(cnpj_raw):
    """Valida formato de CNPJ (XX.XXX.XXX/XXXX-XX) e retorna formatado, ou '' se inválido.
    Aceita 13 dígitos (filial com 3 dígitos — erro de digitação comum) e normaliza para 14.
    """
    digits = re.sub(r'\D', '', cnpj_raw)
    if len(digits) == 13:
        # Filial com 3 dígitos → adicionar 0 à esquerda para normalizar
        digits = digits[:8] + '0' + digits[8:]
    if len(digits) != 14:
        return ''
    return f'{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:14]}'


def _cnpj_find_all(text):
    """Encontra todos os CNPJs num texto com contexto (300 chars antes).
    Retorna lista de {'cnpj': str, 'context': str, 'pos': int}.
    """
    cnpj_pattern = re.compile(
        r'CNPJ(?:/MF)?\s*(?:(?:sob|de)\s+(?:o\s+)?)?(?:n[ºo°]?\s*\.?\s*)?[:\s]*'
        r'(\d{2}[.\s]?\d{3}[.\s]?\d{3}[/\\]\d{3,4}[-]?\d{2})',
        re.IGNORECASE
    )
    matches = []
    for m in cnpj_pattern.finditer(text):
        cnpj_fmt = _validate_cnpj(m.group(1))
        if not cnpj_fmt:
            continue
        start = max(0, m.start() - 300)
        context = text[start:m.start()]
        matches.append({'cnpj': cnpj_fmt, 'context': context, 'pos': m.start()})
    return matches
