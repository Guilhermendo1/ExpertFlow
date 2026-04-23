"""Extrator especializado para varas 4.0 (Núcleos Virtuais de Justiça TRT2).

Contexto: TRT2 criou "núcleos virtuais de justiça" que funcionam como
varas telepresenciais. Formato de documento diferente das varas tradicionais:

    Unidade Responsável: AJUDE 4.0 - Posto Avançado JUIZ X - Cidade Y
    Nova Data: 26 de março de 2026
    Horário: 14:40
    modalidade telepresencial

Varas 4.0 conhecidas (TRT2):
    - AJUDE 4.0 (74+ processos, Cajamar/Itapevi)
    - 1º Núcleo de Justiça 4.0 (60+ processos, Cajamar)

Este módulo é chamado APÓS a extração normal. Se detectar vara 4.0, extrai
metadados específicos (juiz, cidade, data/hora, telepresencial) e sobrescreve
campos onde a extração genérica falhou (retornou vazio).
"""
from __future__ import annotations

import re

from ._helpers import clean, parse_dmy


# ─── Detecção ────────────────────────────────────────────────────────────────

_RE_VARA_4_0 = re.compile(
    r'AJUDE\s+4\.0|N[úu]cleo\s+de\s+Justi[çc]a\s+4\.0',
    re.IGNORECASE,
)


def is_vara_4_0(text: str) -> bool:
    """Detecta se o processo é de uma vara 4.0 (núcleo virtual)."""
    return bool(_RE_VARA_4_0.search(text or ''))


# ─── Extração ────────────────────────────────────────────────────────────────

# Captura "AJUDE 4.0 - Posto Avançado NOME JUIZ - Cidade"
_RE_UNIDADE = re.compile(
    r'Unidade\s+Respons[aá]vel\s*:\s*'
    r'(AJUDE\s+4\.0|\d+[ºo]?\s*N[úu]cleo\s+de\s+Justi[çc]a\s+4\.0)'
    r'\s*[-–]\s*Posto\s+Avan[çc]ado\s+([A-ZÁÉÍÓÚÀÂÊÔÃÕÇ\s]+?)'
    r'\s*[-–]\s*([A-ZÁÉÍÓÚa-záéíóúÀÂÊÔÃÕÇç\s]+?)(?:\n|$)',
    re.IGNORECASE,
)

# "Nova Data: 26 de março de 2026"
_RE_NOVA_DATA = re.compile(
    r'Nova\s+Data\s*:\s*(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
    re.IGNORECASE,
)

# "Horário: 14:40"
_RE_HORARIO = re.compile(
    r'Hor[aá]rio\s*:\s*(\d{2}:\d{2})',
    re.IGNORECASE,
)

# Detecta perícia telepresencial
_RE_TELEPRESENCIAL = re.compile(
    r'modalidade\s+telepresenc|per[ií]cia\s+indireta'
    r'|meet\.google\.com|google\s+meet'
    r'|audi[êe]ncia\s+(?:\w+\s+){0,2}virtual'
    r'|videoconfer[êe]nc',
    re.IGNORECASE,
)

# Link de Google Meet
_RE_MEET_LINK = re.compile(
    r'https?://meet\.google\.com/[a-z\-]+'
    r'|https?://meet\.google/[a-z\-]+',
    re.IGNORECASE,
)


def extract_vara_4_0(text: str) -> dict:
    """Extrai metadados específicos de processos em varas 4.0.

    Returns:
        dict com chaves:
          - is_vara_4_0: bool
          - unidade: "AJUDE 4.0" ou "1º Núcleo de Justiça 4.0"
          - juiz: nome do juiz (posto avançado)
          - cidade: cidade do posto
          - data_audiencia: DD/MM/YYYY
          - hora_audiencia: HH:MM
          - telepresencial: bool
          - meet_link: str (se houver)
    """
    result = {
        'is_vara_4_0': False,
        'unidade': '',
        'juiz': '',
        'cidade': '',
        'data_audiencia': '',
        'hora_audiencia': '',
        'telepresencial': False,
        'meet_link': '',
    }

    if not text or not is_vara_4_0(text):
        return result

    result['is_vara_4_0'] = True
    result['telepresencial'] = bool(_RE_TELEPRESENCIAL.search(text))

    # Unidade + juiz + cidade (formato: "AJUDE 4.0 - Posto Avançado X - Cidade")
    m = _RE_UNIDADE.search(text)
    if m:
        result['unidade'] = clean(m.group(1))
        juiz_raw = clean(m.group(2))
        # Normalizar "JUIZ NOME" para "Juiz Nome" (title case)
        result['juiz'] = juiz_raw.title() if juiz_raw.isupper() else juiz_raw
        result['cidade'] = clean(m.group(3))

    # Data da audiência (telepresencial, reagendada)
    m = _RE_NOVA_DATA.search(text)
    if m:
        result['data_audiencia'] = parse_dmy(m.group(1), m.group(2), m.group(3))

    # Hora
    m = _RE_HORARIO.search(text)
    if m:
        result['hora_audiencia'] = m.group(1)

    # Link do Google Meet
    m = _RE_MEET_LINK.search(text)
    if m:
        result['meet_link'] = m.group(0)

    return result


def _extract_pedido_inline(text: str) -> tuple[str, set]:
    """Extrai pedido pericial e agentes da petição inicial.

    Usa 2 sinais complementares:
      1. Frases "conformidade com pedido de (insalubridade|periculosidade)"
      2. Headers de seção "DO ADICIONAL DE (INSALUBRIDADE|PERICULOSIDADE)"

    Returns:
        (pedido_str, agentes_set)
        pedido_str: "Insalubridade", "Periculosidade", "Insalubridade e Periculosidade"
        agentes_set: {'insalubridade'} | {'periculosidade'} | ambos
    """
    if not text:
        return ('', set())

    import re
    agentes = set()

    # Sinal 1: conformidade com pedido de X
    for m in re.finditer(
        r'conformidade\s+com\s+pedido\s+de\s+(insalubridade|periculosidade)',
        text, re.IGNORECASE,
    ):
        agentes.add(m.group(1).lower())

    # Sinal 2: headers de seção (mais confiável para petição bem estruturada)
    for m in re.finditer(
        r'DO\s+ADICIONAL\s+DE\s+(INSALUBRIDADE|PERICULOSIDADE)',
        text, re.IGNORECASE,
    ):
        agentes.add(m.group(1).lower())

    if agentes == {'insalubridade', 'periculosidade'}:
        return ('Insalubridade e Periculosidade', agentes)
    elif 'insalubridade' in agentes:
        return ('Insalubridade', agentes)
    elif 'periculosidade' in agentes:
        return ('Periculosidade', agentes)
    return ('', set())


def merge_vara_4_0_into_result(result: dict, text: str) -> dict:
    """Aplica correções de vara 4.0 ao result dict, preenchendo apenas campos vazios.

    Não sobrescreve dados já extraídos corretamente — só preenche gaps.

    Args:
        result: dict de resultado principal (com Reclamante, Vara, Juiz, etc.)
        text: texto completo do processo

    Returns:
        result modificado (in-place) + adicionado flag `vara_4_0_metadata`
    """
    meta = extract_vara_4_0(text)
    if not meta['is_vara_4_0']:
        return result

    # Preencher gaps: só se o campo estiver vazio na extração normal
    if not result.get('Juiz') and meta['juiz']:
        result['Juiz'] = meta['juiz']

    if not result.get('Cidade') and meta['cidade']:
        result['Cidade'] = meta['cidade']

    if not result.get('Data da Audiência de Instrução') and meta['data_audiencia']:
        result['Data da Audiência de Instrução'] = meta['data_audiencia']

    # Pedido: ata de varas 4.0 costuma não ter "Pedido:" explícito — buscar
    # na petição inicial (via "conformidade com pedido de X" + seções).
    # APLICA sempre que o pedido atual for parcial (ex: só "Periculosidade" mas
    # deveria ser "Insalubridade e Periculosidade").
    pedido_inline, agentes_inline = _extract_pedido_inline(text)
    pedido_atual = result.get('Pedido (Ata de Audiência)', '') or ''
    if pedido_inline and (
        not pedido_atual or
        # Se detectamos mais agentes do que o atual contém, upgrade
        len(agentes_inline) > sum(
            1 for a in ('insalubridade', 'periculosidade')
            if a in pedido_atual.lower()
        )
    ):
        result['Pedido (Ata de Audiência)'] = pedido_inline

    # Endereço: se telepresencial e endereço vazio ou "lixo", usar Meet link
    endereco_atual = result.get('Endereço para Perícia', '') or ''
    endereco_parece_lixo = (
        not endereco_atual
        or '@' in endereco_atual  # email em vez de endereço
        or len(endereco_atual) < 20
    )
    if meta['telepresencial'] and endereco_parece_lixo:
        if meta['meet_link']:
            result['Endereço para Perícia'] = f'Perícia telepresencial: {meta["meet_link"]}'
        else:
            result['Endereço para Perícia'] = 'Perícia telepresencial (Google Meet)'

    # Metadados extras
    result['vara_4_0_metadata'] = {
        'unidade': meta['unidade'],
        'telepresencial': meta['telepresencial'],
        'hora_audiencia': meta['hora_audiencia'],
        'meet_link': meta['meet_link'],
    }

    return result
