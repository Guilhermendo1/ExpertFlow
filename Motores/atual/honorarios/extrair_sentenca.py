#!/usr/bin/env python3
"""
Extrai dados da sentença judicial: valor de honorários, pagador e resultado.
Usa regex como primeira tentativa (Tier 1). LLM fallback futuro.
"""

import re
from datetime import datetime
from dateutil.relativedelta import relativedelta


def _extrair_valor(texto: str) -> float | None:
    """Extrai valor dos honorários periciais."""
    RS = re.escape('R$')  # matches literal 'R$' in regex
    patterns = [
        r'honor[aá]rios\s+periciais?\s+(?:em|no\s+valor\s+de|de)\s+' + RS + r'\s*([\d.]+,\d+)',
        r'arbitro\s+(?:os\s+)?honor[aá]rios\s+(?:periciais?\s+)?(?:em|no\s+valor\s+de)\s+' + RS + r'\s*([\d.]+,\d+)',
        RS + r'\s*([\d.]+,\d+)\s*(?:,\s*)?(?:a\s+t[ií]tulo\s+de\s+)?honor[aá]rios\s+pericia',
        r'honor[aá]rios\s+(?:do\s+)?perito\s+(?:em|no\s+valor\s+de)\s+' + RS + r'\s*([\d.]+,\d+)',
    ]
    for pat in patterns:
        m = re.search(pat, texto, re.IGNORECASE)
        if m:
            valor_str = m.group(1).replace('.', '').replace(',', '.')
            try:
                return float(valor_str)
            except ValueError:
                continue
    return None


def _extrair_pagador(texto: str) -> str | None:
    """Identifica quem paga os honorários."""
    texto_lower = texto.lower()
    if re.search(r'honor[aá]rios.*uni[aã]o|uni[aã]o.*honor[aá]rios|790-?b.*honor|honor.*790-?b', texto_lower):
        return "uniao"
    if re.search(r'reclamad[ao]\s*(?:ao\s+pagamento|arcar|suportar)|'
                 r'a\s+cargo\s+d[ao]\s+reclamad[ao]|'
                 r'condeno\s+a\s+reclamad[ao]|'
                 r'reclamad[ao]\s*,?\s*(?:por\s+ter\s+)?sucumbid[ao]',
                 texto_lower):
        return "reclamada"
    if re.search(r'reclamante\s*(?:ao\s+pagamento|arcar|suportar)|'
                 r'a\s+cargo\s+d[ao]\s+(?:reclamante|autor)|'
                 r'(?:reclamante|autor)\s*,?\s*(?:por\s+ter\s+)?sucumbid[ao]',
                 texto_lower):
        return "reclamante"
    return None


def _extrair_resultado(texto: str) -> str | None:
    """Identifica se insalubridade/periculosidade foi deferida."""
    texto_lower = texto.lower()
    parcial = re.search(r'parcialmente\s+procedente', texto_lower)
    procedente = re.search(r'\bprocedente\b', texto_lower)
    improcedente = re.search(r'\bimprocedente\b', texto_lower)
    defiro = re.search(r'\bdefiro\b.*(?:insalubridade|periculosidade)', texto_lower)
    indefiro = re.search(r'\bindefiro\b.*(?:insalubridade|periculosidade)', texto_lower)
    if parcial:
        return "parcial"
    if defiro and indefiro:
        return "parcial"
    if improcedente and not procedente:
        return "indeferido"
    if procedente:
        return "deferido"
    if defiro:
        return "deferido"
    if indefiro:
        return "indeferido"
    return None


def _calcular_previsao(pagador: str, data_sentenca: str = None) -> str | None:
    """Calcula data prevista de pagamento."""
    if not pagador or not data_sentenca:
        return None
    if pagador == "uniao":
        try:
            dt = datetime.strptime(data_sentenca, "%d/%m/%Y")
            return (dt + relativedelta(months=6)).strftime("%d/%m/%Y")
        except ValueError:
            return None
    return None


def extrair_dados_sentenca(texto: str, data_sentenca: str = None) -> dict:
    """
    Extrai dados completos da sentença.
    Returns dict with valor_arbitrado, pagador, resultado_pericia, data_previsao_pagamento
    """
    valor = _extrair_valor(texto)
    pagador = _extrair_pagador(texto)
    resultado = _extrair_resultado(texto)
    previsao = _calcular_previsao(pagador, data_sentenca)
    return {
        "valor_arbitrado": valor,
        "pagador": pagador,
        "resultado_pericia": resultado,
        "data_sentenca": data_sentenca,
        "data_previsao_pagamento": previsao,
    }
