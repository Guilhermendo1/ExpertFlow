from __future__ import annotations

import re

from extrator.extractors._helpers import clean


def extract_advogados(capa_text, peticao_text='', ata_text=''):
    """Extrai advogados do reclamante e da reclamada.

    Fontes (em ordem de prioridade):
      1. CAPA PJe: 'ADVOGADO: NOME' seguido de 'RECLAMANTE' ou 'RECLAMADO'
      2. Petição inicial: 'NOME, advogado(a)... OAB/XX nº NNN'
      3. ATA: 'Pelo reclamante/reclamada, Dr. NOME (OAB...)'

    Returns:
        list of dicts: [{'nome', 'oab', 'parte', 'fonte'}]
    """
    advogados = []
    _seen = set()

    def _add(nome, oab='', parte='', fonte='', email='', telefone='', escritorio=''):
        nome = re.sub(r'\s+', ' ', nome).strip()
        # Limpar prefixos
        nome = re.sub(r'^(?:Dr[ao]?\.?\s*)', '', nome, flags=re.IGNORECASE).strip()
        if len(nome) < 4 or nome.lower() in _seen:
            # Se já existe, atualizar campos que estavam vazios
            for adv in advogados:
                if adv['nome'].lower() == nome.lower():
                    if oab and not adv.get('oab'):
                        adv['oab'] = oab.strip()
                    if email and not adv.get('email'):
                        adv['email'] = email
                    if telefone and not adv.get('telefone'):
                        adv['telefone'] = telefone
                    if escritorio and not adv.get('escritorio'):
                        adv['escritorio'] = escritorio
                    if parte and not adv.get('parte'):
                        adv['parte'] = parte
            return
        # Rejeitar nomes inválidos
        if any(x in nome.lower() for x in [
            'juiz', 'perito', 'presente', 'ausente', 'comparec',
            'excelent', 'merití', 'custos', 'pagina_capa',
            'não ', 'propiciav', 'reclamant', 'processo',
            'preliminar', 'requer', 'impugn', 'protest',
        ]):
            return
        # Normalizar nome para Title Case
        nome_norm = nome.title()
        for prep in ['De', 'Do', 'Da', 'Dos', 'Das', 'E', 'Em']:
            nome_norm = nome_norm.replace(f' {prep} ', f' {prep.lower()} ')
        _seen.add(nome.lower())
        advogados.append({
            'nome': nome_norm,
            'oab': oab.strip() if oab else '',
            'parte': parte,
            'fonte': fonte,
            'email': email or '',
            'telefone': telefone or '',
            'escritorio': escritorio or '',
        })

    # ── 1. CAPA PJe: 'ADVOGADO: NOME\nTIPO' ──
    if capa_text:
        # Formato PJe: ADVOGADO: NOME\nTIPO (RECLAMANTE, RECLAMADO, etc.)
        # O TIPO na linha seguinte indica de qual parte é o advogado.
        for m in re.finditer(
                r'ADVOGADO\s*:\s*([^\n]{3,60})',
                capa_text):
            nome = m.group(1).strip()
            # Verificar a próxima linha para determinar a parte
            after = capa_text[m.end():m.end()+100].strip()
            first_line = after.split('\n')[0].strip().upper() if after else ''

            parte = ''
            if first_line in ('RECLAMANTE', 'AUTOR'):
                parte = 'reclamante'
            elif first_line in ('RECLAMADO', 'RÉU', 'RECLAMADA'):
                parte = 'reclamada'

            # Limpar nome: remover TIPO que pode ter grudado
            nome = re.sub(r'\s*(RECLAMANTE|RECLAMADO|RÉU|AUTOR|ADVOGADO|PERITO|TERCEIRO\s+INTERESSADO)\s*$', '', nome, flags=re.IGNORECASE).strip()

            _add(nome, parte=parte, fonte='capa')

    # ── 2. Petição inicial: NOME + OAB + email + telefone + escritório ──
    if peticao_text:
        pet = peticao_text[:30000]

        def _extract_contact(block):
            """Extrai email, telefone e escritório de um bloco de texto."""
            email = telefone = escritorio = ''
            em = re.search(r'([\w.+-]+@[\w.-]+\.\w{2,})', block)
            if em:
                email = em.group(1)
            tm = re.search(
                r'(?:[Ff]one|[Tt]el(?:efone)?|[Cc]el(?:ular)?)[:\s.]*'
                r'(\(?\d{2}\)?\s*\d{4,5}[-.\s]?\d{4})', block)
            if not tm:
                tm = re.search(r'(\(\d{2}\)\s*\d{4,5}[-.\s]?\d{4})', block)
            if tm:
                telefone = tm.group(1).strip()
            esc = re.search(
                r'(?:escrit[óo]rio|endere[çc]o)\s+'
                r'(?:profissional\s+)?(?:estabelecido\s+)?'
                r'(?:na\s+|situado\s+(?:na\s+)?|em\s+)?'
                r'([^,\n]{10,80})', block, re.I)
            if esc:
                escritorio = esc.group(1).strip()
            return email, telefone, escritorio

        # 'NOME, advogado(a)... OAB/XX nº NNN'
        for m in re.finditer(
                r'([A-ZÀ-Ú][A-ZÀ-Ú\s.]{5,60}?),?\s*(?:advogad[oa]|inscrit[oa])'
                r'.*?OAB[/\s]*(\w{2})\s*(?:sob\s*)?(?:n[ºo°.]?\s*)?(\d[\d.]+)',
                pet):
            nome = m.group(1).strip()
            oab = f'OAB/{m.group(2)} {m.group(3)}'
            block = pet[max(0, m.start()-300):min(len(pet), m.end()+800)]
            email, telefone, escritorio = _extract_contact(block)
            _add(nome, oab=oab, parte='reclamante', fonte='petição',
                 email=email, telefone=telefone, escritorio=escritorio)

        # 'NOME - OAB/XX NNN'
        for m in re.finditer(
                r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{5,50}?)\s*[-–,]\s*OAB[/\s]*(\w{2})\s*'
                r'(?:n[ºo°.]?\s*)?(\d[\d.]+)',
                pet):
            nome = m.group(1).strip()
            oab = f'OAB/{m.group(2)} {m.group(3)}'
            block = pet[max(0, m.start()-300):min(len(pet), m.end()+800)]
            email, telefone, escritorio = _extract_contact(block)
            _add(nome, oab=oab, parte='reclamante', fonte='petição',
                 email=email, telefone=telefone, escritorio=escritorio)

    # ── 3. ATA de audiência ──
    if ata_text:
        for pat, parte in [
            (r'[Pp]elo\s+[Rr]eclamante\s*[,:]\s*(?:advogad[oa]\s+)?(?:Dr[ao]?\.?\s*)?'
             r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50}?)(?:\s*[-–(,]\s*OAB[/\s]*(\w{2})\s*'
             r'(?:n[ºo°.]?\s*)?(\d[\d.]+))?(?:\s*[.,;\n)])', 'reclamante'),
            (r'[Pp]ela\s+[Rr]eclamada\s*[,:]\s*(?:advogad[oa]\s+)?(?:Dr[ao]?\.?\s*)?'
             r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50}?)(?:\s*[-–(,]\s*OAB[/\s]*(\w{2})\s*'
             r'(?:n[ºo°.]?\s*)?(\d[\d.]+))?(?:\s*[.,;\n)])', 'reclamada'),
        ]:
            for m in re.finditer(pat, ata_text):
                nome = m.group(1).strip()
                oab = ''
                if m.lastindex >= 3 and m.group(2) and m.group(3):
                    oab = f'OAB/{m.group(2)} {m.group(3)}'
                _add(nome, oab=oab, parte=parte, fonte='ata')

    # ── 4. Buscar telefones em blocos genéricos da petição/ATA ──
    # Padrões como "TELEFONE DA 1ª RECLAMADA: (11) 3812-5511"
    for src in [peticao_text or '', ata_text or '']:
        if not src:
            continue
        for m in re.finditer(
                r'TELEFONE\s+D[OA]\s+(?:1[ªº]?\s+)?RECLAMAD[AO]\s*:\s*'
                r'([\d()\s./-]{8,30}(?:\s*/\s*[\d()\s./-]{8,30})?)',
                src, re.IGNORECASE):
            tel = m.group(1).strip()
            # Associar ao advogado da reclamada
            for adv in advogados:
                if adv.get('parte') == 'reclamada' and not adv.get('telefone'):
                    adv['telefone'] = tel
                    break
        for m in re.finditer(
                r'TELEFONE\s+D[OA]\s+(?:ESCRIT[ÓO]RIO|PATRONO)\s*:\s*'
                r'([\d()\s./-]{8,30})',
                src, re.IGNORECASE):
            tel = m.group(1).strip()
            for adv in advogados:
                if adv.get('parte') == 'reclamante' and not adv.get('telefone'):
                    adv['telefone'] = tel
                    break

    return advogados


def extract_assistentes_tecnicos(ata_text='', full_text=''):
    """Extrai assistentes técnicos do processo com dados de contato.

    Fontes:
      1. 'Sr./Eng./Dr. NOME – Assistente Técnico do Reclamante/Reclamada'
      2. 'Assistente Técnico da Reclamada: Sr. NOME'
      3. 'indica como seu assistente técnico, o NOME'
      4. 'acompanhar do Assistente Técnico da Recda., Engº NOME'

    Returns:
        list of dicts: [{'nome', 'parte', 'email', 'especialidade', 'fonte'}]
    """
    assistentes = []
    _seen = set()

    def _add(nome, parte='', fonte='', ctx=''):
        nome = re.sub(r'\s+', ' ', nome).strip()
        # Limpar prefixos
        nome = re.sub(r'^(?:Sr[ao]?\.?\s*|Eng[ºo°]?\s*|Dr[ao]?\.?\s*)', '', nome, flags=re.IGNORECASE).strip()
        # Limpar sufixos
        nome = re.sub(r'\s*[-–,.]$', '', nome).strip()
        if len(nome) < 4 or nome.lower() in _seen:
            return
        if any(x in nome.lower() for x in [
            'juiz', 'perito nomeado', 'presente', 'ausente', 'indica',
            'qualidade', 'preditiva', 'inspeção', 'auditoria',
            'manifestação', 'apresentação', 'quesitos', 'fls.',
            'laudo', 'parecer', 'documento', 'anexo', 'calçado',
            'assinado', 'eletronicamente', 'dezembro', 'exposiçã',
            'função', 'gerente', 'crea', 'docusign', 'envelope',
            'engenheiro de segurança', 'engenheiro sanitário',
        ]):
            return
        if len(nome.split()) < 2:
            return

        # Normalizar Title Case
        nome_norm = nome.title()
        for prep in ['De', 'Do', 'Da', 'Dos', 'Das', 'E', 'Em']:
            nome_norm = nome_norm.replace(f' {prep} ', f' {prep.lower()} ')

        # Extrair email e especialidade do contexto
        email = ''
        especialidade = ''
        if ctx:
            em = re.search(r'([\w.+-]+@[\w.-]+\.\w{2,})', ctx)
            if em:
                email = em.group(1)
            # CREA como especialidade
            crea = re.search(r'CREA[/\s]*(\w{2})\s*(?:n[ºo°.]?\s*)?(\d[\d./-]+)', ctx)
            if crea:
                especialidade = f'CREA/{crea.group(1)} {crea.group(2)}'
            # Título profissional
            esp = re.search(r'(Engenheiro\s+(?:Mecânico|Civil|Sanitário|de\s+Segurança)[^,;.]{0,30})', ctx, re.I)
            if esp and not especialidade:
                especialidade = esp.group(1).strip()
            esp2 = re.search(r'(Enfermeiro|Médico|Fisioterapeuta|Técnico\s+de\s+Segurança)', ctx, re.I)
            if esp2 and not especialidade:
                especialidade = esp2.group(1).strip()

        _seen.add(nome.lower())
        assistentes.append({
            'nome': nome_norm,
            'parte': parte,
            'email': email,
            'especialidade': especialidade,
            'fonte': fonte,
        })

    # Buscar em mais texto: processos grandes (10MB+) têm assistentes além dos 80K iniciais
    search_text = (ata_text or '') + '\n' + (full_text[:600000] if full_text else '')

    # Pattern 1: 'Sr./Eng./Dr. NOME – Assistente Técnico'
    for m in re.finditer(
            r'(?:Sr[ao]?\.?\s+|Eng[ºo°]?\s+|Dr[ao]?\.?\s+)'
            r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50}?)'
            r'(?:\s*[-–]\s*|\s*,\s*)'
            r'[Aa]ssistente\s+[Tt][eé]cnic[oa]'
            r'(?:\s+(?:d[oa]\s+)?(Reclamante|Reclamada|1[ªa]\s+Recda|2[ªa]\s+Recda))?',
            search_text):
        parte_raw = (m.group(2) or '').lower()
        parte = 'reclamante' if 'reclamante' in parte_raw else 'reclamada' if parte_raw else ''
        ctx = search_text[m.start():min(len(search_text), m.end()+300)]
        _add(m.group(1), parte=parte, fonte='ata', ctx=ctx)

    # Pattern 2: 'Assistente Técnico da Reclamada/Reclamante, Sr. NOME'
    for m in re.finditer(
            r'[Aa]ssistente\s+[Tt][eé]cnic[oa]\s+(?:d[oa]\s+)?'
            r'(?:(\d[ªa]\s+)?(?:Recda|Reclamada|Reclamante))\s*[,:]\s*'
            r'(?:Sr[ao]?\.?\s+|Eng[ºo°]?\s+|Dr[ao]?\.?\s+)?'
            r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50})',
            search_text):
        nome = m.group(2)
        parte_match = search_text[m.start():m.end()].lower()
        parte = 'reclamante' if 'reclamante' in parte_match else 'reclamada'
        ctx = search_text[m.start():min(len(search_text), m.end()+300)]
        _add(nome, parte=parte, fonte='ata', ctx=ctx)

    # Pattern 3: 'indica como seu assistente técnico, o NOME'
    for m in re.finditer(
            r'indica[r]?\s+(?:como\s+)?(?:seu\s+)?[Aa]ssistente\s+[Tt][eé]cnic[oa]\s*[,:]\s*'
            r'(?:o\s+)?(?:Sr[ao]?\.?\s+|Eng[ºo°]?\s+)?'
            r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50})',
            search_text):
        ctx = search_text[m.start():min(len(search_text), m.end()+400)]
        _add(m.group(1), parte='reclamada', fonte='ata', ctx=ctx)

    # Pattern 4: 'acompanhar do Assistente Técnico da Recda., Engº NOME'
    for m in re.finditer(
            r'[Aa]ssistente\s+[Tt][eé]cnic[oa]\s+(?:d[oa]\s+)?'
            r'(?:\d[ªa]\s+)?(?:Recda|Reclamada|Reclamante)\s*[.,]\s*'
            r'(?:Eng[ºo°]?\s+|Sr[ao]?\.?\s+|Dr[ao]?\.?\s+)?'
            r'([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,50})',
            search_text):
        parte_match = search_text[m.start():m.end()].lower()
        parte = 'reclamante' if 'reclamante' in parte_match else 'reclamada'
        ctx = search_text[m.start():min(len(search_text), m.end()+300)]
        _add(m.group(1), parte=parte, fonte='ata', ctx=ctx)

    # Pattern 5: '• NOME, Assistente Técnico da Reclamante/Reclamada' (formato laudo/ATA com bullet)
    for m in re.finditer(
            r'[•·]\s+([A-ZÀ-Ú][A-Za-zÀ-ú\s.]{3,60}?),\s*'
            r'[Aa]ssistente\s+[Tt][eé]cnic[oa]\s+(?:d[oa]\s+)?'
            r'(\d[ªa]\s+)?(Reclamante|Reclamada)',
            search_text):
        nome = m.group(1).strip()
        parte_raw = m.group(3).lower()
        parte = 'reclamante' if 'reclamante' in parte_raw else 'reclamada'
        ctx = search_text[m.start():min(len(search_text), m.end()+300)]
        _add(nome, parte=parte, fonte='laudo', ctx=ctx)

    return assistentes


def extract_peritos_nomeados(ata_text, full_text=''):
    """Extrai peritos nomeados e seus respectivos tipos de perícia.

    Padrão TRT2/PJe:
      "Para apuração da INSALUBRIDADE arguida, fica nomeada perita do Juízo NOME, email"
      "Para apuração da PERICULOSIDADE arguida, fica nomeada perita do Juízo NOME, email"
      "Para apuração da DOENÇA PROFISSIONAL arguida, fica nomeado perito do Juízo NOME, email"

    Também extrai peritos listados na CAPA do processo (PERITO: NOME).

    Retorna lista de dicts:
      [{'nome': 'ANNA PAULA ...', 'tipo': 'INSALUBRIDADE', 'email': '...'},
       {'nome': 'STEPHANIA ...', 'tipo': 'DOENÇA PROFISSIONAL', 'email': '...'}]
    """
    peritos = []
    seen_names = set()

    # ── Padrão 1: "Para apuração da TIPO arguida, fica nomead[oa] perit[oa] do Juízo NOME"
    _RE_NOMEACAO = re.compile(
        r'Para\s+apura[çc][ãa]o\s+d[aeo]\s+'
        r'(INSALUBRIDADE|PERICULOSIDADE|DOEN[ÇC]A\s+(?:PROFISSIONAL|OCUPACIONAL))'
        r'\s+arguida\s*,\s*fica\s+nomead[oa]\s+perit[oa]\s+do\s+Ju[ií]zo\s+'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ][A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ\s]+?)'
        r'\s*,\s*([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})',
        re.IGNORECASE
    )

    for src in [ata_text, full_text]:
        if not src:
            continue
        for m in _RE_NOMEACAO.finditer(src):
            tipo_raw = m.group(1).strip().upper()
            nome = re.sub(r'\s+', ' ', m.group(2)).strip()
            email = m.group(3).strip()
            # Normalizar tipo
            if 'INSALUBRIDADE' in tipo_raw:
                tipo = 'INSALUBRIDADE'
            elif 'PERICULOSIDADE' in tipo_raw:
                tipo = 'PERICULOSIDADE'
            elif 'DOEN' in tipo_raw:
                tipo = 'DOENÇA PROFISSIONAL'
            else:
                tipo = tipo_raw

            nome_key = nome.upper()
            if nome_key not in seen_names:
                seen_names.add(nome_key)
                peritos.append({'nome': nome, 'tipo': tipo, 'email': email})

    # ── Padrão 2: "Nomeio o(a) Sr(a). Perito(a) NOME" (tipo inferido pelo contexto)
    # Contexto anterior pode conter:
    #   "Tendo em vista o pedido de adicional de INSALUBRIDADE" → Insalubridade
    #   "Tendo em vista alegação de DOENÇA OCUPACIONAL" → Doença Profissional
    #   "Tendo em vista o pedido de adicional de PERICULOSIDADE" → Periculosidade
    _RE_NOMEIO = re.compile(
        r'Nomeio\s+o\(?a?\)?\s*\.?\s*(?:Sr\(?a?\)?\s*\.?\s*)?Perit[oa]\(?a?\)?\s+'
        r'([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ][A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇÀÜ\s]+?)(?:\s*,|\s*\n)',
        re.IGNORECASE
    )
    _RE_TIPO_CONTEXTO = re.compile(
        r'(INSALUBRIDADE|PERICULOSIDADE|DOEN[ÇC]A\s+(?:OCUPACIONAL|PROFISSIONAL)'
        r'|ACIDENTE\s+DE\s+TRABALHO|per[ií]cia\s+m[eé]dica)',
        re.IGNORECASE
    )
    for src in [ata_text, full_text]:
        if not src:
            continue
        for m in _RE_NOMEIO.finditer(src):
            nome = re.sub(r'\s+', ' ', m.group(1)).strip()
            nome_key = nome.upper()
            if nome_key not in seen_names:
                # Inferir tipo pelo contexto anterior (até 2000 chars antes)
                ctx = src[max(0, m.start() - 2000): m.start()]
                tipo_inferido = ''
                # Buscar a última menção de tipo no contexto
                tipos_ctx = list(_RE_TIPO_CONTEXTO.finditer(ctx))
                if tipos_ctx:
                    last_tipo = tipos_ctx[-1].group(1).upper()
                    if 'INSALUBRIDADE' in last_tipo:
                        tipo_inferido = 'INSALUBRIDADE'
                    elif 'PERICULOSIDADE' in last_tipo:
                        tipo_inferido = 'PERICULOSIDADE'
                    elif 'DOEN' in last_tipo or 'ACIDENTE' in last_tipo or 'MÉDICA' in last_tipo.upper() or 'MEDICA' in last_tipo:
                        tipo_inferido = 'DOENÇA PROFISSIONAL'
                # Buscar email na mesma linha/próximas linhas
                email_search = src[m.end(): m.end() + 200]
                email_match = re.search(r'([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})', email_search)
                email = email_match.group(1) if email_match else ''
                seen_names.add(nome_key)
                peritos.append({'nome': nome, 'tipo': tipo_inferido, 'email': email})

    return peritos


def extract_cover_peritos(text):
    """Extrai lista de peritos da CAPA do processo (campo PERITO:).

    Retorna lista de nomes: ['ANNA PAULA MARSIGLIA DE OLIVEIRA', 'LUIZ CARLOS ...']
    """
    return [clean(m.group(1)) for m in re.finditer(r'PERITO:\s*(.+)', text)
            if clean(m.group(1))]


def match_perito(perito_name, peritos_list):
    """Verifica se o perito logado está na lista de peritos nomeados.

    Usa match parcial: pelo menos 2 palavras significativas (>2 chars) devem
    coincidir. Retorna o dict do perito correspondente ou None.
    """
    if not perito_name or not peritos_list:
        return None
    perito_words = [w for w in perito_name.upper().split() if len(w) > 2]
    if not perito_words:
        return None
    for p in peritos_list:
        p_upper = p['nome'].upper()
        matches = sum(1 for w in perito_words if w in p_upper)
        if matches >= min(2, len(perito_words)):
            return p
    return None


def match_perito_in_cover(perito_name, cover_peritos):
    """Verifica se o perito logado aparece na lista de peritos da capa.

    Retorna True/False.
    """
    if not perito_name or not cover_peritos:
        return False
    perito_words = [w for w in perito_name.upper().split() if len(w) > 2]
    if not perito_words:
        return False
    for cp in cover_peritos:
        cp_upper = cp.upper()
        matches = sum(1 for w in perito_words if w in cp_upper)
        if matches >= min(2, len(perito_words)):
            return True
    return False
