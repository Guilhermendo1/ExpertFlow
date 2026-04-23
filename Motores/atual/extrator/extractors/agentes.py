from __future__ import annotations

import logging
import re
import unicodedata

try:
    from config import get_logger
    log = get_logger("extractor")
except ImportError:
    log = logging.getLogger("smartflow.extractor")


# ─── Constantes de performance ────────────────────────────────────────────────
# Cap máximo de texto PPP analisado por _ppp_agents().
# Nos 11 processos reais, o último match útil aparece em até ~1.14 MB (1001424).
# O maior PPP sem nenhum match (1000239) tem 5.7 MB — 100% de scan desnecessário.
# 1.2 MB cobre todos os casos com match real e elimina o desperdício.
_MAX_PPP_CHARS = 1_200_000

# ─── Patterns pré-compilados para _ppp_agents() ───────────────────────────────
# Compilados uma vez no import; evita recompilação dentro de loops finditer.
_RE_PPP_PERIGOS    = re.compile(r'perigos?/fatores?\s+de\s+risco', re.IGNORECASE)
_RE_PPP_GRUPO      = re.compile(r'\b(Qu[ií]mico|F[ií]sico|Biol[oó]gico)\b', re.IGNORECASE)
_RE_PPP_ENUM_F     = re.compile(r'F[ií]sico', re.IGNORECASE)
_RE_PPP_ENUM_Q     = re.compile(r'Qu[ií]mico', re.IGNORECASE)
_RE_PPP_ENUM_B     = re.compile(r'Biol[oó]gico', re.IGNORECASE)
_RE_PPP_RISCO      = re.compile(
    r'RISCO\s+(F[ÍI]SICO|QU[ÍI]MICO|BIOL[OÓ]GICO)\s*[-–\s]+([^\n]{1,80})',
    re.IGNORECASE)
_RE_PPP_ABSENT     = re.compile(
    r'não\s+(?:há|foram?\s+encontr|encontr|se\s+aplica)|ausente|sem\s+(?:exposição|fonte|incidência)',
    re.IGNORECASE)
_RE_PPP_FATOR      = re.compile(r'Fator\s+de\s+Risco:\s*([^\n]{1,60})', re.IGNORECASE)
_RE_PPP_RU         = re.compile(r'ru[ií]do', re.IGNORECASE)
_RE_PPP_CALOR      = re.compile(r'\bcalor\b', re.IGNORECASE)
_RE_PPP_FRIO       = re.compile(r'\bfrio\b|câmara\s+fri', re.IGNORECASE)
_RE_PPP_UMIDADE    = re.compile(r'umidade', re.IGNORECASE)
_RE_PPP_VIBRA      = re.compile(r'vibra', re.IGNORECASE)
_RE_PPP_IONIZ      = re.compile(r'radia[çc].*ionizante', re.IGNORECASE)
_RE_PPP_NAO_IONIZ  = re.compile(r'radia[çc].*n[ãa]o.*ionizante', re.IGNORECASE)
_RE_PPP_NOCIVA_RU  = re.compile(r'ru[ií]do\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)
_RE_PPP_NOCIVA_CA  = re.compile(r'calor\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)
_RE_PPP_NOCIVA_QU  = re.compile(
    r'agentes?\s+qu[ií]micos?\s*[=:]\s*condi[çc][aã]o\s+nociva', re.IGNORECASE)


def _ppp_agents(text):
    """Escaneia tabelas de risco PPP/GHE/LTCAT e retorna set de agentes detectados.

    Performance: usa patterns pré-compilados (_RE_PPP_*) e recebe texto
    já limitado pelo caller a _MAX_PPP_CHARS para evitar scan desnecessário.
    """
    found = set()

    # Padrão 1: tabela PPP com cabeçalho "perigos/fatores de risco"
    # (mais confiável que "agentes nocivos", que aparece extensamente
    #  em seções de introdução/metodologia dos laudos)
    for m in _RE_PPP_PERIGOS.finditer(text):
        block = text[m.start(): min(len(text), m.end() + 1500)]
        for gm in _RE_PPP_GRUPO.finditer(block):
            grp  = gm.group(1).lower()
            desc = block[gm.end(): min(len(block), gm.end() + 300)]
            # Ignorar enumerações genéricas como "físicos, químicos e biológicos"
            # que aparecem em seções de introdução/metodologia, não em achados.
            # Contexto expandido (200 chars) para pegar enumerações mais espaçadas
            ctx200 = block[max(0, gm.start()-200): min(len(block), gm.end()+200)]
            if (_RE_PPP_ENUM_F.search(ctx200) and
                    _RE_PPP_ENUM_Q.search(ctx200) and
                    _RE_PPP_ENUM_B.search(ctx200)):
                continue  # enumeração de categorias; não é um achado específico
            # Filtrar menções em fundamentação legal / texto genérico
            ctx_lower = ctx200.lower()
            if re.search(r'avaliar\s+os\s+agentes|consideram.se\s+riscos|'
                         r'avalia[çc][aã]o\s+pelo\s+m[eé]dico', ctx_lower):
                continue  # texto de fundamentação legal, não pedido real
            if 'qu' in grp:
                found.add('Agentes Químicos')
            elif 'biol' in grp:
                found.add('Agentes Biológicos')
            elif 'f' in grp:
                if _RE_PPP_RU.search(desc):        found.add('Ruído')
                if _RE_PPP_CALOR.search(desc):     found.add('Calor')
                if _RE_PPP_FRIO.search(desc):      found.add('Frio')
                if _RE_PPP_UMIDADE.search(desc):   found.add('Umidade')
                if _RE_PPP_VIBRA.search(desc):     found.add('Vibrações')
                if _RE_PPP_NAO_IONIZ.search(desc): found.add('Radiações Não Ionizantes')
                elif _RE_PPP_IONIZ.search(desc):   found.add('Radiações Ionizantes')

    # Padrão 2: LTCAT com seções "RISCO FÍSICO/QUÍMICO/BIOLÓGICO - NOME"
    for m in _RE_PPP_RISCO.finditer(text):
        tipo = m.group(1).lower()
        nome = m.group(2).lower()
        block = text[m.start(): min(len(text), m.end() + 600)]
        if _RE_PPP_ABSENT.search(block):
            continue
        if 'sico' in tipo:  # FÍSICO
            if _RE_PPP_RU.search(nome):             found.add('Ruído')
            if re.search(r'calor|temp.*anormal', nome): found.add('Calor')
            if re.search(r'frio|frigori', nome):    found.add('Frio')
            if _RE_PPP_UMIDADE.search(nome):        found.add('Umidade')
            if _RE_PPP_VIBRA.search(nome):          found.add('Vibrações')
            if re.search(r'radia.*n.o.*ionizante', nome): found.add('Radiações Não Ionizantes')
            elif re.search(r'radia.*ionizante', nome):    found.add('Radiações Ionizantes')
        elif 'mico' in tipo:  # QUÍMICO
            found.add('Agentes Químicos')
        elif 'gico' in tipo:  # BIOLÓGICO
            found.add('Agentes Biológicos')

    # Padrão 3: declarações diretas de condição nociva (LTCAT/PARECER)
    if _RE_PPP_NOCIVA_RU.search(text): found.add('Ruído')
    if _RE_PPP_NOCIVA_CA.search(text): found.add('Calor')
    if _RE_PPP_NOCIVA_QU.search(text): found.add('Agentes Químicos')

    # Padrão 4: "Fator de Risco: Ruído" (outra variante de LTCAT)
    for m in _RE_PPP_FATOR.finditer(text):
        desc = m.group(1).lower()
        if _RE_PPP_RU.search(desc):         found.add('Ruído')
        if _RE_PPP_CALOR.search(desc):      found.add('Calor')
        if _RE_PPP_VIBRA.search(desc):      found.add('Vibrações')
        if re.search(r'qu[ií]mic', desc):   found.add('Agentes Químicos')
        if re.search(r'biol[oó]g', desc):   found.add('Agentes Biológicos')

    return found


def extract_agents(text, ppp_text='', buscar_insal=True, buscar_peric=True):
    """
    Detecta agentes insalubres (NR-15) e perigosos (NR-16).
    ppp_text:     texto dedicado de seções PPP/LTCAT (pode ser vazio).
    buscar_insal: se False, pula toda a análise de insalubridade.
    buscar_peric: se False, pula toda a análise de periculosidade.
    """
    insal_agents = []
    insal_parts  = []
    peric_agents = []
    peric_parts  = []

    # ── Insalubridade ─────────────────────────────────────────────────────────
    if buscar_insal:
        for m in re.finditer(r'insalubridade|agente[s]?\s+insalubre[s]?', text, re.IGNORECASE):
            start = max(0, m.start() - 300)
            end   = min(len(text), m.end() + 8000)  # 8000: janela ampla p/ capturar agentes distantes
            insal_parts.append(text[start:end])

        # Fallback: sempre que houver PPP/laudo anexado que mencione insalubridade,
        # append seu conteúdo ao texto de análise. Cobre:
        #   - petição sem menção (vara 4.0 onde laudo vem no PPP)
        #   - petição com menção curta mas sem listar agentes (caso comum:
        #     "requer adicional de insalubridade" — detalhes no laudo técnico)
        # Usa o PPP INTEIRO porque todo o documento trata dos agentes, não
        # faz sentido limitar a janela.
        if ppp_text and re.search(r'insalubridade|agente[s]?\s+insalubre[s]?', ppp_text, re.IGNORECASE):
            insal_parts.append(ppp_text[:_MAX_PPP_CHARS])

        insal_text = unicodedata.normalize('NFC', '\n'.join(insal_parts))

        # Ruído: filtrar enumerações genéricas (mesmo padrão do filtro de Químicos)
        _ruido_matches = list(re.finditer(r'ru[ií]do', insal_text, re.IGNORECASE))
        _ruido_real = False
        for _rm in _ruido_matches:
            _rctx = insal_text[max(0, _rm.start()-200):min(len(insal_text), _rm.end()+200)].lower()
            if re.search(r'agentes?\s+f[ií]sic\w*[,\s]+qu[ií]mic\w*\s+e|'
                         r'f[ií]sic\w*[,\s]+qu[ií]mic\w*\s+e\s+biol|'
                         r'qu[ií]mic\w*[,\s]+f[ií]sic\w*\s+e\s+biol|'
                         r'avaliar\s+os\s+agentes', _rctx):
                continue  # enumeração genérica → ignorar
            _ruido_real = True
            break
        if _ruido_real:
            insal_agents.append('Ruído')

        if re.search(r'\bcalor\b', insal_text, re.IGNORECASE):
            insal_agents.append('Calor')
        if re.search(r'radia[çc][oõ]es?\s+n[ãa]o.{0,10}ionizante', insal_text, re.IGNORECASE):
            insal_agents.append('Radiações Não Ionizantes')
        if re.search(r'radia[çc][oõ]es?\s+ionizante', insal_text, re.IGNORECASE):
            insal_agents.append('Radiações Ionizantes')
        # Radiação sem qualificador: catch-all → default Ionizantes (NR-15)
        if 'Radiações Ionizantes' not in insal_agents and 'Radiações Não Ionizantes' not in insal_agents:
            if re.search(r'\bradia[çc][aãoõ]', insal_text, re.IGNORECASE):
                insal_agents.append('Radiações Ionizantes')
        if re.search(r'vibra[çc][oõ]es?', insal_text, re.IGNORECASE):
            insal_agents.append('Vibrações')
        if re.search(r'\bfrio\b|câmara\s+fri[ao]|câmara\s+frigorí', insal_text, re.IGNORECASE):
            insal_agents.append('Frio')
        if re.search(r'\bumidade\b', insal_text, re.IGNORECASE):
            insal_agents.append('Umidade')
        # Agentes Químicos: buscar menções específicas, excluindo enumerações genéricas
        # de fundamentação legal ("avaliar os agentes químicos, físicos e biológicos")
        _quim_matches = list(re.finditer(
                r'agentes?\s+qu[ií]mic|produto[s]?\s+qu[ií]mic'
                r'|\bqu[ií]mic[ao]s?\s+e\s+t[oó]xic'
                r'|\btintas?\b|\bsolvente\b|\bverniz\b|\bálcool\b'
                r'|\bhipoclorito\b|\bresinas?\b|\boncológico\b'
                r'|\baditivo[s]?\b|\bpoeira\s+qu[ií]mic'
                r'|\bsubst[aâ]ncias?\s+qu[ií]mic',
                insal_text, re.IGNORECASE))
        _quim_real = False
        for _qm in _quim_matches:
            _qctx = insal_text[max(0, _qm.start()-200):min(len(insal_text), _qm.end()+200)].lower()
            # Filtrar enumerações genéricas de fundamentação legal
            if re.search(r'avaliar\s+os\s+agentes|consideram.se\s+riscos|'
                         r'avalia[çc][aã]o\s+pelo\s+m[eé]dico|'
                         r'agentes\s+qu[ií]mic\w*[,\s]+f[ií]sic\w*\s+e|'
                         r'f[ií]sic\w*[,\s]+qu[ií]mic\w*\s+e\s+biol|'
                         r'qu[ií]mic\w*[,\s]+f[ií]sic\w*\s+e\s+biol|'
                         r'materiais?\s+s[oó]lid|agentes?\s+nociv',
                         _qctx):
                continue  # enumeração genérica, não pedido real
            _quim_real = True
            break
        if _quim_real:
            insal_agents.append('Agentes Químicos')
        if re.search(r'agentes?\s+biol|material\s+biol[oó]gico', insal_text, re.IGNORECASE):
            insal_agents.append('Agentes Biológicos')

        # ── Sub-agentes específicos de Insalubridade (NR-15) ──
        # Detectar agentes nomeados (Poeira, Solda, Óleos)
        # para complementar as categorias genéricas (Agentes Químicos, etc.)
        # NOTA: GLP, Gerador, Inflamáveis são NR-16 (periculosidade) e são
        # detectados na seção de periculosidade abaixo, não aqui.

        if re.search(r'\bpoeira\b|\bpoeiras\b|\bmaterial\s+particulado'
                     r'|\bpart[ií]culas?\s+em\s+suspens', insal_text, re.IGNORECASE):
            if 'Poeira' not in insal_agents:
                insal_agents.append('Poeira')

        if re.search(r'\bsolda\b|\bsoldagem\b|\bsoldador\b|\bfumos?\s+de\s+solda'
                     r'|\bfumos?\s+met[aá]lico', insal_text, re.IGNORECASE):
            if 'Solda' not in insal_agents:
                insal_agents.append('Solda')

        if re.search(r'\b[oó]leo[s]?\b|\bgraxa[s]?\b|\blubrificante', insal_text, re.IGNORECASE):
            if 'Óleos/Graxas' not in insal_agents:
                insal_agents.append('Óleos/Graxas')

        # Fallback PPP: escanear tabelas de risco sempre que houver texto PPP
        # ou quando a petição mencionar insalubridade.
        # Cap a _MAX_PPP_CHARS: nos 11 processos reais, o último match útil
        # aparece em ≤1.14 MB; PDFs com 5+ MB de PPP desperdiçam 100% do scan.
        if ppp_text or insal_parts:
            ppp_src   = (ppp_text[:_MAX_PPP_CHARS] if ppp_text else text)
            ppp_found = _ppp_agents(ppp_src)
            for agent in ['Ruído', 'Calor', 'Radiações Não Ionizantes', 'Radiações Ionizantes',
                          'Vibrações', 'Frio', 'Umidade', 'Agentes Químicos', 'Agentes Biológicos']:
                if agent in ppp_found and agent not in insal_agents:
                    insal_agents.append(agent)

        # Detecção contextual: inferir agentes pelo contexto da petição (janelas
        # ao redor de "insalubridade"). Roda SEMPRE que houver menção a insalubridade,
        # mesmo que outros agentes já tenham sido identificados.
        if insal_parts:
            ctx = insal_text  # já são as janelas ao redor de "insalubridade"

            # Agentes Biológicos: lixo, dejetos, banheiros públicos, hospitalar
            # Limpeza de banheiros pode enquadrar em Agentes Biológicos (Súmula 448 TST)
            # NOTA: removidos "serviços de limpeza", "auxiliar de limpeza", "gari", "sanitário"
            # por serem muito genéricos e causarem falsos positivos em limpeza industrial
            if 'Agentes Biológicos' not in insal_agents:
                if re.search(
                        r'\blixo\b|\bdejetos?\b|\bcoleta\s+de\s+lixo'
                        r'|\bres[ií]duos?\s+org|\bres[ií]duos?\s+s[oó]lid'
                        r'|\blimpeza\s+de\s+banheiro|\bhigieniza[çc][aã]o\s+de\s+banheiro'
                        r'|\bbanheiro[s]?\s+(?:de\s+uso\s+)?(?:público|coletivo)'
                        r'|\bhospital|\benferm|\bsangue|\bsecreções'
                        r'|\bpaciente|\bcontaminad',
                        ctx, re.IGNORECASE):
                    insal_agents.append('Agentes Biológicos')

            # Umidade: inferir apenas quando keywords ESPECÍFICAS aparecem perto de
            # "insalubre/insalubridade" (dentro de 300 chars).
            # Removidos: "água", "molhado", "úmido", "lavagem" — genéricos demais
            if 'Umidade' not in insal_agents:
                _umid_found = False
                for _um in re.finditer(r'insalubridade|insalubre', ctx, re.IGNORECASE):
                    _umid_ctx = ctx[max(0, _um.start()-100):min(len(ctx), _um.end()+300)]
                    if re.search(
                            r'\bencharcad|\bpoças?\b|\balagad'
                            r'|\blama\b|\bbarro\b|\besgoto\b'
                            r'|\bpiscina\b|\bchão\s+molhad',
                            _umid_ctx, re.IGNORECASE):
                        _umid_found = True
                        break
                if _umid_found:
                    insal_agents.append('Umidade')

        # ── ENQUADRAMENTO EXPLÍCITO (override) ──────────────────────────
        # Petições usam template genérico listando TODOS os agentes da NR15
        # ("como ruído, frio, agentes biológicos, produtos químicos, dentre
        # outras") mas depois especificam um enquadramento explícito:
        #   "o enquadramento se dá em virtude do(s) seguinte(s) exposição(ões):
        #    • Agentes químicos;
        #    • Agentes Biológicos;"
        #
        # Quando esse enquadramento existe, ele PREVALECE — os agentes do
        # template genérico são descartados e só os do enquadramento ficam.
        _enquadramento_match = re.search(
            r'enquadramento\s+(?:se\s+)?d[aá]\s+em\s+virtude'
            r'|enquadramento\s+(?:se\s+)?d[aá]\s+(?:pela|por|nos?\s+seguinte)'
            r'|enquadra(?:r?-se|mento)\s+conforme\s+anexos?\s+da\s+NR.?15',
            insal_text, re.IGNORECASE,
        )
        if _enquadramento_match:
            _enq_start = _enquadramento_match.end()
            _enq_block = insal_text[_enq_start:_enq_start + 800]
            _enq_agents = []

            if re.search(r'qu[ií]mic', _enq_block, re.IGNORECASE):
                _enq_agents.append('Químico')
            if re.search(r'biol[oó]g', _enq_block, re.IGNORECASE):
                _enq_agents.append('Biológico')
            if re.search(r'ru[ií]do', _enq_block, re.IGNORECASE):
                _enq_agents.append('Ruído')
            if re.search(r'\bcalor\b', _enq_block, re.IGNORECASE):
                _enq_agents.append('Calor')
            if re.search(r'radia[çc].*n[ãa]o.*ionizante', _enq_block, re.IGNORECASE):
                _enq_agents.append('Radiação Não Ionizante')
            elif re.search(r'radia[çc].*ionizante', _enq_block, re.IGNORECASE):
                _enq_agents.append('Radiação Ionizante')
            if re.search(r'vibra', _enq_block, re.IGNORECASE):
                _enq_agents.append('Vibrações')
            if re.search(r'\bfrio\b', _enq_block, re.IGNORECASE):
                _enq_agents.append('Frio')
            if re.search(r'umidade', _enq_block, re.IGNORECASE):
                _enq_agents.append('Umidade')
            if re.search(r'poeira', _enq_block, re.IGNORECASE):
                _enq_agents.append('Poeira')

            if _enq_agents:
                log.info('Enquadramento explícito NR15: %s (override de %d agentes genéricos)',
                         ', '.join(_enq_agents), len(insal_agents))
                insal_agents = _enq_agents

    # ── Periculosidade ────────────────────────────────────────────────────────
    if buscar_peric:
        for m in re.finditer(r'periculosidade', text, re.IGNORECASE):
            start = max(0, m.start() - 300)
            end   = min(len(text), m.end() + 8000)  # 8000: janela ampla consistente com insalubridade
            peric_parts.append(text[start:end])

        # Fallback análogo ao de insalubridade: sempre que PPP/laudo mencionar
        # periculosidade, append seu conteúdo ao texto de análise.
        if ppp_text and re.search(r'periculosidade', ppp_text, re.IGNORECASE):
            peric_parts.append(ppp_text[:_MAX_PPP_CHARS])

        peric_text = unicodedata.normalize('NFC', '\n'.join(peric_parts))

        # Buscar agentes NR-16 também no texto de insalubridade, pois muitos
        # PDFs mencionam "gerador", "GLP", "inflamável" perto de "insalubridade"
        # quando o pedido é misto (INS+PER) ou quando o perito precisa avaliar ambos.
        peric_search_text = peric_text + ('\n' + insal_text if buscar_insal and insal_parts else '')

        if re.search(
                r'seguran[çc]a\s+pessoal|seguran[çc]a\s+patrimon'
                r'|\bvigilante\b|\bvigilância\b'
                r'|segurança\s+(?:pessoal\s+ou\s+patrimonial)',
                peric_text, re.IGNORECASE):
            peric_agents.append('Segurança Pessoal/Patrimonial')
        if re.search(r'\bmotocicleta', peric_text, re.IGNORECASE):
            peric_agents.append('Motocicletas')
        if re.search(r'radia[çc][oõ]es?\s+ionizante|subst[aâ]ncias?\s+radioativ|\bradioativ',
                     peric_search_text, re.IGNORECASE):
            peric_agents.append('Radiações Ionizantes/Radioativas')

        # Gerador elétrico → Inflamáveis (risco por combustível/explosão, não eletricidade)
        # Quando o pedido é sobre gerador, a periculosidade é pela inflamabilidade
        # do combustível, NÃO pela energia elétrica gerada. Remove Energia Elétrica
        # do resultado para evitar classificação dupla incorreta.
        # Usa peric_search_text para capturar "gerador" mesmo quando aparece
        # apenas no contexto de insalubridade (pedidos mistos INS+PER).
        _RE_GERADOR = re.compile(
            r'\bgerador[es]?\b|\bmotor[es]?\s+gerador[es]?'
            r'|\bGMG\b'
            r'|\bcombust[ií]vel\s+(?:para\s+)?(?:\w+\s+){0,3}gerador'
            r'|\babastecimento\s+(?:do\s+)?gerador',
            re.IGNORECASE)
        if _RE_GERADOR.search(peric_search_text):
            if 'Inflamáveis' not in peric_agents:
                peric_agents.append('Inflamáveis')
            # Suprimir Energia Elétrica: para gerador, é falso positivo
            if 'Energia Elétrica' in peric_agents:
                peric_agents.remove('Energia Elétrica')

        # GLP / gás liquefeito → Inflamáveis
        # Usa peric_search_text para capturar GLP mesmo em contexto de insalubridade
        if re.search(
                r'\bGLP\b|\bgás\s+(?:GLP|liquefeito|inflamável|butano|propano)'
                r'|\bcilindro[s]?\s+(?:de\s+)?gás'
                r'|\bempilhadeira[s]?\s+(?:\w+\s+){0,4}(?:gás|GLP)',
                peric_search_text, re.IGNORECASE):
            if 'Inflamáveis' not in peric_agents:
                peric_agents.append('Inflamáveis')

        # Inflamáveis genéricos: buscar no texto completo (não só peric_text)
        if re.search(r'\binflam[aá]v[eé]|\binflamavel', peric_search_text, re.IGNORECASE):
            if 'Inflamáveis' not in peric_agents:
                peric_agents.append('Inflamáveis')

        # Explosivos: buscar no texto completo
        if re.search(r'\bexplosiv', peric_search_text, re.IGNORECASE):
            if 'Explosivos' not in peric_agents:
                peric_agents.append('Explosivos')

        # Eletricidade: buscar no texto completo (mas não duplicar)
        if re.search(
                r'energia\s+el[eé]trica|choque\s+el[eé]tric|risco\s+el[eé]tric'
                r'|\beletricidade\b|\bel[eé]trica\b',
                peric_search_text, re.IGNORECASE):
            if 'Energia Elétrica' not in peric_agents:
                peric_agents.append('Energia Elétrica')

    # ── Normalização de nomes + sanitização ──
    _AGENT_NORM = {
        # Insalubridade
        'Agentes Químicos': 'Químico',
        'Agentes Biológicos': 'Biológico',
        'Radiações Não Ionizantes': 'Radiação Não Ionizante',
        'Radiações Ionizantes': 'Radiação Ionizante',
        # Periculosidade
        'Radiações Ionizantes/Radioativas': 'Radiação Ionizante',
    }
    insal_agents = [_AGENT_NORM.get(a, a) for a in insal_agents]
    peric_agents = [_AGENT_NORM.get(a, a) for a in peric_agents]
    # Rejeitar qualquer "agente" que seja uma data (bug de parsing)
    insal_agents = [a for a in insal_agents if not re.match(r'\d{2}/\d{2}/\d{4}', a)]
    peric_agents = [a for a in peric_agents if not re.match(r'\d{2}/\d{2}/\d{4}', a)]

    # ── Pós-processamento: reclassificar agentes NR-16 que caíram no INS ──
    # Agentes que são exclusivamente de periculosidade (NR-16) e NUNCA
    # devem ficar no campo de insalubridade:
    _NR16_AGENTS = {'Gerador', 'GLP', 'Inflamáveis', 'Explosivos',
                    'Energia Elétrica', 'Eletricidade',
                    'Segurança Pessoal/Patrimonial', 'Motocicletas'}
    # Termos que indicam NR-16 mesmo quando misturados no texto de INS
    _NR16_KEYWORDS = {
        'Gerador': 'Inflamáveis',
        'GLP': 'Inflamáveis',
        'Eletricidade': 'Energia Elétrica',
    }
    moved = []
    for agent in list(insal_agents):
        if agent in _NR16_AGENTS:
            insal_agents.remove(agent)
            # Mapear para o nome correto de PER se necessário
            peric_name = _NR16_KEYWORDS.get(agent, agent)
            if peric_name not in peric_agents:
                peric_agents.append(peric_name)
            moved.append(f'{agent}→{peric_name}')
    if moved:
        log.info('Reclassificados INS→PER: %s', ", ".join(moved))

    return {
        'insalubridade': ' | '.join(insal_agents),
        'periculosidade': ' | '.join(peric_agents),
    }
