from __future__ import annotations

import logging
import re

try:
    from config import get_logger
    log = get_logger("extractor")
except ImportError:
    log = logging.getLogger("smartflow.extractor")


def _extract_quesitos_peticao_inline(full_text: str, parte: str = 'reclamante') -> str:
    """Fallback: extrai quesitos embutidos na petição inicial com numeração romana.

    Usado quando quesitos_v2 retorna vazio para uma parte. Alguns advogados
    colocam os quesitos diretamente na petição inicial (em numeração romana:
    i), ii), iii)...), em vez de enviar doc separado de "Apresentação de Quesitos".

    Args:
        full_text: texto completo do processo
        parte: 'reclamante' ou 'reclamada'

    Returns:
        String formatada com itens numerados, ou '' se não encontrar.
    """
    if not full_text:
        return ''

    # Heurística: procurar frase "quesitos do Reclamante/Reclamada" + bloco romano
    if parte == 'reclamante':
        trigger_pat = r'(?:apresentar|formular|os)\s+quesitos\s+do\s+Reclamante'
    else:
        trigger_pat = r'(?:apresentar|formular|os)\s+quesitos\s+da\s+Reclamada'

    m = re.search(trigger_pat, full_text, re.IGNORECASE)
    if not m:
        return ''

    # Pega chunk de ~5000 chars após o trigger
    start = m.end()
    chunk = full_text[start:start + 5000]

    # Usa RomanItemExtractor via extract_items (detecta automaticamente o modo)
    try:
        from extrator.quesitos_v2.quesitos.item_extractor import extract_items, _has_roman_items
        lines = chunk.splitlines()
        if not _has_roman_items(lines):
            return ''
        items = extract_items(chunk)
    except ImportError:
        return ''

    if not items:
        return ''

    # Formatar como o v2 formata
    return '\n'.join(
        f'{i}. {it.texto[:220] + ("…" if len(it.texto) > 220 else "")}'
        for i, it in enumerate(items, 1)
    )


def extract_quesitos(intimacao_text: str, full_text: str = '',
                     reclamante_name: str = '', reclamada_name: str = '',
                     contest_text: str = '') -> dict:
    """
    Extrai quesitos periciais do texto do processo, separando por parte.

    A partir de 2026-04-07: usa quesitos_v2 (signer-based, sumário PJe).
    Retorna dict com chaves:
        'quesitos_reclamante': str  — quesitos formulados pelo reclamante
        'quesitos_reclamada':  str  — quesitos formulados pela reclamada
        'quesitos_juizo':      str  — quesitos formulados pelo juízo
        'quesitos':            str  — todos formatados (legado)
    """
    # ── v2 path: signer-based extraction com sumário PJe ──────────────────
    try:
        from extrator.quesitos_v2 import extract_quesitos as _v2_extract
        result = _v2_extract(full_text)

        def _format_items(items):
            if not items:
                return ''
            return '\n'.join(
                f'{i}. {q.texto[:220] + ("…" if len(q.texto) > 220 else "")}'
                for i, q in enumerate(items, 1)
            )

        rte_str = _format_items(result.reclamante)
        rda_str = _format_items(result.reclamada)
        jui_str = _format_items(result.juizo)

        # ── Fallback: quesitos embutidos na petição (numeração romana) ──
        # Quando advogado coloca quesitos direto na petição inicial em vez
        # de enviar doc separado de "Apresentação de Quesitos".
        if not rte_str:
            rte_inline = _extract_quesitos_peticao_inline(full_text, parte='reclamante')
            if rte_inline:
                rte_str = rte_inline
                log.info('Quesitos reclamante: fallback inline (petição) pegou %d itens',
                         rte_inline.count('\n') + 1)

        if not rda_str:
            rda_inline = _extract_quesitos_peticao_inline(full_text, parte='reclamada')
            if rda_inline:
                rda_str = rda_inline
                log.info('Quesitos reclamada: fallback inline (petição) pegou %d itens',
                         rda_inline.count('\n') + 1)

        all_parts = []
        if rte_str:
            all_parts.append(f'RECLAMANTE ({len(result.reclamante)}):')
            all_parts.append(rte_str)
        if rda_str:
            all_parts.append(f'RECLAMADA ({len(result.reclamada)}):')
            all_parts.append(rda_str)
        if jui_str:
            all_parts.append(f'JUÍZO ({len(result.juizo)}):')
            all_parts.append(jui_str)

        return {
            'quesitos_reclamante': rte_str,
            'quesitos_reclamada':  rda_str,
            'quesitos_juizo':      jui_str,
            'quesitos':            '\n'.join(all_parts),
        }
    except Exception as _e:
        log.warning('quesitos_v2 falhou (%s), caindo no v1', _e)
        # Cai no path v1 abaixo (não retorna)

    # ══════════════ V1 PATH (legacy fallback) ══════════════
    # Normalizar texto fragmentado de PDF (ex: 'INSALUBRIDAD E' → 'INSALUBRIDADE')
    def _normalize_pdf(text):
        text = re.sub(r'([A-ZÁÉÍÓÚÂÊÔ])\n([A-ZÁÉÍÓÚÂÊÔ]{2,})', r'\1\2', text)
        # IMPORTANTE: incluir maiúsculas acentuadas no character class de exclusão,
        # senão "LAUDO TÉCNICO" vira "LAUDOTÉCNICO" (T seguido de É → É é tratada
        # como "não-letra" e o espaço entre O e T é removido).
        text = re.sub(r'(?<=[A-ZÁÉÍÓÚÂÊÔ])\s(?=[A-ZÁÉÍÓÚÂÊÔ](?:\s|[^A-Za-záéíóúÁÉÍÓÚÂÊÔâêôãõçÇ]))', '', text)
        text = re.sub(r'([a-záéíóúâêô])\s*\n\s*([a-záéíóúâêô])', r'\1\2', text)
        return text

    # Fontes a escanear em ordem de prioridade
    # Gap 7: contestação como source adicional (quesitos da reclamada frequentemente lá)
    sources = [_normalize_pdf(s) for s in [intimacao_text, contest_text, full_text] if s]

    # ── Padrão: cabeçalho de bloco de quesitos ────────────────────────────────
    _HEAD = re.compile(
        r'[-–]?\s*(?:DOS?\s+)?QUESITOS?\s*'
        r'(?:DE\s+(?:PERICULOSIDADE|INSALUBRIDADE|DOEN[ÇC]A|ACIDENTE|NR[-\s]\d+)'
        r'|(?:PARA\s+(?:A\s+)?)?(?:APURA[ÇC][ÃA]O\s+DE\s+)?(?:PER[IÍ]CIA\s+DE\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)'
        r'|DO\s+(?:RECLAMANTE|AUTOR[A]?|JU[IÍ]Z[OA]?|MM\.?\s*JU[IÍ]Z|PERITO)'
        r'|DA\s+(?:RECLAMAD[AO]|EMPRESA|PARTE\s+R[EÉ]|AUTORA)'
        r'|AO\s+(?:PERITO|SR\.?\s*PERITO)'
        r'|FORMULADOS?\s+(?:PELO?|PELA?)\s+\w+'
        r'|PERICIAIS?'
        r'|T[ÉE]CNICOS?\s*[-–]\s*(?:ADICIONAL\s+DE\s+)?(?:PERICULOSIDADE|INSALUBRIDADE)'
        r'|T[ÉE]CNICOS?'
        r'|[-–]\s*(?:ADICIONAL\s+DE\s+)?(?:PERICULOSIDADE|INSALUBRIDADE)'
        r')?[:\s\-–]*$'
        r'|^SOBRE\s+(?:ALEGAD[AO]\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)\b.*$'
        r'|^COM\s+RELA[ÇC][ÃA]O\s+AO\s+LOCAL\s+DE\s+TRABALHO\s*$',
        re.IGNORECASE,
    )

    # Mapeamento cabeçalho → rótulo canônico
    _LABEL_MAP = [
        (re.compile(r'periculosidade',                  re.I), 'Periculosidade'),
        (re.compile(r'insalubridade',                   re.I), 'Insalubridade'),
        (re.compile(r'doen[çc]a|acidente',              re.I), 'Doença/Acidente'),
        (re.compile(r'reclamante|autor[a]?',            re.I), 'Reclamante'),
        (re.compile(r'reclamad[ao]|empresa|réu|reu',   re.I), 'Reclamada'),
        (re.compile(r'ju[ií]z[oa]?|mm\.?\s*ju[ií]z',  re.I), 'Juízo'),
        (re.compile(r'perito',                          re.I), 'Perito'),
    ]

    def _label(header_text: str) -> str:
        for pat, lbl in _LABEL_MAP:
            if pat.search(header_text):
                return lbl
        return 'Quesitos'

    # ── Padrão: item numerado OU pergunta sem número ───────────────────────────
    _ITEM = re.compile(
        r'^\s*(?:(?:QUESITO\s+)?\d{1,3}\s*[\.\-–\):]|[a-z]\))\s+(.+)',
        re.IGNORECASE,
    )
    # Quesitos sem numeração: começam com verbo de pergunta
    _ITEM_SEM_NUMERO = re.compile(
        r'^\s*((?:Informe|Qual\s+(?:era|foi|é)|Alega|Favor\s+informar|'
        r'Queira\s+o\s+(?:Sr\.?\s*)?(?:Perito|Expert)|'
        r'A\s+(?:Reclamad[ao]|empresa)\s+(?:possui|fornec)|'
        r'O\s+(?:Reclamante|Autor)\s+(?:estava|já|exerc|utiliz)|'
        r'Sendo\s+(?:positivo|afirmativo)|'
        r'(?:A|O)\s+(?:exposição|reclamante)\s+(?:estava|ao)|'
        r'(?:Caso|Em\s+caso)\s+(?:positivo|afirmativo|negativo)|'
        r'Existia\s+|Havia\s+|Houve\s+|Descreva\s+|Diga\s+)'
        r'.{10,})',
        re.IGNORECASE,
    )

    # Linhas a ignorar dentro de um bloco
    _SKIP = re.compile(
        r'^\s*[•·▪▸\-]\s*'
        r'|local da per[ií]cia'
        r'|documento assinado'
        r'|https?://'
        r'|n[úu]mero\s+do\s+(?:processo|documento)'
        r'|fls\.?\s*:?\s*\d'
        r'|\x0c'
        r'|documento\s+em\s+sigilo'
        r'|segredo\s+de\s+justi[çc]a'
        r'|usu[aá]rio\s+em\s+visibilidade'
        r'|assinado\s+eletronicamente\s+por',
        re.IGNORECASE,
    )

    # Itens que NÃO são quesitos (ruído de petição, PPP, NR, etc.)
    _NOT_QUESITO = re.compile(
        r'danos\s+morais'
        r'|ass[ée]dio\s+(?:sexual|moral)'
        r'|pagar\s+(?:horas|intervalo|indeniza)'
        r'|conclus[ãa]o\s+(?:a\s+exposi|o\s+presente)'
        r'|objetivo\s+da\s+per[ií]cia'
        r'|finaliza[çc][ãa]o'
        r'|vistoria\s*/\s*dilig[eê]ncia'
        r'|local\s+da\s+vistoria'
        r'|local\s+de\s+trabalho\s*:'
        r'|aposentadoria\s+especial'
        r'|exposi[çc][ãa]o\s+ocupacional\s+ao\s+referido'
        r'|^\s*s[úu]mula\s+\d+'   # só filtrar Súmula se for o INÍCIO do item (citação solta), não menção dentro de quesito
        r'|ementa\s*:'
        r'|sejam\s+considerados\s+inv[áa]lidos'
        r'|sejam\s+conferidas\s+horas'
        r'|AGRAVO\s+DE\s+INSTRUMENTO'
        r'|RECURSO\s+DE\s+REVISTA'
        r'|INDICA[ÇC][ÃA]O\s+DO\s+TRECHO',
        re.IGNORECASE,
    )

    def _clean_q(s: str) -> str:
        s = re.sub(r'\s*Fls\.?\s*:?\s*\d+\s*', ' ', s, flags=re.IGNORECASE)
        s = re.sub(r'\s+', ' ', s).strip()
        return s

    # ── Determinar parte (reclamante/reclamada) pelo contexto ─────────────────
    def _infer_party_from_context(text: str, pos: int) -> str:
        """Olha o texto antes do cabeçalho de quesitos para determinar a parte."""
        ctx = text[max(0, pos - 5000): pos].lower()
        # Padrões comuns: "NOME, já qualificad... apresentar QUESITOS"
        # ou "NOME... vem... apresentar os QUESITOS"
        rte_name = reclamante_name.lower().split()[0] if reclamante_name else ''
        rda_name = reclamada_name.lower().split()[0] if reclamada_name else ''

        # Buscar última menção de "reclamante" vs "reclamada" perto do cabeçalho
        last_rte = max(ctx.rfind('reclamante'), ctx.rfind('autor'))
        last_rda = max(ctx.rfind('reclamada'), ctx.rfind('empresa'))

        # Também buscar pelo nome das partes
        if rte_name and len(rte_name) > 3:
            pos_name = ctx.rfind(rte_name)
            if pos_name > last_rte:
                last_rte = pos_name
        if rda_name and len(rda_name) > 3:
            pos_name = ctx.rfind(rda_name)
            if pos_name > last_rda:
                last_rda = pos_name

        if last_rte > last_rda:
            return 'Reclamante'
        elif last_rda > last_rte:
            return 'Reclamada'
        return ''

    def _scan_block(text: str, full_src: str = '', block_start: int = 0) -> dict:
        """
        Varre um bloco de texto e retorna dict {rótulo: [perguntas]}.
        """
        lines = text.splitlines()
        sections: dict = {}
        current_label: str | None = None
        current_items: list = []
        first_head_pos: int | None = None

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            # Novo cabeçalho de bloco? (verificar ANTES de _SKIP para não filtrar "- QUESITOS DO JUÍZO -")
            if _HEAD.match(stripped) and (
                re.search(r'quesito', stripped, re.I) or
                re.search(r'SOBRE\s+(?:ALEGAD|INSALUBRIDADE|PERICULOSIDADE)', stripped, re.I) or
                re.search(r'COM\s+RELA[ÇC][ÃA]O\s+AO\s+LOCAL', stripped, re.I)
            ):
                if current_label and current_items:
                    sections.setdefault(current_label, []).extend(current_items)
                lbl = _label(stripped)
                # Se o cabeçalho é genérico (ex: "QUESITOS" ou "QUESITOS AO PERITO"),
                # tentar inferir a parte pelo contexto
                if lbl in ('Quesitos', 'Perito'):
                    head_pos_in_src = block_start + text[:text.find(stripped)].count('\n') * 80
                    inferred = _infer_party_from_context(full_src, block_start + text.find(stripped))
                    if inferred:
                        lbl = inferred
                current_label = lbl
                current_items = []
                if first_head_pos is None:
                    first_head_pos = text.find(stripped)
                continue

            if _SKIP.match(line):
                continue

            if current_label is None:
                continue

            m_item = _ITEM.match(line)
            if not m_item:
                m_item = _ITEM_SEM_NUMERO.match(line)
            if m_item:
                item_text = _clean_q(m_item.group(1))
                # Filtrar itens que não são quesitos reais
                if not _NOT_QUESITO.search(item_text):
                    current_items.append(item_text)
            elif current_items and len(stripped) > 4:
                # Filtrar continuações que são ruído
                if _NOT_QUESITO.search(stripped):
                    continue
                last = current_items[-1]
                if not last.rstrip().endswith('?') and \
                        not re.match(r'^[A-ZÁÉÍÓÚ\s]{8,}$', stripped):
                    current_items[-1] = _clean_q(last + ' ' + stripped)

        if current_label and current_items:
            sections.setdefault(current_label, []).extend(current_items)

        # Filtro final: remover itens com ruído que passaram
        for lbl in list(sections.keys()):
            sections[lbl] = [q for q in sections[lbl] if not _NOT_QUESITO.search(q)]
            if not sections[lbl]:
                del sections[lbl]

        return sections

    # ── Cortar texto no laudo (quesitos são PRÉ-laudo apenas) ─────────────────
    # O laudo marca o fim da fase de quesitos. Após o laudo, são esclarecimentos.
    def _truncar_no_laudo(text):
        """Retorna texto até a posição do laudo (quesitos são pré-perícia).

        O laudo real aparece como título de documento (linha própria, em maiúsculas).
        Menções contextuais como 'pendência de laudo pericial' devem ser ignoradas.
        """
        # Patterns restritivos: laudo como TÍTULO (início de linha ou quase).
        # Tolerância de até 200 chars de leading whitespace porque PDFs centralizam títulos.
        # IMPORTANTE: testar TODOS os patterns e usar a posição MAIS CEDO encontrada
        # (cortar o mais precoce possível para não vazar o corpo do laudo).
        earliest = None
        for pat in [
            r'^[ \t]{0,200}LAUDO\s*T[EÉ]CNICO\s+PERICIAL',       # "LAUDO TÉCNICO PERICIAL"
            r'^[ \t]{0,200}LAUDO\s+PERICIAL\s*$',                   # "LAUDO PERICIAL" (linha inteira)
            r'^[ \t]{0,200}LAUDO\s*T[EÉ]CNICO\s+DE\s+',            # "LAUDO TÉCNICO DE INSALUBRIDADE"
            r'^[ \t]{0,200}LAUDO\s+DE\s+INSALUBRIDADE',             # "LAUDO DE INSALUBRIDADE"
        ]:
            m = re.search(pat, text, re.IGNORECASE | re.MULTILINE)
            if m and (earliest is None or m.start() < earliest):
                earliest = m.start()
        if earliest is not None:
            return text[:earliest]
        return text  # Sem laudo encontrado — usar texto completo

    # ── Classificador per-bloco: olha o opener da petição que precede o cabeçalho ─
    # Cada bloco de quesitos é precedido por uma petição com sinais textuais
    # característicos da parte que está apresentando os quesitos.
    _RDA_OPENER = re.compile(
        r'que\s+lhe\s+(?:move|promove)'                     # "que lhe move/promove [reclamante]"
        r'|por\s+seu(?:s)?\s+advogad[oa]s?\s+e\s+(?:bastante|procurador)'  # "por seu(s) advogado(s) e bastante/procurador"
        r'|requer(?:em)?\s+(?:a\s+)?ajuntada\s+d[oa]s?\s+quesit'  # "requer ajuntada dos quesitos"
        r'|em\s+sede\s+de\s+(?:contesta[çc][ãa]o|defesa)'
        r'|peticion(?:a|ante)\s+r[eé][\s,]'                 # "peticionante ré"
        r'|atrav[eé]s\s+de\s+seus?\s+procuradores?\s+ao\s+final'
        r'|reclamad[ao]\s+requer'                           # "a reclamada requer"
        r'|por\s+seus?\s+advogad[oa]s?\s+e\s+procurador',
        re.IGNORECASE,
    )
    _RTE_OPENER = re.compile(
        r'qualificad[oa]\s+na\s+(?:reclama[çc][ãa]o|presente|inicial)'
        r'|qualificad[oa]\s+nos?\s+autos\s+d[ao]\s+(?:a[çc][ãa]o|presente|reclama[çc][ãa]o)'  # "qualificado nos autos da ação"
        r'|que\s+(?:lhe\s+)?promove\s+em\s+face\s+d'
        r'|que\s+move\s+contra'                             # "que move contra [reclamada]"
        r'|autor(?:a)?\s+(?:da|na)\s+(?:a[çc][ãa]o|reclama[çc][ãa]o)'
        r'|reclamante[\s,]+j[aá]\s+qualificad'
        r'|na\s+condi[çc][ãa]o\s+de\s+(?:reclamante|autor)',
        re.IGNORECASE,
    )

    def _classify_block_party(src_text: str, header_pos: int) -> str:
        """Classifica bloco como Reclamante/Reclamada pelos sinais da petição
        que abre o bloco. Olha 5000 chars antes do cabeçalho.
        Retorna '' se ambíguo (cai no fallback do código)."""
        ctx = src_text[max(0, header_pos - 5000):header_pos]
        rda_score = len(_RDA_OPENER.findall(ctx))
        rte_score = len(_RTE_OPENER.findall(ctx))
        if rda_score > rte_score:
            return 'Reclamada'
        if rte_score > rda_score:
            return 'Reclamante'
        return ''

    def _remap_sections_to_party(sections: dict, party: str) -> dict:
        """Remapeia rótulos temáticos/genéricos para a parte classificada,
        preservando 'Juízo' (que é independente)."""
        if not party:
            return sections
        remapped: dict = {}
        for lbl, items in sections.items():
            if lbl == 'Juízo':
                remapped.setdefault('Juízo', []).extend(items)
            else:
                remapped.setdefault(party, []).extend(items)
        return remapped

    # ── Detector de fronteira de petição (para herança "sticky" de classificação) ─
    # Uma nova petição começa quando aparece um novo opener ("EXCELENTÍSSIMO",
    # "qualificad[oa] na/nos", "por seu(s) advogad...") OU um novo "Assinado
    # eletronicamente por: NOME" diferente. Entre dois blocos sem fronteira,
    # eles pertencem à mesma petição e herdam a mesma classificação.
    _PETITION_BOUNDARY = re.compile(
        r'EXCELENT[IÍ]SSIM[OA]\s+(?:SENHOR|DOUTOR)'
        r'|qualificad[oa]\s+n[oa]s?\s+(?:autos|reclama[çc][ãa]o|presente|ação|a[çc][ãa]o)'
        r'|por\s+seu(?:s)?\s+advogad[oa]s?'
        r'|por\s+sua\s+advogad[oa]'
        r'|por\s+meio\s+de\s+seu(?:s)?\s+advogad'
        r'|vem\s+respeitosamente\s+(?:perante|à\s+presença)',
        re.IGNORECASE,
    )

    def _has_petition_boundary(src_text: str, start: int, end: int) -> bool:
        """Verifica se há uma fronteira de petição entre duas posições."""
        if start >= end:
            return False
        return bool(_PETITION_BOUNDARY.search(src_text[start:end]))

    # ── Localizar TODAS as seções de quesitos no texto (PRÉ-LAUDO) ──────────
    all_sections: dict = {}

    for src in sources:
        src = _truncar_no_laudo(src)  # Cortar no laudo
        # Track sticky party para herança entre blocos da mesma petição
        last_party = ''
        last_block_pos = 0
        # Encontrar todos os documentos de quesitos (pode haver vários blocos)
        # Usar regex para achar cabeçalhos "Apresentação de Quesitos" ou "Petição quesitos"
        # no sumário, OU buscar diretamente os blocos no texto completo
        for m in re.finditer(
            r'(?:DOS?\s+)?QUESITOS?\s*'
            r'(?:DE\s+(?:PERICULOSIDADE|INSALUBRIDADE)'
            r'|(?:PARA\s+A\s+)?PER[IÍ]CIA\s+DE\s+(?:INSALUBRIDADE|PERICULOSIDADE)'
            r'|DO\s+(?:RECLAMANTE|AUTOR[A]?|JU[IÍ]Z[OA]?|MM\.?\s*JU[IÍ]Z|PERITO)'
            r'|DA\s+(?:RECLAMAD[AO]|EMPRESA)'
            r'|AO\s+(?:PERITO|SR\.?\s*PERITO)'
            r'|PERICIAIS?'
            r'|T[ÉE]CNICOS?\s*[-–]\s*(?:ADICIONAL\s+DE\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)'
            r'|T[ÉE]CNICOS?'
            r')\b'
            r'|^\s{10,}QUESITOS\s*$'
            r'|[-–]\s*QUESITOS\s+DO\s+JU[IÍ]ZO\s*[-–]'
            r'|rol\s+de\s+quesitos'
            r'|quesitos[,\s]+abaixo\s+discriminad'
            r'|quesitos\s+a\s+seguir'
            r'|responda\s+os\s+quesitos'
            r'|apresentar\s+(?:seus?\s+)?(?:competentes?\s+)?quesitos'
            r'|(?:PARA\s+(?:A\s+)?)?APURA[ÇC][ÃA]O\s+DE\s+(?:INSALUBRIDADE|PERICULOSIDADE)'
            r'|SOBRE\s+(?:ALEGAD[AO]\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)'
            r'|COM\s+RELA[ÇC][ÃA]O\s+AO\s+LOCAL\s+DE\s+TRABALHO',
            src, re.IGNORECASE | re.MULTILINE
        ):
            # Janela de 15k a partir de cada match
            window = src[m.start(): m.start() + 15_000]

            # Se não encontrou cabeçalho formal, criar label pelo contexto
            sections = _scan_block(window, src, m.start())

            # Classificar a parte pelo opener da petição que precede o bloco
            # (resolve casos onde reclamante e reclamada usam o mesmo header
            # "QUESITOS INSALUBRIDADE" — só o opener da petição os distingue).
            block_party = _classify_block_party(src, m.start())

            # Sticky inheritance: se o bloco atual é ambíguo MAS não há nova
            # fronteira de petição entre o último bloco classificado e este,
            # herda a classificação do bloco anterior (mesma petição).
            if not block_party and last_party:
                if not _has_petition_boundary(src, last_block_pos, m.start()):
                    block_party = last_party

            if block_party:
                last_party = block_party
                last_block_pos = m.start()

            if block_party and sections:
                sections = _remap_sections_to_party(sections, block_party)

            # Se _scan_block não achou nada (sem cabeçalho formal),
            # tentar extrair itens numerados diretamente
            if not sections:
                items = []
                pending_number = False  # número sozinho na linha anterior
                for line in window.splitlines():
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if _SKIP.match(line):
                        continue
                    # Parar em assinatura
                    if re.search(r'Assinado\s+eletronicamente', line, re.I):
                        break

                    # Número sozinho na linha (ex: "3." ou "4.")
                    if re.match(r'^\s*\d{1,3}\s*[\.\-\)]\s*$', line):
                        pending_number = True
                        continue

                    m_item = _ITEM.match(line)
                    if not m_item:
                        m_item = _ITEM_SEM_NUMERO.match(line)
                    # Se tinha número pendente e esta linha é texto, juntar como item
                    if not m_item and pending_number and len(stripped) > 10:
                        item_text = _clean_q(stripped)
                        if not _NOT_QUESITO.search(item_text):
                            items.append(item_text)
                        pending_number = False
                        continue
                    pending_number = False

                    if m_item:
                        item_text = _clean_q(m_item.group(1))
                        if not _NOT_QUESITO.search(item_text):
                            items.append(item_text)
                    elif items and stripped and len(stripped) > 4:
                        # Ignorar artefatos de PDF curtos (ruído de OCR)
                        if len(stripped) < 4 or re.match(r'^[A-Za-z\s]{1,5}$', stripped):
                            continue
                        last = items[-1]
                        if not last.rstrip().endswith('?'):
                            items[-1] = _clean_q(last + ' ' + stripped)

                if items:
                    # Prioridade: classificador per-block pelo opener da petição
                    party = block_party or _infer_party_from_context(src, m.start())
                    # Fallback adicional: assinatura
                    sig = re.search(r'Assinado\s+eletronicamente\s+por:\s*(.+?)(?:\s*-\s*Juntado|\s*$)',
                                    window, re.IGNORECASE)
                    if sig and not party:
                        signer = sig.group(1).strip()
                        if reclamante_name and any(w in signer.lower() for w in reclamante_name.lower().split()[:2]):
                            party = 'Reclamante'
                        elif reclamada_name and any(w in signer.lower() for w in reclamada_name.lower().split()[:2]):
                            party = 'Reclamada'

                    label = party or 'Quesitos'
                    sections = {label: items}

            for lbl, items in sections.items():
                all_sections.setdefault(lbl, []).extend(items)

        if all_sections:
            break

    # ── Busca reversa: contestação PRÉ-LAUDO (quesitos da reclamada) ──────
    # IMPORTANTE: buscar apenas no texto PRÉ-LAUDO para não capturar esclarecimentos
    if not all_sections.get('Reclamada'):
        pre_laudo = _truncar_no_laudo(full_text) if full_text else ''
        # Buscar nas últimas 50k do texto pré-laudo (contestação geralmente está lá)
        if pre_laudo and len(pre_laudo) > 50_000:
            tail = pre_laudo[-50_000:]
            for m in re.finditer(
                r'(?:DOS?\s+)?QUESITOS?\s*'
                r'(?:DE\s+(?:PERICULOSIDADE|INSALUBRIDADE)'
                r'|(?:PARA\s+A\s+)?PER[IÍ]CIA\s+DE\s+(?:INSALUBRIDADE|PERICULOSIDADE)'
                r'|DO\s+(?:RECLAMANTE|AUTOR[A]?|JU[IÍ]Z[OA]?|MM\.?\s*JU[IÍ]Z|PERITO)'
                r'|DA\s+(?:RECLAMAD[AO]|EMPRESA)'
                r'|AO\s+(?:PERITO|SR\.?\s*PERITO)'
                r'|PERICIAIS?'
                r')\b'
                r'|^\s{10,}(?:QUESITOS|[-–]\s*QUESITOS\s+DO\s+JU[IÍ]ZO\s*[-–])\s*$',
                tail, re.IGNORECASE | re.MULTILINE
            ):
                window = tail[m.start(): m.start() + 15_000]
                real_pos = len(pre_laudo) - 50_000 + m.start()
                sections = _scan_block(window, pre_laudo, real_pos)
                for lbl, items in sections.items():
                    if lbl == 'geral' and not all_sections.get('Reclamada'):
                        ctx_antes = pre_laudo[max(0, real_pos - 5000):real_pos].lower()
                        if 'contestação' in ctx_antes or 'contestacao' in ctx_antes or \
                           (reclamada_name and reclamada_name.lower().split()[0] in ctx_antes):
                            lbl = 'Reclamada'
                    all_sections.setdefault(lbl, []).extend(items)

    if not all_sections:
        return {'quesitos_reclamante': '', 'quesitos_reclamada': '', 'quesitos': ''}

    # ── Classificar seções em Reclamante / Reclamada ──────────────────────────
    # Quesitos de Insalubridade/Periculosidade genéricos:
    # se só há um bloco desse tipo, inferir pelo contexto; se há dois,
    # o primeiro geralmente é do Reclamante e o segundo da Reclamada.
    rte_items = all_sections.get('Reclamante', [])
    rda_items = all_sections.get('Reclamada', [])

    # Quesitos do Juízo: campo separado, não misturar com partes
    juizo_items = all_sections.get('Juízo', [])

    # Mover blocos temáticos para a parte correta (exceto Juízo)
    # Blocos temáticos (Insalubridade, Periculosidade) e genéricos são
    # geralmente do RECLAMANTE (é quem pede a perícia).
    for lbl in ['Insalubridade', 'Periculosidade', 'Doença/Acidente',
                'Perito', 'Quesitos']:
        items = all_sections.get(lbl, [])
        if not items:
            continue
        # INS/PER/Doença e genéricos ('Quesitos', 'Perito') são tipicamente do reclamante
        # A reclamada tem label 'Reclamada' explícito (via _LABEL_MAP ou _infer_party)
        rte_items.extend(items)

    # ── Deduplicar quesitos (janelas sobrepostas podem capturar duplicados) ───
    def _dedup(items: list) -> list:
        seen = set()
        unique = []
        for q in items:
            # Normalizar chave: remover TODOS espaços e pontuação, usar primeiros 50 chars
            # SEM espaços para compensar diferenças de normalize_pdf entre janelas
            normalized = re.sub(r'[\s\.,;:!\?\-–\(\)]+', '', q).lower()
            key = normalized[:50]
            if key not in seen:
                seen.add(key)
                # Preferir versão com mais espaços (mais legível)
                unique.append(q)
        return unique

    # ── Filtrar itens que não são quesitos (trechos de petição capturados) ─────
    def _is_quesito(q: str) -> bool:
        """Verifica se o texto parece um quesito pericial (pergunta ao perito)."""
        q_lower = q.lower()
        # Filtrar primeiro: trechos de petição/contestação (não são perguntas)
        if re.search(r'pede\s+deferimento|termos\s+em\s+que|OAB/\w+\s+\d|'
                     r'seja\s+determinada|devolu[çc][ãa]o\s+integral|requer.*juntada',
                     q, re.IGNORECASE):
            return False
        # Filtrar quesitos respondidos (do corpo do laudo, não originais)
        if re.search(r'Resposta:\s*(?:Favor\s+verificar|Sim|Não|Conforme|De\s+acordo|Vide)',
                     q, re.IGNORECASE):
            return False
        # Filtrar ruído de PPP, NR, petição
        if _NOT_QUESITO.search(q):
            return False
        # Quesitos geralmente terminam com '?' ou pedem para o perito justificar
        if '?' in q:
            return True
        if any(x in q_lower for x in ['justificar', 'descrever', 'indicar', 'informar',
                                        'explicar', 'favor', 'queira', 'esclarecer']):
            return True
        # Se tem mais de 20 chars e não tem '?', provavelmente é quesito
        return len(q) > 20

    rte_items = _dedup([q for q in rte_items if _is_quesito(q)])
    rda_items = _dedup([q for q in rda_items if _is_quesito(q)])
    juizo_items = _dedup([q for q in juizo_items if _is_quesito(q)])

    # Cross-dedup: remover do reclamante itens que já estão na reclamada (e vice-versa)
    # Janelas sobrepostas podem capturar o mesmo bloco com labels diferentes
    def _norm_key(q):
        return re.sub(r'[\s\.,;:!\?\-–\(\)]+', '', q).lower()[:50]

    if rte_items and rda_items:
        rda_keys = {_norm_key(q) for q in rda_items}
        rte_items = [q for q in rte_items if _norm_key(q) not in rda_keys]

    # ── Formatar saída separada por parte ─────────────────────────────────────
    def _format_items(items: list) -> str:
        if not items:
            return ''
        parts = []
        for i, q in enumerate(items, 1):
            q_trunc = q[:220] + ('…' if len(q) > 220 else '')
            parts.append(f'{i}. {q_trunc}')
        return '\n'.join(parts)

    quesitos_rte = _format_items(rte_items)
    quesitos_rda = _format_items(rda_items)
    quesitos_juizo = _format_items(juizo_items)

    # Legado: formatar tudo junto
    all_parts = []
    if quesitos_rte:
        all_parts.append(f'RECLAMANTE ({len(rte_items)}):')
        all_parts.append(quesitos_rte)
    if quesitos_rda:
        all_parts.append(f'RECLAMADA ({len(rda_items)}):')
        all_parts.append(quesitos_rda)
    if quesitos_juizo:
        all_parts.append(f'JUÍZO ({len(juizo_items)}):')
        all_parts.append(quesitos_juizo)

    return {
        'quesitos_reclamante': quesitos_rte,
        'quesitos_reclamada':  quesitos_rda,
        'quesitos_juizo':      quesitos_juizo,
        'quesitos':            '\n'.join(all_parts),
    }
