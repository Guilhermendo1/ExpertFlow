from __future__ import annotations

import logging
import re

from extrator.extractors._helpers import clean, minus5

try:
    from config import get_logger
    log = get_logger("extractor")
except ImportError:
    log = logging.getLogger("smartflow.extractor")


def extract_cover(text, trt_profile=None):
    r = {'numero_processo': '', 'reclamante': '', 'reclamada': '',
         'demais_reclamadas': '', 'data_autuacao': '', 'data_autuacao_menos5': '',
         'regiao_trt': '', 'valor_causa': ''}
    m = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', text)
    if m: r['numero_processo'] = m.group(1)

    # ── Reclamante: usar patterns do TRT profile se disponível ──
    _profile_fields = {}
    if trt_profile and isinstance(trt_profile, dict):
        _profile_fields = trt_profile.get('field_patterns', {})
        # Também checar em 'patterns' (formato antigo do profiler)
        if not _profile_fields:
            for analysis in trt_profile.get('analyses', []):
                if isinstance(analysis, dict) and analysis.get('fields'):
                    _profile_fields = analysis['fields']
                    break

    # Prioridade 1: pattern do TRT profile
    if _profile_fields.get('reclamante', {}).get('pattern'):
        pat = _profile_fields['reclamante']['pattern']
        try:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                r['reclamante'] = clean(m.group(1)) if m.lastindex else clean(m.group(0))
                log.debug('Reclamante via TRT profile: %s', r['reclamante'][:30])
        except re.error:
            pass

    # Prioridade 2: pattern padrão (TRT2)
    if not r['reclamante']:
        m = re.search(r'RECLAMANTE[:\s]+([^\n]+)', text)
        if m: r['reclamante'] = clean(m.group(1))

    # Prioridade 3: fallback AUTOR/REQUERENTE
    if not r['reclamante']:
        for pat in [r'AUTOR[:\s]+([^\n]+)', r'REQUERENTE[:\s]+([^\n]+)']:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                r['reclamante'] = clean(m.group(1))
                break
    # ── Reclamada: usar profile pattern se disponível ──
    if _profile_fields.get('reclamada', {}).get('pattern') and not r.get('_reclamada_from_profile'):
        pat = _profile_fields['reclamada']['pattern']
        try:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                val = clean(m.group(1)) if m.lastindex else clean(m.group(0))
                if val and len(val) >= 3:
                    r['reclamada'] = val
                    r['_reclamada_from_profile'] = True
                    log.debug('Reclamada via TRT profile: %s', val[:30])
        except re.error:
            pass

    # Extrair TODAS as reclamadas (padrão TRT2)
    all_reclam = re.findall(
        r'RECLAMAD[OA]S?[:\s]+(.+?)(?=\n\s*ADVOGAD|\n\s*PROCURAD|\n\s*PERITO|\n\s*RECLAMAD|\n\s*Data\s+da\s+Autu|\Z)',
        text, re.IGNORECASE | re.DOTALL)
    # Filtrar nomes válidos de empresas (não frases/textos corridos)
    _LIXO_RECLAMADA = re.compile(
        r'(para exercer|percebendo|função de|em \d{2}/\d{2}/\d{4}|'
        r'salário|contrato|admitid[oa]|registro|carteira|'
        r'vínculo|empregatício|prazo|indeterminado)', re.IGNORECASE)

    def _nome_empresa_valido(nome):
        nome = clean(nome)
        if not nome or len(nome) < 3:
            return False
        if len(nome) > 150:
            return False  # Nomes de empresa não passam de 150 chars
        if _LIXO_RECLAMADA.search(nome):
            return False  # Contém texto de petição, não nome
        if nome.count(' ') > 15:
            return False  # Muitas palavras = provavelmente frase
        return True

    reclamadas = [clean(n) for n in all_reclam if _nome_empresa_valido(n)]
    if reclamadas:
        r['reclamada'] = reclamadas[0]
        if len(reclamadas) > 1:
            r['demais_reclamadas'] = ' | '.join(reclamadas[1:])
    # Fallback: TRT15 / Ação Civil Pública usa RÉU em vez de RECLAMADA
    if not r['reclamada']:
        all_reu = re.findall(
            r'R[ÉE]U[:\s]+(.+?)(?=\n\s*ADVOGAD|\n\s*PROCURAD|\n\s*PERITO|\n\s*R[ÉE]U|\n\s*CUSTOS|\n\s*Data\s+da\s+Autu|\Z)',
            text, re.IGNORECASE | re.DOTALL)
        reus = [clean(n) for n in all_reu if _nome_empresa_valido(n)]
        if reus:
            r['reclamada'] = reus[0]
            if len(reus) > 1:
                r['demais_reclamadas'] = ' | '.join(reus[1:])
    m = re.search(r'Data da Autu[aação]+:\s*(\d{2}/\d{2}/\d{4})', text, re.IGNORECASE)
    if m:
        r['data_autuacao'] = m.group(1)
        r['data_autuacao_menos5'] = minus5(m.group(1))

    # Gap 2: Região do TRT — extrair do número do processo ou texto da capa
    # Formato do número: NNNNNNN-NN.AAAA.J.RR.OOOO (RR = região do TRT)
    if r['numero_processo']:
        m_trt = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}', r['numero_processo'])
        if m_trt:
            r['regiao_trt'] = f"TRT{int(m_trt.group(1))}"
    # Fallback: buscar "TRT da N.ª Região" ou "Tribunal Regional do Trabalho da Nª Região"
    if not r['regiao_trt']:
        m_trt = re.search(r'TRT\s*(?:da\s+)?(\d{1,2})[ªaº]?\s*Regi[ãa]o', text, re.IGNORECASE)
        if m_trt:
            r['regiao_trt'] = f"TRT{int(m_trt.group(1))}"
        else:
            m_trt = re.search(r'Tribunal\s+Regional\s+do\s+Trabalho\s+da\s+(\d{1,2})', text, re.IGNORECASE)
            if m_trt:
                r['regiao_trt'] = f"TRT{int(m_trt.group(1))}"

    # Gap 3: Valor da Causa — extrair da capa
    m_val = re.search(
        r'Valor\s+da\s+[Cc]ausa\s*:?\s*R?\$?\s*([\d.,]+(?:\.\d{2})?)',
        text, re.IGNORECASE)
    if m_val:
        r['valor_causa'] = f"R$ {m_val.group(1)}"

    r.pop('_reclamada_from_profile', None)  # limpar campo temporário
    return r


def extract_impugnacao(text):
    """Extrai a data limite para entrega da impugnação ao laudo pericial.
    Encontrada tipicamente na intimação após apresentação do laudo.
    Ex.: "prazo de 10 dias para impugnação ao laudo"
         "para impugnar o laudo até o dia DD/MM/AAAA"
         "impugnação ao laudo... até DD/MM/AAAA"
    """
    patterns = [
        r'impugna[^\n]{0,80}laudo[^\n]{0,150}?(\d{2}/\d{2}/\d{4})',
        r'laudo[^\n]{0,80}impugna[^\n]{0,150}?(\d{2}/\d{2}/\d{4})',
        r'prazo[^\n]{0,50}impugna[^\n]{0,150}?(\d{2}/\d{2}/\d{4})',
        r'impugna[^\n]{0,150}?até\s+(?:o\s+dia\s+)?(\d{2}/\d{2}/\d{4})',
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1)
    return ''
