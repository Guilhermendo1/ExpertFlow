from __future__ import annotations

import logging
import re

from extrator.extractors._helpers import clean

try:
    from config import get_logger
    log = get_logger("extractor")
except ImportError:
    log = logging.getLogger("smartflow.extractor")


# ─── Patterns pré-compilados para extract_ata() ─────────────────────────────
_RE_ATA_REDESIG = re.compile(
    r'[Rr]edesig[^\n]{0,120}?(?:para\s+o\s+dia\s+|para\s+)(\d{2}/\d{2}/\d{4})',
    re.IGNORECASE)
_RE_ATA_INSTRUCAO = re.compile(
    r'[Aa]udi[eê]ncia\s+de\s+(?:\w+\s+){0,3}instru[çc][aã]'
    r'[\s\S]{0,100}?para\s+o\s+dia\s+(\d{2}/\d{2}/\d{4})',
    re.IGNORECASE)
_RE_ATA_VCOF = re.compile(
    r'instru[çc][aã][\s\S]{0,120}?designada\s+com\s+sucesso\s+para\s+(\d{2}/\d{2}/\d{4})',
    re.IGNORECASE)
_RE_ATA_PROSSEG = re.compile(
    r'prosseguir[áa]\s+em\s+instru[çc][aã][^\n]{0,120}?no\s+dia\s+(\d{2}/\d{2}/\d{2,4})',
    re.IGNORECASE)
# Prioridade 5: "designo o dia DD/MM/YYYY" (encerramento de instrução)
_RE_ATA_DESIGNO = re.compile(
    r'(?:instru[çc][aã]|encerramento)[\s\S]{0,200}?designo\s+o\s+dia\s+(\d{2}/\d{2}/\d{4})',
    re.IGNORECASE)


def extract_ata(text, numero=''):
    r = {'pedido_ata': '', 'endereco_pericia': '', 'data_audiencia': '',
         'hora_audiencia': '', 'demais_reclamadas': '', 'vara': '', 'juiz': ''}
    chunks = []
    for m in re.finditer(r'ATA DE AUDI[ÊE]NCIA', text, re.IGNORECASE):
        pos   = m.start()
        chunk = text[pos:pos + 25000]
        if re.search(r'\bEm\s+\d{1,2}\s+de\s+\w+\s+de\s+\d{4}', chunk, re.IGNORECASE):
            chunks.append(chunk)
    if not chunks:
        return r

    # Selecionar a melhor ATA: a mais recente que tenha Local da Perícia ou Audiência de Instrução.
    # Processos grandes podem ter 10+ ATAs; a última muitas vezes é de follow-up sem info útil.
    def _score_chunk(ck):
        s = 0
        if re.search(r'[Ll]ocal da per[íi]cia', ck, re.IGNORECASE): s += 2
        if re.search(r'prosseguir|instru[çc][aã]o.*dia|redesig', ck, re.IGNORECASE): s += 2
        if re.search(r'\bMM\.\s+\d', ck, re.IGNORECASE): s += 1  # Vara
        if re.search(r'Juiz.*Trabalho', ck, re.IGNORECASE): s += 1  # Juiz
        return s

    # Usar a última ATA se ela tem info, senão usar a de maior score
    chunk = chunks[-1]
    if _score_chunk(chunk) < 2 and len(chunks) > 1:
        best = max(chunks, key=_score_chunk)
        if _score_chunk(best) >= 2:
            chunk = best

    # Prioridade 1: redesignação explícita de audiência de instrução (partes devem comparecer)
    # Ex.: "Redesigno a audiência de INSTRUÇÃO para o dia 23/04/2026, às 10h20"
    # Ex.: "Fica redesignada audiência de instrução para o dia 14/04/2026"
    def _extract_hora(text_chunk, date_str):
        """Tenta extrair horário logo após a data da audiência."""
        # "para o dia DD/MM/AAAA, às HH:MM" ou "às HHhMM"
        m = re.search(
            re.escape(date_str) + r'[^,\n]{0,30}?[àa]s?\s+(\d{1,2}[h:]\d{2})',
            text_chunk, re.IGNORECASE)
        if m:
            hora = m.group(1).replace('h', ':')
            return hora.zfill(5)  # "8:00" → "08:00"
        # videoconferência: "para DD/MM/AAAA HH:MM"
        m = re.search(re.escape(date_str) + r'\s+(\d{2}:\d{2})', text_chunk)
        if m:
            return m.group(1)
        return ''

    # Prioridade 1: buscar em TODOS os chunks e TODAS as ATAs do texto
    # Patterns: redesignação, instrução, videoconferência, prosseguirá, designo
    # A última data encontrada é a correta (redesignações sobrescrevem)
    _all_dates = []
    _ata_patterns = [_RE_ATA_REDESIG, _RE_ATA_INSTRUCAO, _RE_ATA_VCOF, _RE_ATA_PROSSEG, _RE_ATA_DESIGNO]
    # Buscar em todas as ATAs do texto completo
    for _m_ata in re.finditer(r'ATA DE AUDI[ÊE]NCIA', text, re.IGNORECASE):
        _ata_chunk = text[_m_ata.start():_m_ata.start() + 8000]
        for _pat in _ata_patterns:
            for _m in _pat.finditer(_ata_chunk):
                raw_date = _m.group(1)
                # Normalizar ano 2 dígitos
                parts = raw_date.split('/')
                if len(parts) == 3 and len(parts[2]) == 2:
                    raw_date = f'{parts[0]}/{parts[1]}/20{parts[2]}'
                _all_dates.append((raw_date, _ata_chunk, _m_ata.start()))
    # Usar a data da ATA mais avançada no texto (última redesignação)
    if _all_dates:
        _all_dates.sort(key=lambda x: x[2])  # ordenar por posição no texto
        r['data_audiencia'] = _all_dates[-1][0]
        r['hora_audiencia'] = _extract_hora(_all_dates[-1][1], _all_dates[-1][0])
    m_prox = _RE_ATA_REDESIG.search(chunk) if not _all_dates else None
    if m_prox:
        r['data_audiencia'] = m_prox.group(1)
        r['hora_audiencia'] = _extract_hora(chunk, m_prox.group(1))
    else:
        # Prioridade 2: qualquer audiência de instrução (incl. encerramento)
        # Captura padrão com possível quebra de linha antes de "para o dia":
        # Ex.: "Audiência de encerramento de instrução\npara o dia 13/03/2026"
        m_inst = _RE_ATA_INSTRUCAO.search(chunk)
        if m_inst:
            r['data_audiencia'] = m_inst.group(1)
            r['hora_audiencia'] = _extract_hora(chunk, m_inst.group(1))
        else:
            # Prioridade 3: formato de videoconferência — sem "para o dia"
            # Ex.: "instrução por videoconferência'\ndesignada com sucesso para 20/03/2026 17:05"
            for ck in chunks + [text[m.start():m.start()+3000]
                                 for m in re.finditer(r'ATA DE AUDI[ÊE]NCIA', text, re.IGNORECASE)
                                 if text[m.start():m.start()+3000] not in chunks]:
                m_vcof = _RE_ATA_VCOF.search(ck)
                if m_vcof:
                    r['data_audiencia'] = m_vcof.group(1)
                    r['hora_audiencia'] = _extract_hora(ck, m_vcof.group(1))
                    break
            if not r['data_audiencia']:
                # Prioridade 4: "prosseguirá em instrução PRESENCIAL no dia DD/MM/YY[YY]"
                # Ex.: "A audiência prosseguirá em instrução PRESENCIAL no dia 21/08/24 às 13h45"
                m_pross = _RE_ATA_PROSSEG.search(chunk)
                if m_pross:
                    raw_date = m_pross.group(1)
                    # Normalizar ano de 2 dígitos: "21/08/24" → "21/08/2024"
                    parts = raw_date.split('/')
                    if len(parts) == 3 and len(parts[2]) == 2:
                        raw_date = f'{parts[0]}/{parts[1]}/20{parts[2]}'
                    r['data_audiencia'] = raw_date
                    r['hora_audiencia'] = _extract_hora(chunk, m_pross.group(1))
    # Se nenhuma data futura encontrada, campo fica vazio
    # (não retornamos a data passada da ATA, pois o perito precisa da data futura)

    pedidos = []
    if re.search(r'INSALUBRID', chunk, re.IGNORECASE): pedidos.append('Insalubridade')
    if re.search(r'PERICULOSID', chunk, re.IGNORECASE): pedidos.append('Periculosidade')
    r['pedido_ata'] = ' e '.join(pedidos)

    # Normalizar quebras de linha simples para capturar nomes multi-linha
    chunk_n = re.sub(r'(?<!\n)\n(?!\n)', ' ', chunk)

    # Vara: "na sala de sessões da MM. AJUDE 4.0, sob" ou "MM. Vara do Trabalho de X, sob"
    m_vara = re.search(r'\bMM\.\s+(.+?)\s*(?:,\s+sob\b|\s+sob\b)', chunk_n, re.IGNORECASE)
    if m_vara:
        vara_raw = re.sub(r'\s+', ' ', m_vara.group(1)).strip()
        # Remover artefatos de OCR (letras/dígitos isolados no meio do nome)
        vara_raw = re.sub(r'(?<!\w)\s+[a-z]\s+(?!\w)', ' ', vara_raw)
        r['vara'] = vara_raw.strip()

    # Juiz: "Juiz(a) do Trabalho NOME COMPLETO, realizou-se"
    m_juiz = re.search(
        r'Juiz\(?a?\)?\s+do\s+Trabalho\s+([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ][^,.\n]{4,80}?)(?:,|\.\s|\s+realizou)',
        chunk_n, re.IGNORECASE)
    if m_juiz:
        r['juiz'] = re.sub(r'\s+', ' ', m_juiz.group(1)).strip()

    all_reclamadas = []
    for m in re.finditer(
            r'Presente\s+a\s+parte\s+reclamada\s+(.+?),\s*representad',
            chunk_n, re.IGNORECASE | re.DOTALL):
        name = clean(m.group(1))
        name = re.sub(r'\s*[,;]\s*$', '', name).strip()
        if name and 3 < len(name) < 150:
            all_reclamadas.append(name)

    if len(all_reclamadas) > 1:
        r['demais_reclamadas'] = ' | '.join(all_reclamadas[1:])

    # Terminadores de endereço: quebra dupla, frases processuais, ou pontuação de cidade/UF
    _END_ADDR = (r'(?=\n\n|\nPoderá|\nEventuais|\nNo prazo|\nRedesig|\nHaja|\nAudiência|\nDocumento'
                 r'|\.\s+Faculta|\.\s+Quesitos|\.\s+HONORÁRIOS|\.\s+Os honorários)')
    # Prioridade 1: "local da/para perícia:" ou "local para realização da perícia:"
    _ADDR_PATTERNS = [
        r'[Ll]ocal\s+(?:da|para)\s+(?:se\s+)?(?:realiza[çc][ãa]o\s+(?:da\s+)?)?per[íi]cia[^:]*:\s*(.+?)' + _END_ADDR,
        r'[Ee]ndere[çc]o\s+(?:da\s+|para\s+)?[Pp]er[íi]cia[^:]*:\s*(.+?)' + _END_ADDR,
        r'[Ll]ocal\s+da\s+per[íi]cia[^:]*:\s*(.{10,300}?)(?:\n[A-Z]|Poderá)',
    ]
    for _pat in _ADDR_PATTERNS:
        m = re.search(_pat, chunk, re.DOTALL | re.IGNORECASE)
        if m:
            r['endereco_pericia'] = clean(m.group(1))
            break

    # Prioridade 2: "comparecer em/no endereço"
    if not r['endereco_pericia']:
        m = re.search(
            r'comparecer\s+(?:na|no|em|ao)\s+endere[çc]o\s*:?\s*'
            r'((?:Rua|Av\.?|Avenida|Alameda|Estrada|Rodovia|Pra[çc]a|Travessa)[^\n]{10,200})',
            chunk, re.IGNORECASE)
        if m:
            r['endereco_pericia'] = clean(m.group(1))

    # Prioridade 3 (TRT2): endereço da reclamada na ATA = local provável de perícia
    # Pattern: "com endereço a Rua X" ou "endereço na Rua X" dentro da ATA
    if not r['endereco_pericia']:
        _addr_patterns = [
            r'(?:com\s+endere[çc]o|endere[çc]o\s+(?:na|a|em))\s+(?:a\s+)?'
            r'((?:Rua|Av\.?|Avenida|Alameda|Estrada|Rodovia|Pra[çc]a|Travessa)\s+[^\n]{10,150})',
        ]
        _candidates = []
        for _pat in _addr_patterns:
            for _m in re.finditer(_pat, chunk, re.IGNORECASE):
                addr = clean(_m.group(1))
                # Descartar se é endereço de escritório/advogado
                ctx_before = chunk[max(0, _m.start()-150):_m.start()].lower()
                is_escritorio = any(kw in ctx_before for kw in ['escritório', 'escritorio', 'advogad', 'procurad'])
                if addr and len(addr) >= 15 and not is_escritorio:
                    _candidates.append(addr)
        if _candidates:
            # Usar o último candidato não-escritório (geralmente local de trabalho)
            # Em processos com múltiplas reclamadas, o local de trabalho
            # é tipicamente o endereço da empresa tomadora (condomínio, fábrica, etc.)
            r['endereco_pericia'] = _candidates[-1]
            # Truncar no CEP se necessário
            if len(r['endereco_pericia']) > 150:
                trunc = re.search(r'(\d{5}-?\d{3}|/[A-Z]{2})\b', r['endereco_pericia'])
                if trunc:
                    r['endereco_pericia'] = r['endereco_pericia'][:trunc.end()].strip('. ,')
    # Truncar no CEP ou cidade/UF se o endereço ficou longo demais
    if r['endereco_pericia'] and len(r['endereco_pericia']) > 150:
        # Tentar cortar no CEP (XXXXX-XXX) ou cidade/UF (/SP, /RJ etc.)
        trunc = re.search(r'(\d{5}-?\d{3}|/[A-Z]{2})\b', r['endereco_pericia'])
        if trunc:
            r['endereco_pericia'] = r['endereco_pericia'][:trunc.end()].strip('. ,')

    # Normalizar artefato de quebra de linha do pdftotext -layout:
    # "06818-\n   300" → "06818- 300" após clean(); corrigir para "06818-300"
    if r['endereco_pericia']:
        r['endereco_pericia'] = re.sub(r'(\d{5})-\s+(\d{3})', r'\1-\2', r['endereco_pericia'])

    # TRT2: filtrar endereço de escritório de advogado (não é o local da perícia)
    # Se o endereço encontrado NÃO está perto de "comparecer", "perícia", "vistoria",
    # mas está perto de "escritório", "advogad", "procurad" → descartá-lo e buscar outro
    if r['endereco_pericia']:
        addr = r['endereco_pericia']
        # Buscar no chunk original: onde este endereço aparece e qual o contexto
        addr_pos = chunk.find(addr[:30]) if addr else -1
        if addr_pos >= 0:
            ctx_before = chunk[max(0, addr_pos - 200):addr_pos].lower()
            is_escritorio = any(kw in ctx_before for kw in ['escritório', 'escritorio', 'advogad', 'procurad'])
            is_pericia = any(kw in ctx_before for kw in ['comparecer', 'perícia', 'pericia', 'vistoria', 'local da'])
            if is_escritorio and not is_pericia:
                # Endereço é de escritório — buscar outro na ATA
                log.debug('Endereço descartado (escritório): %s', addr[:50])
                r['endereco_pericia'] = ''
                # Tentar segundo endereço no mesmo chunk
                for pat in [
                    r'comparecer\s+(?:na|no|em|ao)\s+endere[çc]o\s*:?\s*([^\n]{10,200})',
                    r'per[íi]cia\s+(?:ser[aá]\s+)?realizada\s+(?:na|no|em)\s+([^\n]{10,200})',
                    # TRT2: endereço da reclamada na ATA (quando perícia é no local de trabalho)
                    r'(?:com\s+endere[çc]o|endere[çc]o\s+(?:na|a))\s+(?:a\s+)?(?:Rua|Av\.?|Avenida|Alameda|Estrada|Rodovia)\s+([^\n]{10,200})',
                ]:
                    m2 = re.search(pat, chunk, re.IGNORECASE)
                    if m2:
                        r['endereco_pericia'] = clean(m2.group(1))
                        if r['endereco_pericia']:
                            r['endereco_pericia'] = re.sub(r'(\d{5})-\s+(\d{3})', r'\1-\2', r['endereco_pericia'])
                            break

    return r


def extract_intimacao(text):
    r = {'data_limite_laudo': ''}
    matches = list(re.finditer(
        r'(?:laudo pericial|laudo)\s+até o dia\s+(\d{2}/\d{2}/\d{4})', text, re.IGNORECASE))
    if matches:
        r['data_limite_laudo'] = matches[-1].group(1)
    return r


def extract_despacho(text):
    """Extrai informações do DESPACHO pós-ata (Gaps 4, 5, 6, 8).

    Campos extraídos:
      - endereco_pericia: local da perícia (fallback se ATA não trouxe)
      - data_limite_laudo: prazo de entrega do laudo (fallback se Intimação não trouxe)
      - pedido_despacho: Insalubridade / Periculosidade (fallback se ATA não trouxe)
      - nomeacao_perito: nome do perito nomeado via despacho
      - email_perito: email do perito nomeado
    """
    r = {'endereco_pericia': '', 'data_limite_laudo': '', 'pedido_despacho': '',
         'nomeacao_perito': '', 'email_perito': ''}
    if not text:
        return r

    # ── Local da perícia ──────────────────────────────────────────────────
    for pat in [
        r'[Ll]ocal\s+(?:da\s+)?per[íi]cia[^:]*:\s*(.+?)(?=\n\n|\nDocumento|\nPrazo|\nPoderá|\nEventuais)',
        r'[Ee]ndere[çc]o\s+(?:da\s+|para\s+)?[Pp]er[íi]cia[^:]*:\s*(.+?)(?=\n\n|\nDocumento|\nPrazo)',
        r'per[íi]cia\s+(?:dever[áa]|ser[áa])\s+realizada\s+(?:no|na|em)\s+(.+?)(?=\n\n|,\s+no\s+dia|\.)',
    ]:
        m = re.search(pat, text, re.DOTALL | re.IGNORECASE)
        if m:
            r['endereco_pericia'] = clean(m.group(1))
            if r['endereco_pericia']:
                r['endereco_pericia'] = re.sub(r'(\d{5})-\s+(\d{3})', r'\1-\2', r['endereco_pericia'])
                # Truncar no CEP ou cidade/UF se ficou longo (texto processual grudado)
                if len(r['endereco_pericia']) > 150:
                    trunc = re.search(r'(\d{5}-?\d{3}|/[A-Z]{2})\b', r['endereco_pericia'])
                    if trunc:
                        r['endereco_pericia'] = r['endereco_pericia'][:trunc.end()].strip('. ,')
            break

    # ── Data limite do laudo ──────────────────────────────────────────────
    for pat in [
        r'(?:laudo\s+pericial|laudo)\s+(?:em|até)\s+(?:o\s+dia\s+)?(\d{2}/\d{2}/\d{4})',
        r'prazo\s+de\s+\d+\s+dias[^.]{0,80}?(?:laudo|per[ií]cia)[^.]{0,80}?(\d{2}/\d{2}/\d{4})',
        r'(?:entregar|apresentar|depositar)\s+(?:o\s+)?laudo[^.]{0,120}?(\d{2}/\d{2}/\d{4})',
        r'laudo[^.]{0,150}?at[eé]\s+(?:o\s+dia\s+)?(\d{2}/\d{2}/\d{4})',
    ]:
        m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
        if m:
            r['data_limite_laudo'] = m.group(1)
            break

    # ── Pedido (Insalubridade / Periculosidade) ───────────────────────────
    pedidos = []
    if re.search(r'insalubridade', text, re.IGNORECASE):
        pedidos.append('Insalubridade')
    if re.search(r'periculosidade', text, re.IGNORECASE):
        pedidos.append('Periculosidade')
    r['pedido_despacho'] = ' e '.join(pedidos)

    # ── Nomeação de perito (Gap 8) ────────────────────────────────────────
    # Padrões comuns em despachos:
    #   "Nomeio o(a) Sr(a). Perito(a) NOME"
    #   "Fica nomeado(a) perito(a) NOME"
    #   "Designo como perito(a) NOME"
    for pat in [
        r'(?:Nomeio|Designo|fica\s+nomead[oa])\s+(?:o\(?a?\)?\s*\.?\s*)?'
        r'(?:Sr\(?a?\)?\s*\.?\s*)?[Pp]erit[oa]\(?a?\)?\s+'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ][A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ\s]{3,80}?)(?:\s*,|\s*\n|\s*\.)',
        r'[Pp]erit[oa]\s+(?:nomeado|designado)[:\s]+([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ][A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ\s]{3,80}?)(?:\s*,|\s*\n|\s*\.)',
    ]:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            r['nomeacao_perito'] = re.sub(r'\s+', ' ', m.group(1)).strip()
            # Buscar email logo após o nome
            rest = text[m.end(): m.end() + 300]
            m_email = re.search(r'([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})', rest)
            if m_email:
                r['email_perito'] = m_email.group(1)
            break

    return r
