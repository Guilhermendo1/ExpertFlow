#!/usr/bin/env python3
"""
template_builder.py — Gerador de Templates de Laudo Pericial (v1.1)

Recebe um laudo pronto (.docx/.docm) + dados do processo e gera:
  1. Template com marcadores universais (INS, PER, ou INS+PER)
  2. Mapa de marcadores (.md) documentando cada marcador e sua posição
  3. Mapa de seções detectadas (Capa, Honorários, Análise, Quesitos, etc.)

Uso:
  python3 template_builder.py "laudo_pronto.docx" --processo "0011677-43.2023.5.15.0013"
  python3 template_builder.py "laudo_pronto.docx" --dados dados_processo.json
  python3 template_builder.py "laudo_pronto.docx" --perito "Gilmara Fais" --output Templates/

v1.1: Cross-run replacement, detecção de seções-padrão, work dir em /tmp.
"""

import os, sys, re, json, copy, shutil, zipfile, tempfile
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime

# ─── Namespaces XML do .docx ─────────────────────────────────────────────────
NS = {
    'w':  'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r':  'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'a':  'http://schemas.openxmlformats.org/drawingml/2006/main',
    'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006',
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

W = NS['w']

# ─── Seções-padrão de Laudos ─────────────────────────────────────────────────
# Cada perito organiza diferente, mas estas seções são comuns.
# Tuplas: (nome_seção, [padrões regex de título], obrigatória?)
SECOES_PADRAO = [
    ('CAPA',         [r'^laudo\s+t[eé]cnico\s+pericial',
                      r'^laudo\s+pericial',
                      r'^processo\s*(?:n[ºo°]?)?\s*:?\s*\d{7}'],              True),
    ('HONORARIOS',   [r'honor[aá]rios?\s+(?:perici|propost|profission)',
                      r'custo\s+(?:do\s+)?laudo',
                      r'proposta\s+de\s+honor[aá]rios',
                      r'tabela\s+de\s+(?:custo|honor)'],                      False),
    ('INFO_PERICIA', [r'informa[çc][oõ]es\s+(?:da\s+)?per[ií]cia',
                      r'(?:dados|informa[çc][oõ]es)\s+(?:do|da)\s+(?:processo|per[ií]cia)',
                      r'acompanhantes?\s+(?:da|na)\s+per[ií]cia',
                      r'(?:metodologia|m[ée]todo)\s+(?:de\s+)?(?:trabalho|avalia[çc][aã]o)',
                      r'instrumenta[çc][aã]o\s+utilizada',
                      r'equipamentos?\s+(?:de\s+)?medi[çc][aã]o',
                      r'escopo\s+(?:do|da)\s+(?:laudo|per[ií]cia)'],          True),
    ('ANALISE',      [r'an[aá]lise\s+t[eé]cnica',
                      r'an[aá]lise\s+(?:de\s+)?insalubridade',
                      r'an[aá]lise\s+(?:de\s+)?periculosidade',
                      r'an[aá]lise\s+(?:do\s+)?ambiente',
                      r'avalia[çc][aã]o\s+(?:das?\s+)?(?:condi[çc][oõ]es|exposi[çc][aã]o)',
                      r'(?:quanto\s+a[oa]?\s+)?(?:ru[ií]do|calor|frio|agentes?\s+)',
                      r'(?:descri[çc][aã]o\s+(?:das?\s+)?atividades)',
                      r'(?:condi[çc][oõ]es\s+(?:de\s+)?trabalho)'],           True),
    ('QUESITOS',     [r'quesitos?\s+(?:do\s+reclamante|da?\s+reclamad[ao])',
                      r'respostas?\s+(?:aos?\s+)?quesitos',
                      r'quesitos?\s+(?:complement|perici)'],                  False),
    ('FOTOS',        [r'(?:registro\s+)?fotogr[aá]fico',
                      r'fotos?\s+(?:da\s+)?(?:vistoria|per[ií]cia|local)',
                      r'(?:imagens?|fotos?)\s+(?:do\s+)?(?:local|ambiente)',
                      r'levantamento\s+fotogr[aá]fico',
                      r'(?:anexo\s+)?fotogr[aá]fico'],                        False),
    ('CONCLUSAO',    [r'conclus[aã]o',
                      r'(?:parecer|laudo)\s+(?:t[eé]cnico\s+)?(?:conclus|final)',
                      r'termos?\s+em\s+que'],                                 True),
]


# ─── Marcadores Universais ────────────────────────────────────────────────────
MARKERS = OrderedDict([
    # Identificação
    ('NUMERO_PROCESSO',   {'rotulos': [r'processo\s*n[ºo°]?\s*:?', r'autos\s*n[ºo°]?\s*:?'], 'pattern': r'\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}'}),
    ('VARA',              {'rotulos': [r'vara\s+do\s+trabalho', r'vara\s+federal'], 'pattern': None}),
    ('RECLAMANTE',        {'rotulos': [r'reclamante\s*:', r'autor[a]?\s*:'], 'pattern': None}),
    ('RECLAMADA',         {'rotulos': [r'reclamad[ao]\s*:', r'r[ée]\s*:'], 'pattern': None}),
    # Perito
    ('PERITO_NOME',       {'rotulos': [r'perit[oa]\s+judicial', r'engenheiro?a?\s+de\s+seguran'], 'pattern': None}),
    ('PERITO_REGISTRO',   {'rotulos': [r'crea\s+', r'registro\s+'], 'pattern': r'\d{2}\.\d{2}\.\d{3}\.\d{3}'}),
    # Contrato
    ('CARGO',             {'rotulos': [r'cargo\s*:', r'fun[çc][aã]o\s*:'], 'pattern': None}),
    ('DATA_ADMISSAO',     {'rotulos': [r'in[ií]cio', r'admiss[aã]o', r'per[ií]odo\s+de\s+contrato'], 'pattern': r'\d{2}/\d{2}/\d{4}'}),
    ('DATA_DEMISSAO',     {'rotulos': [r'fim', r'demiss[aã]o', r'rescis[aã]o'], 'pattern': r'\d{2}/\d{2}/\d{4}'}),
    ('DATA_PRESCRICAO',   {'rotulos': [r'prescri[çc][aã]o'], 'pattern': r'\d{2}/\d{2}/\d{4}'}),
    # Vistoria
    ('DATA_VISTORIA',     {'rotulos': [r'data\s+(?:e\s+)?hor[aá]rio?\s*:', r'data\s+da\s+vistoria'], 'pattern': r'\d{2}/\d{2}/\d{4}'}),
    ('HORA_VISTORIA',     {'rotulos': [r'(?:às|as)\s+', r'hor[aá]rio?\s*:'], 'pattern': r'\d{1,2}h\d{0,2}'}),
    ('LOCAL_VISTORIA',    {'rotulos': [r'local\s*:'], 'pattern': None}),
    ('ENDERECO_VISTORIA', {'rotulos': [r'endere[çc]o\s*:'], 'pattern': None}),
    ('CIDADE_VISTORIA',   {'rotulos': [r'cidade\s*:', r'munic[ií]pio'], 'pattern': None}),
    # Medições
    ('MEDICAO_RUIDO',     {'rotulos': [r'ru[ií]do\s*\(dba\)', r'ru[ií]do.*n[ií]vel\s+obtido'], 'pattern': r'\d{2,3}[,\.]\d'}),
    ('MEDICAO_CALOR',     {'rotulos': [r'calor', r'ibutg'], 'pattern': r'\d{2,3}[,\.]\d'}),
    # Honorários
    ('HONORARIOS_TOTAL',  {'rotulos': [r'custo\s+total', r'honor[aá]rios.*total'], 'pattern': r'R\$\s*[\d\.,]+'}),
    # Documento
    ('DATA_DOCUMENTO_EXTENSO', {'rotulos': [r'são\s+paulo\s*,', r'termos\s+em\s+que'], 'pattern': r'\d{1,2}\s+de\s+\w+\s+de\s+\d{4}'}),
])


# ─── Funções de Parsing ──────────────────────────────────────────────────────

def extract_text_from_docx(path):
    """Extrai texto plano de um .docx/.docm para análise."""
    paragraphs = []
    with zipfile.ZipFile(path) as z:
        xml_content = z.read('word/document.xml')
    root = ET.fromstring(xml_content)
    for p in root.iter(f'{{{W}}}p'):
        texts = []
        for t in p.iter(f'{{{W}}}t'):
            if t.text:
                texts.append(t.text)
        line = ''.join(texts).strip()
        if line:
            paragraphs.append(line)
    return paragraphs


def detect_sections(paragraphs):
    """Detecta as seções-padrão de um laudo e retorna mapa posicional.

    Returns:
        list of dict: [{'secao': 'CAPA', 'inicio': 0, 'titulo': '...', 'fim': 45}, ...]
    """
    found = []

    for i, para in enumerate(paragraphs):
        para_clean = para.strip()
        para_lower = para_clean.lower()
        if len(para_clean) < 3 or len(para_clean) > 200:
            continue

        for secao_nome, patterns, _obrigatoria in SECOES_PADRAO:
            # Evitar detectar a mesma seção duas vezes (pegar a primeira ocorrência)
            already = [s for s in found if s['secao'] == secao_nome]
            if already:
                # Para ANALISE e QUESITOS, permitir múltiplas sub-seções
                if secao_nome not in ('ANALISE', 'QUESITOS'):
                    continue

            for pat in patterns:
                if re.search(pat, para_lower):
                    found.append({
                        'secao': secao_nome,
                        'inicio': i,
                        'titulo': para_clean[:100],
                    })
                    break
            else:
                continue
            break  # matched this paragraph to a section, move on

    # Calcular 'fim' de cada seção (= início da próxima - 1)
    found.sort(key=lambda x: x['inicio'])
    for idx, sec in enumerate(found):
        if idx + 1 < len(found):
            sec['fim'] = found[idx + 1]['inicio'] - 1
        else:
            sec['fim'] = len(paragraphs) - 1

    return found


def detect_process_data(paragraphs, known_data=None):
    """Detecta dados variáveis no texto do laudo.

    Args:
        paragraphs: lista de parágrafos do laudo
        known_data: dict com dados conhecidos (ex: da planilha Excel)

    Returns:
        dict com marcador → valor encontrado
    """
    full_text = '\n'.join(paragraphs)
    detected = {}

    if known_data is None:
        known_data = {}

    # 1. Matching direto: se temos dados conhecidos, buscar no texto
    direct_map = {
        'Número do Processo': 'NUMERO_PROCESSO',
        'Reclamante': 'RECLAMANTE',
        'Reclamada': 'RECLAMADA',
        'Cargo': 'CARGO',
        'Admissão': 'DATA_ADMISSAO',
        'Demissão': 'DATA_DEMISSAO',
        'Endereço': 'ENDERECO_VISTORIA',
        'Vara': 'VARA',
        'Cidade': 'CIDADE_VISTORIA',
    }
    for excel_col, marker in direct_map.items():
        val = known_data.get(excel_col, '').strip()
        if val and val in full_text:
            detected[marker] = val

    # 2. Pattern-based: detectar por contexto (rótulos + regex)
    for i, para in enumerate(paragraphs):
        para_lower = para.lower().strip()

        # Número do processo (padrão CNJ)
        if 'NUMERO_PROCESSO' not in detected:
            m = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}', para)
            if m:
                detected.setdefault('NUMERO_PROCESSO', m.group())

        # Reclamante: linha após "Reclamante:"
        if 'RECLAMANTE' not in detected:
            if re.search(r'reclamante\s*:', para_lower):
                after = re.sub(r'.*reclamante\s*:\s*', '', para, flags=re.IGNORECASE).strip()
                if after:
                    detected['RECLAMANTE'] = after
                elif i + 1 < len(paragraphs):
                    detected['RECLAMANTE'] = paragraphs[i + 1].strip()

        # Reclamada: linha após "Reclamada:"
        if 'RECLAMADA' not in detected:
            if re.search(r'reclamad[ao]\s*:', para_lower):
                after = re.sub(r'.*reclamad[ao]\s*:\s*', '', para, flags=re.IGNORECASE).strip()
                if after:
                    detected['RECLAMADA'] = after
                elif i + 1 < len(paragraphs):
                    detected['RECLAMADA'] = paragraphs[i + 1].strip()

        # Data e horário da vistoria
        if 'DATA_VISTORIA' not in detected:
            if re.search(r'data\s+e\s+hor[aá]rio\s*:', para_lower) or \
               re.search(r'data\s+da\s+(?:vistoria|per[ií]cia)\s*:', para_lower) or \
               re.search(r'^data\s*:', para_lower):
                target = para if re.search(r'\d{2}/\d{2}/\d{4}', para) else (paragraphs[i+1] if i+1 < len(paragraphs) else '')
                dm = re.search(r'(\d{2}/\d{2}/\d{4})', target)
                if dm:
                    detected['DATA_VISTORIA'] = dm.group(1)
                hm = re.search(r'(?:às|as)\s+(\d{1,2}h\d{0,2})', target)
                if hm:
                    detected['HORA_VISTORIA'] = hm.group(1)

        # Local da vistoria
        if 'LOCAL_VISTORIA' not in detected:
            if re.search(r'^local\s*:', para_lower):
                after = re.sub(r'^local\s*:\s*', '', para, flags=re.IGNORECASE).strip()
                if after:
                    detected['LOCAL_VISTORIA'] = after
                elif i + 1 < len(paragraphs):
                    detected['LOCAL_VISTORIA'] = paragraphs[i + 1].strip()

        # Endereço
        if 'ENDERECO_VISTORIA' not in detected:
            if re.search(r'^endere[çc]o\s*:', para_lower):
                after = re.sub(r'^endere[çc]o\s*:\s*', '', para, flags=re.IGNORECASE).strip()
                if after:
                    detected['ENDERECO_VISTORIA'] = after
                elif i + 1 < len(paragraphs):
                    detected['ENDERECO_VISTORIA'] = paragraphs[i + 1].strip()

        # Cargo
        if 'CARGO' not in detected:
            if re.search(r'^cargo\s*$', para_lower) or re.search(r'^cargo\s*:', para_lower):
                after = re.sub(r'^cargo\s*:?\s*', '', para, flags=re.IGNORECASE).strip()
                if after:
                    detected['CARGO'] = after
                elif i + 1 < len(paragraphs):
                    detected['CARGO'] = paragraphs[i + 1].strip()

        # Datas de contrato (tabela: Início / Fim)
        if 'DATA_ADMISSAO' not in detected:
            if re.search(r'per[ií]odo\s+de\s+contrato', para_lower) or \
               re.search(r'per[ií]odo\s+laboral', para_lower):
                if i + 1 < len(paragraphs):
                    dates = re.findall(r'\d{2}/\d{2}/\d{4}', paragraphs[i + 1])
                    if len(dates) >= 2:
                        detected['DATA_ADMISSAO'] = dates[0]
                        detected['DATA_DEMISSAO'] = dates[1]
                    elif len(dates) == 1:
                        detected['DATA_ADMISSAO'] = dates[0]

        # Admissão/Demissão isolados
        if 'DATA_ADMISSAO' not in detected:
            if re.search(r'(?:admiss[aã]o|in[ií]cio)\s*:?\s*(\d{2}/\d{2}/\d{4})', para):
                m = re.search(r'(\d{2}/\d{2}/\d{4})', para)
                if m:
                    detected['DATA_ADMISSAO'] = m.group(1)
        if 'DATA_DEMISSAO' not in detected:
            if re.search(r'(?:demiss[aã]o|rescis[aã]o|fim)\s*:?\s*(\d{2}/\d{2}/\d{4})', para):
                m = re.search(r'(\d{2}/\d{2}/\d{4})', para)
                if m:
                    detected['DATA_DEMISSAO'] = m.group(1)

        # Prescrição
        if 'DATA_PRESCRICAO' not in detected:
            if re.search(r'prescri[çc][aã]o', para_lower):
                dm = re.search(r'(\d{2}/\d{2}/\d{4})', para)
                if dm:
                    detected['DATA_PRESCRICAO'] = dm.group(1)
                elif i + 1 < len(paragraphs):
                    dm = re.search(r'(\d{2}/\d{2}/\d{4})', paragraphs[i + 1])
                    if dm:
                        detected['DATA_PRESCRICAO'] = dm.group(1)

        # Honorários
        if 'HONORARIOS_TOTAL' not in detected:
            if re.search(r'custo\s+total|valor\s+total|total\s*:', para_lower):
                m = re.search(r'R\$\s*[\d\.,]+', para)
                if m:
                    detected['HONORARIOS_TOTAL'] = m.group()

        # Data do documento (extenso)
        if 'DATA_DOCUMENTO_EXTENSO' not in detected:
            m = re.search(
                r'(\d{1,2}\s+de\s+(?:janeiro|fevereiro|março|abril|maio|junho|julho|'
                r'agosto|setembro|outubro|novembro|dezembro)\s+de\s+\d{4})',
                para, re.IGNORECASE)
            if m:
                detected['DATA_DOCUMENTO_EXTENSO'] = m.group(1)

    # 3. Detectar perito (nome que aparece com "Perita Judicial" ou "CREA")
    for i, para in enumerate(paragraphs):
        if 'PERITO_NOME' not in detected:
            m = re.search(r'(.+?),\s*Engenheiro?a?\s+de\s+Seguran', para)
            if m:
                detected['PERITO_NOME'] = m.group(1).strip()
        if 'PERITO_REGISTRO' not in detected:
            m = re.search(r'(?:CREA|crea)\s+(\d{2}\.\d{2}\.\d{3}\.\d{3})', para)
            if m:
                detected['PERITO_REGISTRO'] = m.group(1)

    # 4. Detectar tipo do laudo
    full_lower = full_text.lower()
    has_insal = 'análise de insalubridade' in full_lower or 'quanto ao ruído' in full_lower or 'insalubridade' in full_lower
    has_peric = 'análise de periculosidade' in full_lower or 'quanto à periculosidade' in full_lower
    if has_insal and has_peric:
        detected['_TIPO_LAUDO'] = 'INS_PER'
    elif has_peric:
        detected['_TIPO_LAUDO'] = 'PER'
    else:
        detected['_TIPO_LAUDO'] = 'INS'

    return detected


# ─── Cross-run replacement (string-based, preserva namespaces) ────────────────

def _extract_wt_contents(para_xml):
    """Extrai conteúdos de <w:t> de um bloco <w:p> XML bruto.

    Returns:
        list of (start_pos, end_pos, text): posições no XML e texto de cada <w:t>
    """
    results = []
    # Regex para encontrar <w:t ...>texto</w:t> ou <w:t>texto</w:t>
    for m in re.finditer(r'(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)', para_xml, re.DOTALL):
        text_start = m.start(2)
        text_end = m.end(2)
        text = m.group(2)
        results.append((text_start, text_end, text))
    return results


def _replace_cross_run_in_para(para_xml, target, replacement):
    """Substitui `target` por `replacement` em um parágrafo XML bruto,
    mesmo que o target esteja dividido entre múltiplos <w:t>.

    Trabalha diretamente no string XML, SEM usar ElementTree,
    preservando todos os namespaces e formatação original.

    Returns:
        (new_para_xml, count): XML modificado e número de substituições
    """
    wt_list = _extract_wt_contents(para_xml)
    if not wt_list:
        return para_xml, 0

    # Concatenar textos e mapear posições
    concat = ''
    pos_map = []  # [(concat_start, concat_end, wt_index)]
    for idx, (xml_start, xml_end, text) in enumerate(wt_list):
        c_start = len(concat)
        concat += text
        pos_map.append((c_start, len(concat), idx))

    # Buscar target no texto concatenado
    count = 0
    search_start = 0
    # Vamos coletar as mudanças necessárias: [(wt_index, new_text)]
    changes = {}  # wt_index → new_text

    while True:
        pos = concat.find(target, search_start)
        if pos == -1:
            break

        target_end = pos + len(target)
        count += 1

        # Quais w:t são afetados
        affected = []
        for c_start, c_end, wt_idx in pos_map:
            if c_end > pos and c_start < target_end:
                affected.append((c_start, c_end, wt_idx))

        if not affected:
            search_start = pos + 1
            continue

        first_c_start, first_c_end, first_idx = affected[0]
        first_text = changes.get(first_idx, wt_list[first_idx][2])

        local_start = pos - first_c_start

        if len(affected) == 1:
            local_end = target_end - first_c_start
            new_text = first_text[:local_start] + replacement + first_text[local_end:]
            changes[first_idx] = new_text
        else:
            # Primeiro run: manter antes + replacement
            before = first_text[:local_start]
            changes[first_idx] = before + replacement

            # Intermediários: esvaziar
            for i in range(1, len(affected) - 1):
                _, _, mid_idx = affected[i]
                changes[mid_idx] = ''

            # Último: manter depois
            last_c_start, last_c_end, last_idx = affected[-1]
            last_text = changes.get(last_idx, wt_list[last_idx][2])
            local_end = target_end - last_c_start
            changes[last_idx] = last_text[local_end:]

        # Recalcular concat para próxima busca
        concat = ''
        new_pos_map = []
        for idx2, (xs, xe, txt) in enumerate(wt_list):
            c_s = len(concat)
            concat += changes.get(idx2, txt)
            new_pos_map.append((c_s, len(concat), idx2))
        pos_map = new_pos_map
        search_start = pos + len(replacement)

    if not changes:
        return para_xml, 0

    # Aplicar mudanças no XML bruto (de trás para frente para preservar offsets)
    result = para_xml
    for wt_idx in sorted(changes.keys(), reverse=True):
        xml_start, xml_end, _old_text = wt_list[wt_idx]
        new_text = changes[wt_idx]
        # Escapar para XML
        new_text_esc = new_text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        result = result[:xml_start] + new_text_esc + result[xml_end:]

    return result, count


def replace_in_xml_string(xml_str, detected):
    """Substitui valores detectados por marcadores [NOME] diretamente no XML string.

    NÃO usa ElementTree — preserva todos os namespaces e formatação original.

    Returns:
        (modified_xml, list of (marker, value, count))
    """
    replacements = []

    # Ordenar: substituir valores mais longos primeiro
    items = [(marker, value) for marker, value in detected.items()
             if not marker.startswith('_') and value and len(value) >= 2]
    items.sort(key=lambda x: len(x[1]), reverse=True)

    # Variantes UPPER primeiro
    upper_items = []
    for marker in ['RECLAMANTE', 'RECLAMADA']:
        val = detected.get(marker, '')
        if val:
            val_upper = val.upper()
            if val_upper != val:
                upper_items.append((f'{marker}_UPPER', val_upper))

    for marker, value in upper_items + items:
        marker_tag = f'[{marker}]'
        total_count = 0

        # Encontrar todos os blocos <w:p>...</w:p> e processar cada um
        new_xml_parts = []
        last_end = 0

        for m in re.finditer(r'<w:p[\s>].*?</w:p>', xml_str, re.DOTALL):
            # Adicionar o que vem antes deste parágrafo
            new_xml_parts.append(xml_str[last_end:m.start()])

            para_xml = m.group()
            modified_para, count = _replace_cross_run_in_para(para_xml, value, marker_tag)
            total_count += count
            new_xml_parts.append(modified_para)
            last_end = m.end()

        # Adicionar o restante
        new_xml_parts.append(xml_str[last_end:])

        if total_count > 0:
            xml_str = ''.join(new_xml_parts)
            replacements.append((marker, value, total_count))

    return xml_str, replacements


def build_template(input_path, output_dir, known_data=None, perito_name=None):
    """Pipeline principal: laudo pronto → template com marcadores.

    Args:
        input_path: caminho do .docx/.docm do laudo pronto
        output_dir: pasta de saída para os templates
        known_data: dict com dados do processo (opcional, melhora detecção)
        perito_name: nome do perito (para nome do arquivo)

    Returns:
        dict com resultado (caminhos dos templates, marcadores encontrados)
    """
    print(f"\n{'='*60}")
    print(f"  Template Builder v1.1")
    print(f"  Input: {os.path.basename(input_path)}")
    print(f"{'='*60}\n")

    # 1. Extrair texto para análise
    print("[1/6] Extraindo texto do laudo...")
    paragraphs = extract_text_from_docx(input_path)
    print(f"  → {len(paragraphs)} parágrafos extraídos")

    # 2. Detectar seções-padrão
    print("\n[2/6] Detectando seções-padrão...")
    sections = detect_sections(paragraphs)
    if sections:
        for sec in sections:
            print(f"  → [{sec['secao']}] parágrafo {sec['inicio']}-{sec['fim']}: "
                  f"\"{sec['titulo'][:70]}\"")
    else:
        print("  → Nenhuma seção detectada automaticamente")

    # Verificar obrigatórias ausentes
    found_names = {s['secao'] for s in sections}
    for nome, _, obrigatoria in SECOES_PADRAO:
        if obrigatoria and nome not in found_names:
            print(f"  ⚠ Seção obrigatória não encontrada: {nome}")

    # 3. Detectar dados variáveis
    print("\n[3/6] Detectando dados variáveis...")
    detected = detect_process_data(paragraphs, known_data)
    tipo_laudo = detected.pop('_TIPO_LAUDO', 'INS')
    print(f"  → Tipo de laudo detectado: {tipo_laudo}")
    print(f"  → {len(detected)} campos detectados:")
    for k, v in detected.items():
        print(f"    [{k}] = {v[:60]}{'...' if len(str(v)) > 60 else ''}")

    # 4. Substituir no XML (cross-run, string-based — preserva namespaces)
    print(f"\n[4/6] Substituindo valores por marcadores no XML (cross-run)...")

    # Descompactar o docx em /tmp
    work_dir = tempfile.mkdtemp(prefix='template_builder_')

    with zipfile.ZipFile(input_path) as z:
        z.extractall(work_dir)

    # Processar document.xml + headers/footers
    xml_files = []
    word_dir = os.path.join(work_dir, 'word')
    for fname in os.listdir(word_dir):
        if fname in ('document.xml',) or \
           (fname.startswith(('header', 'footer')) and fname.endswith('.xml')):
            xml_files.append(os.path.join(word_dir, fname))

    all_replacements = []

    for xml_path in xml_files:
        with open(xml_path, 'rb') as f:
            raw = f.read()
        xml_str = raw.decode('utf-8')
        xml_str, reps = replace_in_xml_string(xml_str, detected)
        all_replacements.extend(reps)
        with open(xml_path, 'wb') as f:
            f.write(xml_str.encode('utf-8'))

    print(f"  → {len(all_replacements)} grupos de substituição:")
    for marker, val, count in all_replacements:
        print(f"    [{marker}]: {count}x — '{val[:50]}'")

    # 5. Empacotar templates
    print(f"\n[5/6] Gerando templates (INS, PER, INS+PER)...")

    os.makedirs(output_dir, exist_ok=True)
    perito_prefix = perito_name.replace(' ', '_') if perito_name else 'PERITO'

    tipo_suffix = {'INS': 'INS', 'PER': 'PER', 'INS_PER': 'INS_PER'}
    base_name = f"LAUDO_TEMPLATE_{perito_prefix}_{tipo_suffix[tipo_laudo]}.docx"
    base_path = os.path.join(output_dir, base_name)

    _repack_docx(work_dir, base_path)
    print(f"  → Base ({tipo_laudo}): {base_name}")

    all_types = ['INS', 'PER', 'INS_PER']
    generated = {tipo_laudo: base_path}

    for t in all_types:
        if t == tipo_laudo:
            continue
        name = f"LAUDO_TEMPLATE_{perito_prefix}_{t}.docx"
        path = os.path.join(output_dir, name)
        shutil.copy2(base_path, path)
        generated[t] = path
        print(f"  → Variante ({t}): {name} [cópia — adaptar manualmente em v1]")

    # 6. Gerar mapa de marcadores
    print(f"\n[6/6] Gerando mapa de marcadores...")
    map_name = f"MAPA_MARCADORES_{perito_prefix}.md"
    map_path = os.path.join(output_dir, map_name)

    _generate_marker_map(map_path, detected, all_replacements, tipo_laudo,
                         perito_name, input_path, sections, paragraphs)
    print(f"  → {map_name}")

    # Limpar work dir
    shutil.rmtree(work_dir, ignore_errors=True)

    result = {
        'tipo_detectado': tipo_laudo,
        'templates': generated,
        'mapa_marcadores': map_path,
        'campos_detectados': len(detected),
        'substituicoes': sum(r[2] for r in all_replacements),
        'detected_data': detected,
        'sections': sections,
    }

    print(f"\n{'='*60}")
    print(f"  Concluído!")
    print(f"  Templates: {len(generated)}")
    print(f"  Marcadores: {len(detected)}")
    print(f"  Substituições: {sum(r[2] for r in all_replacements)}")
    print(f"  Seções detectadas: {len(sections)}")
    print(f"{'='*60}\n")

    return result


def _repack_docx(work_dir, output_path):
    """Reempacota a pasta de trabalho como .docx.

    Se o input era .docm (macroEnabled), corrige o ContentType para .docx
    e remove vbaProject para evitar que o Word mostre como corrompido.
    """
    # 1. Corrigir [Content_Types].xml se necessário (.docm → .docx)
    ct_path = os.path.join(work_dir, '[Content_Types].xml')
    if os.path.exists(ct_path):
        with open(ct_path, 'rb') as f:
            ct = f.read().decode('utf-8')
        # Trocar macroEnabled por documento normal
        ct_modified = ct.replace(
            'application/vnd.ms-word.document.macroEnabled.main+xml',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
        )
        # Remover referência ao vbaProject se existir
        ct_modified = re.sub(
            r'<Override\s+PartName="/word/vbaProject\.bin"[^/]*/>\s*', '', ct_modified
        )
        ct_modified = re.sub(
            r'<Override\s+PartName="/word/vbaData\.xml"[^/]*/>\s*', '', ct_modified
        )
        if ct_modified != ct:
            with open(ct_path, 'wb') as f:
                f.write(ct_modified.encode('utf-8'))

    # 2. Remover vbaProject.bin se existir (macros não vão para template)
    vba_path = os.path.join(work_dir, 'word', 'vbaProject.bin')
    if os.path.exists(vba_path):
        os.remove(vba_path)
    vba_data = os.path.join(work_dir, 'word', 'vbaData.xml')
    if os.path.exists(vba_data):
        os.remove(vba_data)

    # 3. Empacotar
    with zipfile.ZipFile(output_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root_dir, dirs, files in os.walk(work_dir):
            for file in files:
                file_path = os.path.join(root_dir, file)
                arcname = os.path.relpath(file_path, work_dir)
                zf.write(file_path, arcname)


def _generate_marker_map(path, detected, replacements, tipo_laudo, perito_name,
                         source_file, sections, paragraphs):
    """Gera o mapa de marcadores em Markdown."""

    categories = OrderedDict([
        ('Identificação', ['NUMERO_PROCESSO', 'VARA', 'VARA_CIDADE', 'RECLAMANTE',
                          'RECLAMANTE_UPPER', 'RECLAMADA', 'RECLAMADA_UPPER', 'DEMAIS_RECLAMADAS']),
        ('Perito', ['PERITO_NOME', 'PERITO_TITULO', 'PERITO_REGISTRO']),
        ('Contrato', ['CARGO', 'DATA_ADMISSAO', 'DATA_DEMISSAO', 'DATA_PRESCRICAO',
                      'PERIODO_AVALIADO_INI', 'PERIODO_AVALIADO_FIM']),
        ('Vistoria', ['DATA_VISTORIA', 'HORA_VISTORIA', 'LOCAL_VISTORIA',
                      'ENDERECO_VISTORIA', 'CIDADE_VISTORIA']),
        ('Atividades', ['DESCRICAO_ATIVIDADES', 'VERSAO_RECLAMADA',
                       'EQUIPAMENTOS_UTILIZADOS', 'RAMO_ATIVIDADE']),
        ('Medições', ['MEDICAO_RUIDO', 'MEDICAO_CALOR', 'MEDICAO_FRIO',
                     'MEDICAO_UMIDADE', 'MEDICAO_RADIACAO', 'MEDICAO_AERODISPERSOIDE',
                     'MEDICAO_QUIMICO', 'MEDICAO_BIOLOGICO']),
        ('EPIs/EPCs', ['EPI_DOCUMENTACAO', 'EPC_EXISTENTES']),
        ('Conclusão', ['CONCLUSAO_INSALUBRIDADE', 'CONCLUSAO_PERICULOSIDADE']),
        ('Honorários', ['HONORARIOS_HORAS', 'HONORARIOS_HORA_VALOR',
                       'HONORARIOS_TOTAL', 'HONORARIOS_EXTENSO']),
        ('Quesitos', ['QUESITOS_RECLAMANTE', 'QUESITOS_RECLAMADA']),
        ('Documento', ['DATA_DOCUMENTO_EXTENSO', 'CIDADE_DOCUMENTO', 'DIA', 'MES', 'ANO']),
    ])

    rep_dict = {r[0]: r for r in replacements}

    lines = [
        f"# Mapa de Marcadores — {perito_name or 'Perito'}",
        f"",
        f"**Gerado em**: {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        f"**Fonte**: `{os.path.basename(source_file)}`",
        f"**Tipo detectado**: {tipo_laudo}",
        f"**Templates gerados**: INS, PER, INS+PER",
        f"",
        f"---",
        f"",
    ]

    # ── Seções detectadas ──
    lines.append("## Seções Detectadas")
    lines.append("")
    if sections:
        lines.append("| Seção | Parágrafo | Título |")
        lines.append("|---|---|---|")
        for sec in sections:
            lines.append(f"| **{sec['secao']}** | {sec['inicio']}-{sec['fim']} | {sec['titulo'][:70]} |")
        lines.append("")

        missing_secs = []
        found_names = {s['secao'] for s in sections}
        for nome, _, obrig in SECOES_PADRAO:
            if nome not in found_names:
                missing_secs.append((nome, obrig))
        if missing_secs:
            lines.append("**Seções não encontradas:**")
            lines.append("")
            for nome, obrig in missing_secs:
                flag = "⚠ obrigatória" if obrig else "opcional"
                lines.append(f"- `{nome}` ({flag})")
            lines.append("")
    else:
        lines.append("Nenhuma seção detectada automaticamente.")
        lines.append("")

    lines.extend(["---", ""])

    # ── Marcadores encontrados ──
    lines.append("## Marcadores Encontrados")
    lines.append("")
    lines.append("| Marcador | Valor Original | Substituições |")
    lines.append("|---|---|---|")

    found_count = 0
    for cat, markers in categories.items():
        cat_has = False
        for m in markers:
            if m in detected or m in rep_dict:
                if not cat_has:
                    lines.append(f"| **{cat}** | | |")
                    cat_has = True
                val = detected.get(m, rep_dict.get(m, ('', '', 0))[1] if m in rep_dict else '')
                count = rep_dict.get(m, ('', '', 0))[2] if m in rep_dict else 0
                val_display = str(val)[:50] + '...' if len(str(val)) > 50 else str(val)
                lines.append(f"| `[{m}]` | {val_display} | {count}x |")
                found_count += 1

    lines.extend([
        f"",
        f"**Total**: {found_count} marcadores ativos",
        f"",
        f"---",
        f"",
        f"## Marcadores Não Detectados (preencher manualmente)",
        f"",
    ])

    all_found = set(detected.keys()) | set(rep_dict.keys())
    missing = []
    for cat, markers in categories.items():
        for m in markers:
            if m not in all_found:
                missing.append((cat, m))

    if missing:
        lines.append(f"| Categoria | Marcador | Ação |")
        lines.append(f"|---|---|---|")
        for cat, m in missing:
            lines.append(f"| {cat} | `[{m}]` | Inserir manualmente no template |")
    else:
        lines.append("Todos os marcadores foram detectados automaticamente.")

    lines.extend([
        f"",
        f"---",
        f"",
        f"## Seções-Padrão de Laudo",
        f"",
        f"Seções comuns encontradas em laudos periciais (podem variar por perito):",
        f"",
        f"1. **CAPA** — Identificação do processo, partes, perito",
        f"2. **HONORARIOS** — Proposta de honorários / custo do laudo",
        f"3. **INFO_PERICIA** — Quem participou, instrumentação, metodologia",
        f"4. **ANALISE** — Análise técnica (insalubridade, periculosidade, agentes)",
        f"5. **QUESITOS** — Respostas aos quesitos do reclamante e reclamada",
        f"6. **FOTOS** — Registro fotográfico da vistoria",
        f"7. **CONCLUSAO** — Parecer final do perito",
        f"",
        f"---",
        f"",
        f"## Como Usar",
        f"",
        f"1. Os 3 templates (INS, PER, INS+PER) estão na pasta `Templates/`",
        f"2. O motor v6 (`gerar_pre_laudo_v6.py`) usa estes templates automaticamente",
        f"3. Para atualizar: edite o laudo modelo e rode `template_builder.py` novamente",
        f"4. Os templates PER e INS+PER foram gerados como cópia do base ({tipo_laudo})",
        f"   → Em v1, adapte manualmente as seções de periculosidade",
        f"   → Em v2, o builder fará esta adaptação automaticamente",
        f"",
        f"## Notas da v1.1",
        f"",
        f"- **Cross-run replacement**: valores fragmentados entre múltiplos `<w:r>` são",
        f"  tratados corretamente (ex: datas '26/07/2022' divididas em runs separados).",
        f"- **Detecção de seções**: identifica as 7 seções-padrão de laudo pericial.",
        f"- Marcadores de **Atividades** e **Quesitos** são textos longos — o builder v1",
        f"  não os substitui automaticamente. O motor v6 injeta via lógica própria.",
        f"- Marcadores de **Medições** (tabelas numéricas) serão tratados em v2.",
        f"- Para **Acompanhantes**: o motor v6 já trata a tabela dinamicamente.",
    ])

    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print("Uso: python3 template_builder.py <laudo.docx> [opções]")
        print("  --processo NUM    Busca dados na Base_Pericias.xlsx pelo número do processo")
        print("  --dados FILE.json Carrega dados do processo de um JSON")
        print("  --perito NOME     Nome do perito (para nome dos arquivos)")
        print("  --output DIR      Pasta de saída (default: Templates/)")
        return

    input_path = sys.argv[1]
    if not os.path.exists(input_path):
        print(f"ERRO: Arquivo não encontrado: {input_path}")
        return

    # Parse args
    known_data = None
    perito_name = None
    output_dir = 'Templates'

    args = sys.argv[2:]
    i = 0
    while i < len(args):
        if args[i] == '--processo' and i + 1 < len(args):
            num_proc = args[i + 1]
            known_data = _load_from_excel(num_proc)
            i += 2
        elif args[i] == '--dados' and i + 1 < len(args):
            with open(args[i + 1], encoding='utf-8') as f:
                known_data = json.load(f)
            i += 2
        elif args[i] == '--perito' and i + 1 < len(args):
            perito_name = args[i + 1]
            i += 2
        elif args[i] == '--output' and i + 1 < len(args):
            output_dir = args[i + 1]
            i += 2
        else:
            i += 1

    result = build_template(input_path, output_dir, known_data, perito_name)
    return result


def _load_from_excel(num_processo):
    """Carrega dados de um processo do Supabase (ou Excel como fallback)."""
    # Tentar Supabase primeiro
    try:
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'database'))
        from supabase_client import get_processo
        proc = get_processo(num_processo)
        if proc:
            print(f"  → Dados carregados do Supabase: {num_processo}")
            return proc
    except Exception as e:
        print(f"  ⚠ Supabase indisponível: {e}")

    # Fallback: Excel
    try:
        import openpyxl
        if not os.path.exists('Base_Pericias.xlsx'):
            print(f"  ⚠ Base_Pericias.xlsx não encontrada")
            return None
        wb = openpyxl.load_workbook('Base_Pericias.xlsx', read_only=True)
        ws = wb['Processos'] if 'Processos' in wb.sheetnames else wb.active
        headers = [c.value for c in ws[1]]
        proc_col = headers.index('Número do Processo') + 1
        for row in range(2, ws.max_row + 1):
            val = ws.cell(row=row, column=proc_col).value
            if val and num_processo in str(val):
                data = {}
                for ci, h in enumerate(headers):
                    if h:
                        v = ws.cell(row=row, column=ci + 1).value
                        data[h] = str(v).strip() if v else ''
                wb.close()
                print(f"  → Dados carregados da planilha: {num_processo}")
                return data
        wb.close()
        print(f"  ⚠ Processo {num_processo} não encontrado")
    except Exception as e:
        print(f"  ⚠ Erro ao ler planilha: {e}")
    return None


if __name__ == '__main__':
    main()
