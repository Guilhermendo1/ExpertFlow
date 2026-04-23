from __future__ import annotations

import re

from extrator.extractors._helpers import clean, validate_cnpj, cnpj_find_all


def _name_matches_context(name, context):
    """Verifica se o nome de uma empresa aparece no contexto (300 chars antes do CNPJ).
    Usa as 3 primeiras palavras significativas (>2 chars) do nome.
    """
    if not name:
        return False
    ctx_lower = re.sub(r'\s+', ' ', context.lower())
    words = [w for w in name.lower().split() if len(w) > 2][:3]
    return bool(words) and all(w in ctx_lower for w in words)


def extract_cnpj(peticao_text, full_text, reclamada_name='', demais_reclamadas='',
                 contest_text='', ppp_text=''):
    """Extrai CNPJ da reclamada principal e das demais reclamadas.

    REGRA PRINCIPAL: só atribui um CNPJ se o nome da empresa reclamada
    aparece no contexto próximo (300 chars antes). CNPJs de escritórios de
    advocacia, sindicatos, fornecedores e outras entidades são descartados.

    Estratégia:
      1. Buscar CNPJs na petição inicial (fonte mais confiável).
      2. Para cada CNPJ encontrado, verificar se o contexto menciona
         o nome da reclamada principal ou de alguma das demais reclamadas.
      3. Só associar se houver match pelo nome.
      4. Fallback para contestação/PPP APENAS para a reclamada principal,
         e APENAS se não encontrou na petição.

    Retorna: {'cnpj_reclamada': '...', 'cnpj_demais_reclamadas': '...'}
    """
    r = {'cnpj_reclamada': '', 'cnpj_demais_reclamadas': ''}

    reclamada_lower = reclamada_name.strip() if reclamada_name else ''
    demais_names = []
    if demais_reclamadas:
        demais_names = [n.strip() for n in demais_reclamadas.split('|') if n.strip()]

    # ── Fase 1: Buscar na petição (fonte principal) ────────────────────────
    pet_text = peticao_text if peticao_text else ''
    matches_pet = cnpj_find_all(pet_text) if pet_text else []

    # Deduplicar CNPJs (manter primeiro aparecimento)
    seen = set()
    unique_pet = []
    for item in matches_pet:
        if item['cnpj'] not in seen:
            seen.add(item['cnpj'])
            unique_pet.append(item)

    cnpj_reclamada = ''
    cnpjs_demais = []

    # Associar por nome — reclamada principal
    for item in unique_pet:
        if not cnpj_reclamada and _name_matches_context(reclamada_lower, item['context']):
            cnpj_reclamada = item['cnpj']
            break

    # Associar por nome — demais reclamadas (só se existem demais reclamadas)
    for dname in demais_names:
        for item in unique_pet:
            if item['cnpj'] == cnpj_reclamada:
                continue  # já é da principal
            if item['cnpj'] in cnpjs_demais:
                continue  # já atribuído
            if _name_matches_context(dname, item['context']):
                cnpjs_demais.append(item['cnpj'])
                break  # um CNPJ por nome de demais reclamada

    # ── Fase 2: Fallback — se a reclamada principal não foi encontrada ─────
    # Buscar na petição pelo primeiro CNPJ (ordem de aparição = geralmente
    # a reclamada na cláusula "Em face de...")
    if not cnpj_reclamada and unique_pet:
        # Usar o primeiro CNPJ da petição como fallback
        cnpj_reclamada = unique_pet[0]['cnpj']

    # ── Fase 3: Fallback em contestação/PPP para reclamada principal ───────
    if not cnpj_reclamada:
        for fallback_src in [contest_text, ppp_text, full_text]:
            if not fallback_src:
                continue
            fb_matches = cnpj_find_all(fallback_src)
            for item in fb_matches:
                if _name_matches_context(reclamada_lower, item['context']):
                    cnpj_reclamada = item['cnpj']
                    break
            if cnpj_reclamada:
                break
        # Último fallback: primeiro CNPJ do texto completo cujo contexto
        # mencione "reclamad" (provável referência à reclamada)
        if not cnpj_reclamada:
            for fallback_src in [contest_text, ppp_text, full_text]:
                if not fallback_src:
                    continue
                fb_matches = cnpj_find_all(fallback_src)
                for item in fb_matches:
                    if re.search(r'reclamad', item['context'], re.IGNORECASE):
                        cnpj_reclamada = item['cnpj']
                        break
                if cnpj_reclamada:
                    break

    r['cnpj_reclamada'] = cnpj_reclamada
    r['cnpj_demais_reclamadas'] = ' | '.join(cnpjs_demais) if cnpjs_demais else ''
    return r


def extract_ramo_atividade(ppp_text, peticao_text='', full_text=''):
    """Extrai o ramo de atividade / descrição CNAE da reclamada.

    Busca em ordem de prioridade (retorna o primeiro encontrado):
      1. "RAMO DE ATIVIDADE: <texto>"  (PPP / PCMSO / PGR)
      2. "CÓDIGO E DESCRIÇÃO DA ATIVIDADE ECONÔMICA PRINCIPAL" + linha seguinte
      3. "Descrição CNAE" header, seguida de dados na linha seguinte (PPP tabular)
      4. "CNAE: XXXX - Descrição" na mesma linha (holerite / PPP compacto)
      5. "CNAE  Grau de Risco  Descrição CNAE" seguida de dados (PPP tabular)

    Retorna a descrição textual do ramo (sem o código CNAE), ou '' se não encontrar.
    """
    sources = [s for s in [ppp_text, peticao_text, full_text] if s]

    for text in sources:
        if not text:
            continue

        # 1. "RAMO DE ATIVIDADE: texto" ou "RAMO DE ATIVIDADE   texto" (sem dois pontos)
        m = re.search(
            r'RAMO\s+DE\s+ATIVIDADE\s*:?\s+([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 1b. "Atividade principal: Fabricação de..." (PPP/LTCAT)
        m = re.search(
            r'Atividade\s+principal\s*:\s*([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 2. "CÓDIGO E DESCRIÇÃO DA ATIVIDADE ECONÔMICA PRINCIPAL" + próxima linha
        m = re.search(
            r'C[ÓO]DIGO\s+E\s+DESCRI[ÇC][ÃA]O\s+DA\s+ATIVIDADE\s+ECON[ÔO]MICA\s+PRINCIPAL'
            r'\s*\n\s*\d[\d./-]+\s*[-–]\s*([^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 3. Tabela PPP: "Descrição CNAE" header, linha seguinte com dados
        m = re.search(
            r'Descri[çc][aã]o\s+CNAE\s*\n'
            r'\s*\d[\d./-]+\s+\d?\s*([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 4. "CNAE: XXXX - Descrição" na mesma linha
        m = re.search(
            r'CNAE\s*:\s*\d[\d./-]+\s*[-–]\s*([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 5. "CNAE  Grau de Risco  Descrição CNAE" seguida de dados
        m = re.search(
            r'CNAE\s+Grau\s+de\s+Risco\s+Descri[çc][aã]o\s+CNAE\s*\n'
            r'\s*\d[\d./-]+\s+\d+\s+([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 6. "ATIVIDADE PRINCIPAL DE <descrição> (CNAE" — texto entre os dois marcadores
        m = re.search(
            r'ATIVIDADE\s+PRINCIPAL\s+DE\s+([A-ZÀ-Úa-zà-ú][^(]{5,120}?)\s*\(?\s*CNAE',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

        # 7. LTCAT: "Descrição do CNAE: TEXTO" (ex: "Descrição do CNAE: FORNECIMENTO E...")
        m = re.search(
            r'Descri[çc][ãa]o\s+do\s+CNAE\s*:\s*([A-ZÀ-Úa-zà-ú][^\n]{5,120})',
            text, re.IGNORECASE)
        if m:
            return clean(m.group(1)).rstrip('.')

    return ''


def extract_cnae_code(ppp_text, peticao_text='', full_text=''):
    """Extrai o código numérico CNAE (ex: '47.90-1/00') do PPP/LTCAT/petição.

    Busca padrões como:
      - "CNAE: 47.90-1/00"
      - "CNAE 4790100"
      - "Código CNAE: 47.90-1"
      - Tabela PPP com código na coluna CNAE
    """
    sources = [s for s in [ppp_text, peticao_text, full_text] if s]

    for text in sources:
        if not text:
            continue

        # Padrão 1: "CNAE: 47.90-1/00" ou "CNAE: 78.30-2-00" ou "CNAE 47.90-1/00"
        m = re.search(
            r'CNAE\s*:?\s*(\d{2}[\s.]?\d{2}[\s.-]?\d[\s/.-]?\d{0,2})',
            text, re.IGNORECASE)
        if m:
            code = re.sub(r'\s+', '', m.group(1))
            if len(code) >= 4:
                return code

        # Padrão 2: "Código e Descrição..." com código na linha seguinte
        m = re.search(
            r'C[ÓO]DIGO\s+E\s+DESCRI[ÇC][ÃA]O\s+DA\s+ATIVIDADE\s+ECON[ÔO]MICA'
            r'\s*\n\s*(\d{2}[\s.]?\d{2}[\s.-]?\d[\s/]?\d{0,2})',
            text, re.IGNORECASE)
        if m:
            code = re.sub(r'\s+', '', m.group(1))
            if len(code) >= 4:
                return code

        # Padrão 3: tabela "Descrição CNAE" com código no início da próxima linha
        m = re.search(
            r'Descri[çc][aã]o\s+CNAE\s*\n\s*(\d{2}[\s.]?\d{2}[\s.-]?\d[\s/]?\d{0,2})',
            text, re.IGNORECASE)
        if m:
            code = re.sub(r'\s+', '', m.group(1))
            if len(code) >= 4:
                return code

        # Padrão 4: "CNAE  Grau de Risco  Descrição CNAE" tabular
        m = re.search(
            r'CNAE\s+Grau\s+de\s+Risco\s+Descri[çc][aã]o\s+CNAE\s*\n'
            r'\s*(\d{2}[\s.]?\d{2}[\s.-]?\d[\s/]?\d{0,2})',
            text, re.IGNORECASE)
        if m:
            code = re.sub(r'\s+', '', m.group(1))
            if len(code) >= 4:
                return code

    return ''
