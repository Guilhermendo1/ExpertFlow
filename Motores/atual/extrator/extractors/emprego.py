from __future__ import annotations

import re

from extrator.extractors._helpers import clean, normalize_date, parse_dmy


def extract_ctps(full_text, reclamada_name=''):
    """Extrai admissão e demissão da Carteira de Trabalho Digital.

    A CTPS Digital lista contratos no formato:
        Contratos de trabalho
        DD/MM/YYYY - DD/MM/YYYY   (admissão - demissão)
        ou
        DD/MM/YYYY - Aberto       (ainda empregado)

    Retorna dict com data_admissao, data_demissao (strings DD/MM/YYYY ou '').
    Prioriza o contrato cujo Empregador casa com a reclamada (se informada),
    senão usa o primeiro contrato listado (mais recente).
    """
    result = {'data_admissao': '', 'data_demissao': '', 'ocupacao': ''}

    # Localizar seção da CTPS Digital
    ctps_match = re.search(r'Carteira\s+de\s+Trabalho\s+Digital', full_text, re.IGNORECASE)
    if not ctps_match:
        return result

    ctps_text = full_text[ctps_match.start():]

    # ── Primeiro: buscar contrato ATIVO no corpo principal da CTPS ──
    # O contrato atual (Aberto) aparece no topo da CTPS, ANTES da lista "Contratos de trabalho"
    # Formato: "DD/MM/YYYY - Aberto\nEmpregador\nNOME"
    ativo_match = re.search(
        r'(\d{2}/\d{2}/\d{4})\s*-\s*[Aa]berto\s*\n?\s*Empregador\s*\n?\s*([A-ZÁÉÍÓÚÂÊÎÔÛÀÈÌÒÙÃÕÇ][\w\s&\.\-/]+)',
        ctps_text
    )
    if ativo_match and reclamada_name:
        emp_ativo = ativo_match.group(2).strip().split('\n')[0].strip()
        recl_words = [w for w in reclamada_name.upper().split() if len(w) > 2 and w not in {'S.A.', 'S/A', 'SA', 'LTDA', 'LTDA.', 'ME', 'EPP', 'EIRELI'}]
        matches = sum(1 for w in recl_words if w in emp_ativo.upper())
        if matches >= min(2, len(recl_words)):
            result['data_admissao'] = normalize_date(ativo_match.group(1))
            result['data_demissao'] = ''  # Aberto = sem demissão
            return result

    # ── Depois: lista "Contratos de trabalho" (histórico) ──
    contratos_match = re.search(r'Contratos\s+de\s+trabalho\s*', ctps_text, re.IGNORECASE)
    if not contratos_match:
        after_header = ctps_text
    else:
        after_header = ctps_text[contratos_match.end():]

    # Parser de blocos de contrato: cada bloco começa com "DD/MM/YYYY - DD/MM/YYYY" ou "DD/MM/YYYY - Aberto"
    contrato_pat = re.compile(
        r'(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4}|[Aa]berto)',
        re.IGNORECASE
    )

    # Buscar contratos em TODO o ctps_text (não só after_header)
    # pois o contrato principal pode aparecer ANTES do header "Contratos de trabalho"
    contratos = []
    for m in contrato_pat.finditer(ctps_text):
        dt_adm = m.group(1)
        dt_dem_raw = m.group(2)
        dt_dem = '' if dt_dem_raw.lower() == 'aberto' else dt_dem_raw
        # Capturar o texto após este match até o próximo contrato (para buscar Empregador)
        start = m.end()
        next_m = contrato_pat.search(ctps_text, start)
        bloco = ctps_text[start:next_m.start()] if next_m else ctps_text[start:start+2000]
        # Extrair nome do empregador (aceita \n ou texto colado)
        emp_match = re.search(r'Empregador\s*\n?\s*([A-ZÁÉÍÓÚÂÊÎÔÛÀÈÌÒÙÃÕÇ][\w\s&\.\-/]+)', bloco)
        empregador = emp_match.group(1).strip() if emp_match else ''
        # Limpar: pegar só a primeira linha (nome da empresa)
        empregador = empregador.split('\n')[0].strip()
        # Extrair cargo/função do bloco de contrato
        cargo_match = re.search(
            r'(?:Cargo|Função|Ocupação)\s*\n?\s*'
            r'([A-ZÁÉÍÓÚÂÊÎÔÛÀÈÌÒÙÃÕÇ][\w\s\-/,\.]+?)(?=CBO|\d{4}-\d{2}|\n(?:Tipo|Salário|Relação|Fonte|Remuneração|Data)|$)',
            bloco, re.IGNORECASE)
        cargo = cargo_match.group(1).strip().split('\n')[0].strip() if cargo_match else ''
        # Pós-limpeza: remover "CBO" colado sem espaço (ex: "AUXILIAR DE OFF-SETCBO")
        if cargo:
            cargo = re.sub(r'CBO.*$', '', cargo, flags=re.IGNORECASE).strip()
        contratos.append({
            'admissao': normalize_date(dt_adm),
            'demissao': normalize_date(dt_dem) if dt_dem else '',
            'empregador': empregador,
            'cargo': cargo,
        })

    if not contratos:
        return result

    # Se temos o nome da reclamada, buscar o contrato com MELHOR score de match
    if reclamada_name:
        recl_norm = reclamada_name.upper().strip()
        recl_words = [w for w in recl_norm.split() if len(w) > 2 and w not in {'S.A.', 'S/A', 'SA', 'LTDA', 'LTDA.', 'ME', 'EPP', 'EIRELI'}]
        best_score = 0
        best_contrato = None
        for c in contratos:
            emp_norm = c['empregador'].upper()
            matches = sum(1 for w in recl_words if w in emp_norm)
            score = matches / max(len(recl_words), 1)
            if score > best_score and matches >= min(2, len(recl_words)):
                best_score = score
                best_contrato = c
        if best_contrato:
            result['data_admissao'] = best_contrato['admissao']
            result['data_demissao'] = best_contrato['demissao']
            if best_contrato.get('cargo'):
                result['ocupacao'] = best_contrato['cargo']
            return result

    # Fallback: usar o primeiro contrato (mais recente)
    result['data_admissao'] = contratos[0]['admissao']
    result['data_demissao'] = contratos[0]['demissao']
    if contratos[0].get('cargo'):
        result['ocupacao'] = contratos[0]['cargo']
    return result


def extract_employment(text, reclamada_name=''):
    r = {'ocupacao': '', 'data_admissao': '', 'data_demissao': '',
         'cargo2': '', 'data_mudanca_cargo2': '',
         'cargo3': '', 'data_mudanca_cargo3': ''}
    # RANGE ampliado para 150000: CTPS Digital e dados empregatícios podem aparecer
    # em páginas intermediárias do processo (além das primeiras 40k chars).
    RANGE = 150000
    txt = text[:RANGE]

    m = re.search(
        r'DADOS\s+Admiss[aã]o:\s+Término:\s+Fun[çc][aã]o:.*?(\d{2}[./]\d{2}[./]\d{4})\n(\d{2}[./]\d{2}[./]\d{4})\n([^\n]+)',
        txt, re.DOTALL | re.IGNORECASE)
    if m:
        r['data_admissao'] = normalize_date(m.group(1))
        r['data_demissao'] = normalize_date(m.group(2))
        func = clean(m.group(3))
        if not r['ocupacao'] and 3 <= len(func) <= 80:
            r['ocupacao'] = func

    if not r['data_admissao']:
        m = re.search(r'ATA\s+DE\s+ADMISS[AÃ]O\s+(\d{2}[./-]\d{2}[./-]\d{4})', txt, re.IGNORECASE)
        if m: r['data_admissao'] = normalize_date(m.group(1))
    if not r['data_demissao']:
        m = re.search(r'DATA\s+DE\s+DESLIGAMENTO\s+(\d{2}[./-]\d{2}[./-]\d{4})', txt, re.IGNORECASE)
        if m: r['data_demissao'] = normalize_date(m.group(1))

    if not r['data_admissao']:
        m = re.search(r'per[íi]odo de\s+(\d{2}[./]\d{2}[./]\d{4})\s+[aà]\s+(\d{2}[./]\d{2}[./]\d{4})', txt, re.IGNORECASE)
        if m:
            r['data_admissao'] = normalize_date(m.group(1))
            if not r['data_demissao']:
                r['data_demissao'] = normalize_date(m.group(2))

    if not r['data_admissao']:
        m = re.search(
            r'per[íi]odo\s+de\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})\s+(?:a|até)\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            txt, re.IGNORECASE)
        if m:
            d_adm = parse_dmy(m.group(1), m.group(2), m.group(3))
            d_dem = parse_dmy(m.group(4), m.group(5), m.group(6))
            if d_adm: r['data_admissao'] = d_adm
            if d_dem and not r['data_demissao']: r['data_demissao'] = d_dem

    if not r['data_admissao']:
        m = re.search(r'per[íi]odo\s+de\s+(\w+)/(\d{4})', txt, re.IGNORECASE)
        if m:
            d = parse_dmy('01', m.group(1), m.group(2))
            if d: r['data_admissao'] = d

    if not r['data_admissao']:
        for pat in [
            r'admitid\s*[ao][^.]{0,100}?(\d{2}[./]\d{2}[./]\d{4})',
            r'contratad[ao]\s+na\s+data\s+de\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'contratad[ao][^.]{0,100}?aos\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'contratad[ao][^.]{0,100}?em\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'ingressou[^.]{0,100}?(\d{2}[./]\d{2}[./]\d{4})',
            r'iniciou[^.]{0,100}?(\d{2}[./]\d{2}[./]\d{4})',
        ]:
            m = re.search(pat, txt, re.IGNORECASE | re.DOTALL)
            if m:
                r['data_admissao'] = normalize_date(m.group(1))
                break

    if not r['data_admissao']:
        for pat in [
            r'admitid\s*[ao][^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'contratad[ao][^.]{0,100}?aos\s+dias?\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'contratad[ao][^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'ingressou[^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'iniciou[^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
        ]:
            m = re.search(pat, txt, re.IGNORECASE | re.DOTALL)
            if m:
                d = parse_dmy(m.group(1), m.group(2), m.group(3))
                if d:
                    r['data_admissao'] = d
                    break

    # Padrões extras para data de admissão (menos comuns)
    if not r['data_admissao']:
        for pat in [
            # "a partir de DD/MM/YYYY" ou "desde DD/MM/YYYY"
            r'(?:a\s+partir\s+de|desde)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # "data de admissão: DD/MM/YYYY" ou "admissão: DD/MM/YYYY"
            r'(?:data\s+de\s+)?admiss[aã]o\s*:?\s*(\d{2}[./]\d{2}[./]\d{4})',
            # "contrato de trabalho de DD/MM/YYYY a DD/MM/YYYY"
            r'contrato\s+de\s+trabalho[^.]{0,40}?(?:de|em)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # "início do contrato: DD/MM/YYYY" ou "início em DD/MM/YYYY"
            r'in[ií]cio\s+(?:do\s+contrato|das?\s+atividades?)[^.]{0,30}?(\d{2}[./]\d{2}[./]\d{4})',
            r'in[ií]cio\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            # "trabalhou de DD/MM/YYYY a DD/MM/YYYY"
            r'trabalhou\s+(?:de|no\s+per[ií]odo\s+de)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # "vínculo de DD/MM/YYYY" ou "vínculo empregatício de DD/MM/YYYY"
            r'v[ií]nculo[^.]{0,40}?(?:de|desde|em)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # "empregado desde DD/MM/YYYY"
            r'empregad[ao]\s+desde\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Tabela CTPS: "Admissão DD/MM/YYYY" (sem os dois pontos)
            r'Admiss[aã]o\s+(\d{2}[./]\d{2}[./]\d{4})',
        ]:
            m = re.search(pat, txt, re.IGNORECASE | re.DOTALL)
            if m:
                r['data_admissao'] = normalize_date(m.group(1))
                break

    if not r['data_demissao']:
        for pat in [
            r'Em\s+(\d{2}[./]\d{2}[./]\d{4})[^.]{0,80}?rescindid',
            r'(?:pedindo|pedido\s+de)\s+(?:\w+\s+)?desligamento\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'(?:demitid|dispensad)[^.]{0,100}?(\d{2}[./]\d{2}[./]\d{4})',
            r'dispensa\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'dispensa\s+sem\s+justa\s+causa\s+na\s+data\s+de\s+(\d{2}[./]\d{2}[./]\d{4})',
            r'(\d{2}[./]\d{2}[./]\d{4})[^.]{0,50}?(?:demitid|dispensad)',
            r'data\s+de\s+(?:demiss[aã]o|sa[íi]da)[:\s]+(\d{2}[./]\d{2}[./]\d{4})',
            r'contrato\s+encerrado\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Formulário com campo + linhas pontilhadas + data:
            #     "Demissão: .. .......... .... 18/05/2024"
            # Tolera espaços, pontos e hífens entre "Demissão:" e a data.
            r'Demiss[ãa]o\s*:\s*[\s\.\-]+?(\d{2}[./]\d{2}[./]\d{4})',
            # Registro oficial: "Data de rescisão: DD/MM/YYYY" (TRCT/holerite)
            r'Data\s+de\s+rescis[ãa]o\s*:\s*(\d{2}[./]\d{2}[./]\d{4})',
            # Petição: "rescisão contratual ocorreu em DD/MM/YYYY" ou "...em..."
            r'rescis[ãa]o\s+contratual[^.]{0,100}?(?:em|ocorreu\s+em)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Pedido de demissão: "pedido de demissão em DD/MM/YYYY"
            r'pedido\s+de\s+demiss[ãa]o\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Registro contratual: "admissão: X, demissão: Y" (CTPS ou ficha de empregado)
            r'admiss[ãa]o\s*:\s*\d{2}[./]\d{2}[./]\d{4}\s*[,;]?\s*demiss[ãa]o\s*:\s*(\d{2}[./]\d{2}[./]\d{4})',
            # Padrão para "desligamento...realizado em DD/MM/YYYY" (comum em txt -layout
            # onde "desligamento" e a data ficam separados por quebras de linha + espaços)
            r'desligamento[^.]{0,150}?(\d{2}[./]\d{2}[./]\d{4})',
        ]:
            m = re.search(pat, txt, re.IGNORECASE | re.DOTALL)
            if m:
                r['data_demissao'] = normalize_date(m.group(1))
                break

    if not r['data_demissao']:
        for pat in [
            r'dispensa[^.]{0,120}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'(?:demitid|dispensad)[^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
            r'rescindid[ao][^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
        ]:
            m = re.search(pat, txt, re.IGNORECASE | re.DOTALL)
            if m:
                d = parse_dmy(m.group(1), m.group(2), m.group(3))
                if d:
                    r['data_demissao'] = d
                    break

    # ── Fallback: Data de Afastamento do Termo de Rescisão ────────────────────
    # Busca no texto COMPLETO (text), pois o TRCT fica além do RANGE de 40k
    if not r['data_demissao']:
        # Padrão TRCT: linha-cabeçalho com "Data de Afastamento", linha seguinte com 3 datas
        # (admissão, aviso prévio, afastamento)
        m = re.search(
            r'Data\s+de\s+Afastamento.*?\n'
            r'.*?(\d{2}[./]\d{2}[./]\d{4})\s+'
            r'(\d{2}[./]\d{2}[./]\d{4})\s+'
            r'(\d{2}[./]\d{2}[./]\d{4})',
            text, re.IGNORECASE | re.DOTALL
        )
        if m:
            r['data_demissao'] = normalize_date(m.group(3))
        else:
            # Fallback: apenas 2 datas na linha (aviso prévio + afastamento)
            m = re.search(
                r'Data\s+de\s+Afastamento.*?\n'
                r'.*?(\d{2}[./]\d{2}[./]\d{4})\s+'
                r'(\d{2}[./]\d{2}[./]\d{4})',
                text, re.IGNORECASE | re.DOTALL
            )
            if m:
                r['data_demissao'] = normalize_date(m.group(2))

    # ── Fallback TRCT eSocial (formato estruturado) ───────────────────────────
    # Busca no texto COMPLETO pois registros oficiais do eSocial/TRCT ficam em
    # anexos nas últimas páginas do PDF (>1M chars). Formato padrão:
    #     DATA DE ADMISSÃO
    #                    27/07/2019
    #     DATA DO DESLIGAMENTO
    #                    05/01/2024
    # Alta precisão: cabeçalhos oficiais com muito whitespace antes da data.
    if not r['data_admissao']:
        m = re.search(
            r'DATA\s+DE\s+ADMISS[AÃ]O[\s\S]{0,200}?(\d{2}[./]\d{2}[./]\d{4})',
            text, re.IGNORECASE
        )
        if m:
            r['data_admissao'] = normalize_date(m.group(1))
    if not r['data_demissao']:
        m = re.search(
            r'DATA\s+DO\s+DESLIGAMENTO[\s\S]{0,200}?(\d{2}[./]\d{2}[./]\d{4})',
            text, re.IGNORECASE
        )
        if m:
            r['data_demissao'] = normalize_date(m.group(1))

    # ── Fallback: patterns de alta precisão no full_text ──────────────────────
    # Processos grandes (>150k chars) podem ter contestação/fichas em páginas
    # finais, fora do RANGE. Patterns abaixo são suficientemente específicos
    # para rodar no text completo sem risco de falso positivo.
    if not r['data_demissao']:
        for pat in [
            # Registro oficial: "Data de rescisão: DD/MM/YYYY"
            r'Data\s+de\s+rescis[ãa]o\s*:\s*(\d{2}[./]\d{2}[./]\d{4})',
            # Petição: "rescisão contratual ocorreu em DD/MM/YYYY"
            r'rescis[ãa]o\s+contratual[^.]{0,80}?(?:em|ocorreu\s+em)\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Pedido de demissão: "pedido de demissão em DD/MM/YYYY"
            r'pedido\s+de\s+demiss[ãa]o\s+em\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Registro contratual: "admissão: X, demissão: Y"
            r'admiss[ãa]o\s*:\s*\d{2}[./]\d{2}[./]\d{4}\s*[,;]?\s*demiss[ãa]o\s*:\s*(\d{2}[./]\d{2}[./]\d{4})',
            # TRCT oficial: "DATA DEMISSAO DD/MM/YYYY" (sem dois-pontos, em
            # tabela de assinaturas). Requer contexto de "EMPREGADOR" ou
            # "COD.AFASTAMENTO" próximo para evitar falso positivo.
            r'(?:COD\.?\s*AFASTAMENTO|EMPREGADOR)[\s\S]{0,80}?DATA\s+DEMISS[AÃ]O\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Petição: "pediu demissão no dia DD/MM/YYYY"
            r'pediu\s+demiss[ãa]o\s+(?:no\s+dia\s+)?(\d{2}[./]\d{2}[./]\d{4})',
            # Tabela de prazos: "Demissão sem justa causa  DD/MM/YYYY"
            r'Demiss[ãa]o\s+sem\s+justa\s+causa\s+(\d{2}[./]\d{2}[./]\d{4})',
            # Parentêses: "Demissão (DD/MM/YYYY)" — comum em listagens
            r'Demiss[ãa]o\s*\(\s*(\d{2}[./]\d{2}[./]\d{4})\s*\)',
        ]:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                r['data_demissao'] = normalize_date(m.group(1))
                break

        # Tabela de ficha cadastral (formato colunar):
        #   "Dt.Op.FGTS       Dt. Demissao    Ven. Exper. ..."
        #   "21/08/2023       22/04/2025       04/10/2023 ..."
        # Captura a SEGUNDA data na linha após o header (FGTS, Demissao, ...).
        if not r['data_demissao']:
            m = re.search(
                r'Dt\.?\s*Op\.\s*FGTS[^\n]*?Dt\.?\s*Demiss[ãa]o[^\n]*?\n'
                r'[^\n]*?\d{2}[./]\d{2}[./]\d{4}\s+(\d{2}[./]\d{2}[./]\d{4})',
                text, re.IGNORECASE
            )
            if m:
                r['data_demissao'] = normalize_date(m.group(1))

    # ── Ocupação ───────────────────────────────────────────────────────────────
    BAD_FIRST = {'assim', 'sendo', 'para', 'pela', 'pelo', 'que', 'como', 'trabalho',
                 'normal', 'tal', 'durante', 'todo', 'toda', 'todos', 'cada', 'mais',
                 'este', 'esta', 'seu', 'sua', 'ser', 'por', 'ao', 'aos', 'com', 'nas',
                 'nos', 'dos', 'das', 'um', 'uma', 'os', 'as', 'e', 'da', 'do', 'na',
                 'no', 'casada', 'casado', 'solteiro', 'solteira', 'divorciado',
                 'divorciada', 'viúvo', 'viúva', 'separado', 'separada',
                 'aposentado', 'aposentada', 'brasileiro', 'brasileira',
                 'segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sabado', 'sábado',
                 'domingo', 'segunda-feira', 'horário', 'jornada'}

    # Palavras que indicam texto de holerite/financeiro/jurídico/técnico, NÃO cargo
    BAD_CARGO_WORDS = {
        # Financeiro/holerite
        'estouro', 'gratificação', 'vocês', 'emonias', 'outro',
        'salário', 'horas', 'extras', 'férias', 'fgts', 'rescisão',
        'aviso', 'prévio', 'indenização', 'multa', 'dano', 'moral',
        'honorários', 'custas', 'total', 'valor', 'mensal', 'mês',
        'pagamento', 'desconto', 'remuneração', 'vencimento',
        'reflexos', 'diferenças', 'adicional', 'comissão', 'base',
        # Jurídico/legal — termos que aparecem na petição mas não são cargos
        'damnum', 'ipsa', 'risco', 'organização', 'social', 'reforma',
        'trabalhista', 'elétrico', 'incontroverso', 'recurso', 'sentença',
        'artigo', 'parágrafo', 'inciso', 'alínea', 'decreto', 'portaria',
        'norma', 'regulamentadora', 'jurisprudência', 'súmula', 'acórdão',
        'periculosidade', 'insalubridade', 'indenizatório', 'compensatório',
        'jornada', 'intervalo', 'intrajornada', 'interjornada',
        'confiança', 'sistema', 'único', 'saúde', 'qualificação',
        'contrato', 'cláusula', 'convenção', 'coletiva', 'acordo',
        'sindicato', 'categoria', 'profissional', 'dissídio',
        'pesquisa', 'ensino', 'aprendizagem', 'capacitação',
        # Termos jurídicos/textuais que não são cargos
        'proêmio', 'preliminarmente', 'inicialmente', 'oportunamente',
        'presidente', 'diretor', 'sócio', 'administrador',
        'gerência', 'diretoria', 'conselho', 'assembleia',
    }

    # Mapa de correções OCR comuns em cargos trabalhistas
    _OCR_FIXES = {
        'Srviços': 'Serviços', 'Servicos': 'Serviços', 'Srviço': 'Serviço',
        'Eletrecista': 'Eletricista', 'Eletricsta': 'Eletricista',
        'Operdor': 'Operador', 'Operadro': 'Operador',
        'Ajudnte': 'Ajudante', 'Auxliar': 'Auxiliar', 'Auxiiar': 'Auxiliar',
        'Montdor': 'Montador', 'Solddor': 'Soldador',
        'Almoxrife': 'Almoxarife', 'Almoxaife': 'Almoxarife',
        'Confernte': 'Conferente', 'Motorsta': 'Motorista',
        'Gerais': 'Gerais', 'Gerias': 'Gerais',
        'Manutençao': 'Manutenção', 'Manutencao': 'Manutenção',
        'Producao': 'Produção', 'Produçao': 'Produção',
        'Limpza': 'Limpeza', 'Seguranca': 'Segurança',
    }

    def clean_occ(s):
        s = re.sub(r'\s+', ' ', s or '').strip()
        # Remover aspas residuais (curly e retas)
        s = s.strip('"\u201c\u201d\'')
        s = re.sub(r'\.\s+[A-ZÁÉÍÓÚÂÊÎÔÛÀÈÌÒÙÃÕÇ].*', '', s)
        s = s.rstrip('. ')
        if not s:
            return s
        # OCR fix: colapsar espaço indevido entre maiúscula e minúscula
        # "A uxiliar" → "Auxiliar", "O perador" → "Operador"
        s = re.sub(r'([A-ZÀ-Ú])\s([a-zà-ú])', r'\1\2', s)
        # OCR fix: aplicar dicionário de correções
        for errado, certo in _OCR_FIXES.items():
            if errado in s:
                s = s.replace(errado, certo)
        # Normalizar capitalização (Title Case)
        s = s.title()
        # Corrigir artigos/preposições que Title Case capitaliza indevidamente
        for prep in ['De', 'Do', 'Da', 'Dos', 'Das', 'E', 'Em', 'Para', 'Com']:
            s = s.replace(f' {prep} ', f' {prep.lower()} ')
        return s

    def valid_occ(occ):
        occ = clean_occ(occ)
        if not (4 <= len(occ) <= 80): return False  # 4 chars min: rejeitar truncados ("Aux", "Op")
        words = occ.lower().split()
        if not words or len(words) > 7: return False
        if words[0] in BAD_FIRST: return False
        if re.search(r'\d{2}/\d{2}', occ): return False
        # Rejeitar se qualquer palavra é de holerite/financeiro/jurídico
        if any(w in BAD_CARGO_WORDS for w in words): return False
        return True

    txt_n     = re.sub(r'(?<!\n)\n(?!\n)', ' ', txt[:RANGE])
    # Para cargo 2/3 expandir o scan além do RANGE, mas limitar a 150k para
    # evitar processar textos de PPP/Contestação muito grandes (~1.7 MB).
    # A petição tem tipicamente 40-50k; 150k dá margem para processos grandes.
    txt_n_full = re.sub(r'(?<!\n)\n(?!\n)', ' ', text[:150_000])

    occ_patterns = [
        # como "X" — exigir contexto de emprego: admitid/contratad/exerc/trabalh antes
        (r'(?:admitid\s*[ao]|contratad[ao]|exerc\w+|trabalh\w+)[^.]{0,80}?como\s*["\u201C\u201c]([^"\u201D\u201d]{3,60}?)["\u201D\u201d]', txt_n),
        (r'admitid\s*[ao][^.]{0,100}?fun[çc][aã]o\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'contratad[ao][^.]{0,100}?fun[çc][aã]o\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'contratad[ao][^.]{0,50}?cargo\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'para\s+exercer\s+(?:a\s+)?fun[çc][aã]o\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'fun[çc][aã]o\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'exerceu[^.]{0,50}?fun[çc][aã]o[^.]{0,30}?de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        # Fallback: "exerceu a função de X." — termina em ponto (comum quando a frase
        # acaba antes de vírgula, ex.: "exerceu a função de MECÂNICO DE MANUTENÇÃO.")
        (r'(?:exerceu|exerce|exercia)\s+(?:a\s+)?fun[çc][aã]o\s+de\s+([^,;.(\n]{3,80}?)\.', txt_n),
        (r'cargo\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'\batividades?\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
        (r'(?:brasileiro|brasileira)[^,]{0,20},\s*(?:casad[ao]|soltei[ro]|solteira|divorci[ao]|viúv[ao]|separad[ao]|casada)[^,]{0,20},\s*([^,\n]{3,60}?)(?:[,\n]|nascid)', txt_n),
    ]

    if not r['ocupacao']:
        for pat, search_txt in occ_patterns:
            m = re.search(pat, search_txt, re.IGNORECASE)
            if m:
                occ = clean_occ(m.group(1))
                if valid_occ(occ):
                    r['ocupacao'] = occ
                    break

    if not r['ocupacao']:
        func_matches = re.findall(
            r'De\s+\d{2}[./]\d{2}[./]\d{4}\s+a\s+\d{2}[./]\d{2}[./]\d{4}\s+[–-]+\s+([^\n]+)',
            txt, re.IGNORECASE)
        if func_matches:
            occ = clean_occ(func_matches[-1])
            if valid_occ(occ):
                r['ocupacao'] = occ

    # Fallback extra: padrões menos comuns no texto completo
    if not r['ocupacao']:
        extra_cargo_patterns = [
            # "profissão: X" ou "profissão X"
            (r'profiss[aã]o\s*:?\s+([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "ocupação: X"
            (r'ocupa[çc][aã]o\s*:\s*([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "trabalhava como X"
            (r'trabalhava\s+como\s+([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "atuava como X" ou "atua como X"
            (r'atua(?:va|ndo)?\s+como\s+([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "na função de X" (sem contexto de admissão)
            (r'na\s+fun[çc][aã]o\s+de\s+([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "exercendo a atividade de X"
            (r'exercendo\s+(?:a\s+)?(?:atividade|fun[çc][aã]o)\s+de\s+([^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
            # "CBO: XXXX - Descrição" (código brasileiro de ocupações)
            (r'CBO\s*:?\s*\d{4,6}\s*[-–]\s*([A-ZÀ-Úa-zà-ú][^,;\n]{3,60}?)(?=[,;\n.])', txt_n),
        ]
        for pat, search_txt in extra_cargo_patterns:
            m = re.search(pat, search_txt, re.IGNORECASE)
            if m:
                occ = clean_occ(m.group(1))
                if valid_occ(occ):
                    r['ocupacao'] = occ
                    break

    # ── Cargo 2 e Cargo 3 (mudanças de cargo durante o contrato) ───────────────
    # Padrões que indicam promoção/mudança de função com data explícita.
    # Ex.: "foi promovida ao cargo de GERENTE em 01/09/2023"
    #      "promovido a Conferente em 01/02/2023"
    #      "passou a exercer a função de Líder a partir de 15/03/2024"
    #      "em 01/04/2024 para a função de Conferente"
    cargo_change_patterns = [
        r'(?:promovid[ao]|nomeado|nomeada)\s+(?:a[ao]?\s+)?(?:cargo\s+de\s+|fun[çc][aã]o\s+de\s+)?'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'[,\s]+(?:em|a\s+partir\s+de|desde)\s+(\d{2}[./]\d{2}[./]\d{4})',

        r'(?:promovid[ao]|nomeado|nomeada)\s+(?:a[ao]?\s+)?(?:cargo\s+de\s+|fun[çc][aã]o\s+de\s+)?'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'[,\s]+em\s+(\d{2}/\d{2}/\d{4})',

        r'pass(?:ou|ando)\s+a\s+(?:exercer|ocupar|atuar\s+como|trabalhar\s+como)\s+'
        r'(?:a\s+)?(?:fun[çc][aã]o|cargo)?\s*(?:de\s+)?'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'[,\s]+(?:em|a\s+partir\s+de|desde)\s+(\d{2}[./]\d{2}[./]\d{4})',

        r'pass(?:ou|ando)\s+a\s+(?:exercer|ocupar)\s+'
        r'(?:a\s+)?(?:fun[çc][aã]o|cargo)?\s*(?:de\s+)?'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'[\s,]+em\s+(\d{2}/\d{2}/\d{4})',

        # "em DATE ... foi promovido ao cargo de CARGO"
        r'em\s+(\d{2}[./]\d{2}[./]\d{4})[,\s]+(?:foi\s+)?(?:promovid[ao]|transferid[ao])\s+'
        r'(?:a[ao]?\s+)?(?:cargo|fun[çc][aã]o)\s+de\s+'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)(?=[,.\n(])',

        # "em DATE ... foi promovido a CARGO" (sem "cargo de" / "função de")
        r'em\s+(\d{2}[./]\d{2}[./]\d{4})\s+[^.]{0,80}?(?:foi\s+)?(?:promovid[ao]|transferid[ao])'
        r'\s+a[ao]?\s+([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'(?=\s*[,.\n(]|\s+(?-i:[a-záéíóúâêîôûãõç]))',

        # "em DATE ... passou a exercer a função de CARGO"
        r'em\s+(\d{2}[./]\d{2}[./]\d{4})\s+[^.]{0,80}?pass(?:ou|ando)\s+a\s+'
        r'(?:exercer|ocupar|atuar\s+como|trabalhar\s+como)\s+'
        r'(?:a\s+)?(?:fun[çc][aã]o|cargo)?\s*(?:de\s+)?'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)'
        r'(?=\s*[,.\n(]|\s+(?-i:[a-záéíóúâêîôûãõç]))',

        r'(?:para|ao)\s+cargo\s+de\s+'
        r'["\u201c]?([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ][A-Za-záéíóúâêîôûãõç\s\-/]{2,50}?)["\u201d]?'
        r'\s+(?:em|a\s+partir\s+de)\s+(\d{2}[./]\d{2}[./]\d{4})',
    ]

    cargo_changes = []  # lista de (cargo, data) ordenada
    seen_dates = set()

    for pat in cargo_change_patterns:
        for m in re.finditer(pat, txt_n_full, re.IGNORECASE):
            groups = m.groups()
            # Padrão com data antes do cargo (grupo invertido)
            if re.match(r'\d{2}[./]\d{2}[./]\d{4}', groups[0]):
                data_raw, cargo_raw = groups[0], groups[1]
            else:
                cargo_raw, data_raw = groups[0], groups[1]

            cargo_val = clean_occ(cargo_raw)
            data_val  = normalize_date(data_raw)

            # Validar cargo e data; evitar capturar o cargo de admissão ou demissão
            if (valid_occ(cargo_val) and data_val
                    and data_val != r.get('data_admissao')
                    and data_val != r.get('data_demissao')
                    and data_val not in seen_dates):
                cargo_changes.append((cargo_val, data_val))
                seen_dates.add(data_val)

    # Ordenar por data e preencher cargo2/cargo3
    cargo_changes.sort(key=lambda x: x[1])
    if cargo_changes:
        r['cargo2']             = cargo_changes[0][0]
        r['data_mudanca_cargo2'] = cargo_changes[0][1]
    if len(cargo_changes) > 1:
        r['cargo3']             = cargo_changes[1][0]
        r['data_mudanca_cargo3'] = cargo_changes[1][1]

    return r
