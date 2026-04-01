#!/usr/bin/env python3
"""
Sistema de Extração — Processos Trabalhistas
Versão 2.3 — Pipeline guiado por SUMÁRIO + incremental + paralelo

Uso:
  python3 extract_final.py           # processa apenas novos processos
  python3 extract_final.py --all     # força reprocessamento de todos
  python3 extract_final.py --file Processo_XXXXX   # reprocessa arquivo específico

Otimização: usa o SUMÁRIO do PDF (últimas ~5 páginas) para identificar
os documentos por ID e tipo, e processa APENAS as páginas relevantes.
Processamento incremental + paralelo para alta escala (800+ processos).

Redução típica: ~170 páginas → ~30-60 páginas processadas por processo.
"""
import os, re, json, sys, time, unicodedata
from datetime import datetime
from dateutil.relativedelta import relativedelta
from multiprocessing import Pool, cpu_count

# ─── Imports from utils package (Step 1 of modular extraction refactoring) ───
# These re-import utility functions/constants that are also defined locally below.
# In a future step, the local definitions will be removed and only these imports
# will remain. For now, the local definitions still take precedence.
from utils.text import clean as _u_clean, fmt as _u_fmt, normalize_date as _u_normalize_date
from utils.cnpj import _validate_cnpj as _u_validate_cnpj, _cnpj_find_all as _u_cnpj_find_all
from utils.dates import MONTHS_PT as _u_MONTHS_PT, parse_dmy as _u_parse_dmy, minus5 as _u_minus5
from utils.regex_patterns import (
    _MAX_PPP_CHARS as _u_MAX_PPP_CHARS,
    _RE_PPP_PERIGOS as _u_RE_PPP_PERIGOS,
    _RE_PPP_GRUPO as _u_RE_PPP_GRUPO,
    _RE_PPP_ENUM_F as _u_RE_PPP_ENUM_F,
    _RE_PPP_ENUM_Q as _u_RE_PPP_ENUM_Q,
    _RE_PPP_ENUM_B as _u_RE_PPP_ENUM_B,
    _RE_PPP_RISCO as _u_RE_PPP_RISCO,
    _RE_PPP_ABSENT as _u_RE_PPP_ABSENT,
    _RE_PPP_FATOR as _u_RE_PPP_FATOR,
    _RE_PPP_RU as _u_RE_PPP_RU,
    _RE_PPP_CALOR as _u_RE_PPP_CALOR,
    _RE_PPP_FRIO as _u_RE_PPP_FRIO,
    _RE_PPP_UMIDADE as _u_RE_PPP_UMIDADE,
    _RE_PPP_VIBRA as _u_RE_PPP_VIBRA,
    _RE_PPP_IONIZ as _u_RE_PPP_IONIZ,
    _RE_PPP_NAO_IONIZ as _u_RE_PPP_NAO_IONIZ,
    _RE_PPP_NOCIVA_RU as _u_RE_PPP_NOCIVA_RU,
    _RE_PPP_NOCIVA_CA as _u_RE_PPP_NOCIVA_CA,
    _RE_PPP_NOCIVA_QU as _u_RE_PPP_NOCIVA_QU,
)

def _load_learned_patterns(numero):
    """Carrega patterns aprendidos do TRT Profile para este processo."""
    try:
        from trt_profiler import extract_trt_code, load_profile
        trt_code = extract_trt_code(numero)
        if not trt_code:
            return {}
        profile = load_profile(trt_code)
        if not profile:
            return {}
        return profile.get("learned_patterns", {})
    except Exception:
        return {}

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

MONTHS_PT = {
    'janeiro': 1, 'fevereiro': 2, 'março': 3, 'marco': 3,
    'abril': 4, 'maio': 5, 'junho': 6, 'julho': 7, 'agosto': 8,
    'setembro': 9, 'outubro': 10, 'novembro': 11, 'dezembro': 12
}

# Categorias internas de documentos
TIPO_CAPA        = 'capa'
TIPO_PETICAO     = 'peticao'
TIPO_ATA         = 'ata'
TIPO_INTIMACAO   = 'intimacao'
TIPO_PPP         = 'ppp'
TIPO_CONTESTACAO = 'contestacao'
TIPO_DESPACHO    = 'despacho'
TIPO_IGNORAR     = 'ignorar'

def _cat_tipo(texto_tipo):
    """Mapeia o texto do SUMÁRIO para uma categoria interna."""
    t = texto_tipo.lower()
    if re.search(r'peti[çc][aã]o\s+inicial', t):
        return TIPO_PETICAO
    if re.search(r'ata\s+da?\s+audi[êe]ncia', t):
        return TIPO_ATA
    if re.search(r'intima[çc][aã]o|notifica[çc][aã]o', t):
        return TIPO_INTIMACAO
    if re.search(r'perfil\s+profissiogr[áa]fico|ltcat|ghe\b|laudo\s+t[eé]cn'
                 r'|\bpgr\b|programa.{0,30}gerenciamento.{0,30}risco'
                 r'|\bpcmso\b|laudo\s+ergon[oô]mic', t):
        return TIPO_PPP
    if re.search(r'contesta[çc][aã]o', t):
        return TIPO_CONTESTACAO
    if re.search(r'despacho|decis[aã]o\s+interlocut[oó]ria|decis[aã]o\s+judicial', t):
        return TIPO_DESPACHO
    return TIPO_IGNORAR

# ─────────────────────────────────────────────────────────────────────────────
# LEITURA DE ARQUIVOS
# ─────────────────────────────────────────────────────────────────────────────
def read_txt(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return ''

def read_full(base_name):
    """
    Lê o texto do processo.
    Prioridade: Dados/txt/ (novo pipeline) → concat txt_first + txt_last (legado).
    Retorna (texto, modo) onde modo é 'full' ou 'legacy'.
    """
    full_path = f'Dados/txt/{base_name}.txt'
    if os.path.exists(full_path):
        return read_txt(full_path), 'full'
    first = read_txt(f'txt_first/{base_name}.txt')
    last  = read_txt(f'txt_last/{base_name}.txt')
    return first + '\x0c' + last, 'legacy'

# ─────────────────────────────────────────────────────────────────────────────
# PARSE DO SUMÁRIO
# ─────────────────────────────────────────────────────────────────────────────
def parse_sumario_full(full_text):
    """
    Extrai o mapeamento completo do SUMÁRIO: {id_hash -> {categoria, data, descricao}}.

    Usado para extração incremental: comparar doc_ids já processados com os novos.
    Retorna dict { '657ce56': {'cat': TIPO_PETICAO, 'data': '19/03/2025 14:31', 'desc': 'Petição Inicial'}, ... }
    """
    pages = full_text.split('\x0c')
    tail_pages = pages[-6:] if len(pages) >= 6 else pages
    tail = '\x0c'.join(tail_pages)

    sm = re.search(r'SUMÁRIO\s+Documentos', tail, re.IGNORECASE)
    if not sm:
        sm = re.search(r'Id\.\s+Data\s+da\s+Assinatura\s+Documento\s+Tipo', tail, re.IGNORECASE)
    if not sm:
        return {}

    sumario_text = tail[sm.start():]
    pattern = re.compile(
        r'([a-f0-9]{7})\s+'
        r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2})\s+'
        r'(.*?)(?=\n[a-f0-9]{7}\s|\Z)',
        re.DOTALL
    )

    result = {}
    for m in pattern.finditer(sumario_text):
        doc_id   = m.group(1)
        data     = m.group(2)
        raw_text = re.sub(r'\s+', ' ', m.group(3)).strip()
        result[doc_id] = {
            'cat': _cat_tipo(raw_text),
            'data': data,
            'desc': raw_text[:100],
        }
    return result


def parse_sumario(full_text):
    """
    Extrai o mapeamento {id_hash -> categoria} do SUMÁRIO do PDF.

    O SUMÁRIO fica nas últimas ~5 páginas (separadas por form feed \\x0c).
    Cada entrada: [ID_hex_7]  [DD/MM/YYYY HH:MM]  [nome]  [tipo]

    Retorna dict { '657ce56': TIPO_PETICAO, 'da43da2': TIPO_ATA, ... }
    """
    pages = full_text.split('\x0c')
    # Procurar nas últimas 6 páginas (onde sempre está o SUMÁRIO)
    tail_pages = pages[-6:] if len(pages) >= 6 else pages
    tail = '\x0c'.join(tail_pages)

    # Localizar cabeçalho do SUMÁRIO
    sm = re.search(r'SUMÁRIO\s+Documentos', tail, re.IGNORECASE)
    if not sm:
        sm = re.search(r'Id\.\s+Data\s+da\s+Assinatura\s+Documento\s+Tipo', tail, re.IGNORECASE)
    if not sm:
        return {}

    sumario_text = tail[sm.start():]

    # Cada entrada: ID (7 hex) + data + texto até o próximo ID
    pattern = re.compile(
        r'([a-f0-9]{7})\s+'
        r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2})\s+'
        r'(.*?)(?=\n[a-f0-9]{7}\s|\Z)',
        re.DOTALL
    )

    id_map = {}
    for m in pattern.finditer(sumario_text):
        doc_id   = m.group(1)
        raw_text = re.sub(r'\s+', ' ', m.group(3)).strip()
        id_map[doc_id] = _cat_tipo(raw_text)

    return id_map

# ─────────────────────────────────────────────────────────────────────────────
# FATIADOR DE DOCUMENTOS
# ─────────────────────────────────────────────────────────────────────────────
def split_by_documents(full_text, id_map, skip_ids=None):
    """
    Divide o texto em segmentos por categoria.

    Cada página (separada por \\x0c) é atribuída à categoria correspondente
    ao ID da assinatura eletrônica encontrada nela.

    Args:
        skip_ids: set de doc_ids já processados (para extração incremental).
                  Páginas pertencentes a esses IDs são ignoradas.

    Retorna dict { categoria: texto_concatenado }
    """
    skip_ids = skip_ids or set()
    SIG_RE = re.compile(
        r'Documento assinado eletronicamente[\s\S]{0,600}-\s*([a-f0-9]{7})',
        re.IGNORECASE
    )
    # Regex para inferir tipo pelo conteúdo quando ID não está no mapa
    INLINE_RE = {
        TIPO_PETICAO:     re.compile(r'peti[çc][aã]o\s+inicial', re.I),
        TIPO_ATA:         re.compile(r'ata\s+da?\s+audi[êe]ncia|ATA DE AUDI', re.I),
        TIPO_INTIMACAO:   re.compile(r'intima[çc][aã]o\s+ao\s+perito|laudo\s+pericial', re.I),
        TIPO_PPP:         re.compile(r'perfil\s+profissiogr|LTCAT\b|GHE\b', re.I),
        TIPO_CONTESTACAO: re.compile(r'contesta[çc][aã]o', re.I),
        TIPO_DESPACHO:    re.compile(r'DESPACHO|Decis[ãa]o\s+Interlocut[oó]ria', re.I),
    }

    pages = full_text.split('\x0c')
    buckets = {
        TIPO_CAPA: [], TIPO_PETICAO: [], TIPO_ATA: [],
        TIPO_INTIMACAO: [], TIPO_PPP: [], TIPO_CONTESTACAO: [],
        TIPO_DESPACHO: [],
    }
    # Tamanho acumulado por bucket (para cap do PPP sem alocar strings desnecessárias)
    bucket_sizes = {k: 0 for k in buckets}

    current_cat = TIPO_CAPA  # primeira página sem assinatura = capa

    for pg in pages:
        # O SUMÁRIO está sempre no final do PDF: ao encontrá-lo, podemos parar
        # — não há mais páginas de documentos após o índice.
        if re.search(r'SUMÁRIO\s+Documentos', pg, re.IGNORECASE):
            break
        if re.search(r'Id\.\s+Data\s+da\s+Assinatura', pg, re.IGNORECASE):
            break

        sigs = SIG_RE.findall(pg)
        if sigs:
            doc_id = sigs[-1]  # última assinatura da página
            # Extração incremental: pular documentos já processados
            if doc_id in skip_ids:
                current_cat = TIPO_IGNORAR
                continue
            if doc_id in id_map:
                cat = id_map[doc_id]
                if cat != TIPO_IGNORAR:
                    current_cat = cat
                # Se IGNORAR, mantém current_cat (pode ser multi-página do doc anterior)
                # Mas na verdade quer dizer "este doc é irrelevante" → não acumular
                if cat == TIPO_IGNORAR:
                    current_cat = TIPO_IGNORAR
            else:
                # ID não no SUMÁRIO → inferir pelo conteúdo
                inferred = None
                for cat_i, pat in INLINE_RE.items():
                    if pat.search(pg):
                        inferred = cat_i
                        break
                if inferred:
                    current_cat = inferred
                # else: manter categoria anterior (página interna de documento longo)
        else:
            # Sem assinatura: inferir ou manter
            for cat_i, pat in INLINE_RE.items():
                if pat.search(pg):
                    current_cat = cat_i
                    break

        if current_cat in buckets:
            # Cap PPP: parar de acumular após _MAX_PPP_CHARS para evitar
            # joinear blocos gigantes de LTCAT/GHE que não serão usados.
            if current_cat == TIPO_PPP and bucket_sizes[TIPO_PPP] >= _MAX_PPP_CHARS:
                pass  # bucket PPP cheio — descarta excedente
            else:
                buckets[current_cat].append(pg)
                bucket_sizes[current_cat] += len(pg)

    return {cat: '\n\x0c\n'.join(pgs)
            for cat, pgs in buckets.items()
            if pgs}

# ─────────────────────────────────────────────────────────────────────────────
# UTILITÁRIOS
# ─────────────────────────────────────────────────────────────────────────────
def fmt(dt):
    return dt.strftime('%d/%m/%Y') if dt else ''

def normalize_date(s):
    return s.strip().replace('.', '/')

def minus5(date_str):
    try:
        dt = datetime.strptime(date_str, '%d/%m/%Y')
        return fmt(dt - relativedelta(years=5))
    except Exception:
        return ''

def clean(s):
    return re.sub(r'\s+', ' ', s or '').strip()

def parse_dmy(day, month_str, year):
    mon = MONTHS_PT.get(month_str.lower().rstrip('ç').rstrip('c'))
    if not mon:
        mon = MONTHS_PT.get(month_str.lower())
    if mon:
        try:
            return fmt(datetime(int(year), mon, int(day)))
        except Exception:
            pass
    return ''

# ─────────────────────────────────────────────────────────────────────────────
# CAPA DO PROCESSO
# ─────────────────────────────────────────────────────────────────────────────
def _validate_cnpj(cnpj_raw):
    """Valida formato de CNPJ (XX.XXX.XXX/XXXX-XX) e retorna formatado, ou '' se inválido.
    Rejeita 13 dígitos (provável erro de OCR).
    """
    digits = re.sub(r'\D', '', cnpj_raw)
    if len(digits) == 13:
        return ''  # Reject 13-digit CNPJs — likely OCR error
    if len(digits) != 14:
        return ''
    return f'{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:14]}'


def _cnpj_find_all(text):
    """Encontra todos os CNPJs num texto com contexto (300 chars antes).
    Retorna lista de {'cnpj': str, 'context': str, 'pos': int}.
    """
    cnpj_pattern = re.compile(
        r'CNPJ(?:/MF)?\s*(?:(?:sob|de)\s+(?:o\s+)?)?(?:n[ºo°]?\s*\.?\s*)?[:\s]*'
        r'(\d{2}[.\s]?\d{3}[.\s]?\d{3}[/\\]\d{3,4}[-]?\d{2})',
        re.IGNORECASE
    )
    matches = []
    for m in cnpj_pattern.finditer(text):
        cnpj_fmt = _validate_cnpj(m.group(1))
        if not cnpj_fmt:
            continue
        start = max(0, m.start() - 300)
        context = text[start:m.start()]
        matches.append({'cnpj': cnpj_fmt, 'context': context, 'pos': m.start()})
    return matches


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
    matches_pet = _cnpj_find_all(pet_text) if pet_text else []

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
            fb_matches = _cnpj_find_all(fallback_src)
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
                fb_matches = _cnpj_find_all(fallback_src)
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


def extract_cover(text):
    r = {'numero_processo': '', 'reclamante': '', 'reclamada': '',
         'demais_reclamadas': '', 'data_autuacao': '', 'data_autuacao_menos5': '',
         'regiao_trt': '', 'valor_causa': ''}
    m = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', text)
    if m: r['numero_processo'] = m.group(1)
    m = re.search(r'RECLAMANTE[:\s]+([^\n]+)', text)
    if m: r['reclamante'] = clean(m.group(1))
    # Fallback: TRT15 / Ação Civil Pública usa AUTOR em vez de RECLAMANTE
    if not r['reclamante']:
        m = re.search(r'AUTOR[:\s]+([^\n]+)', text, re.IGNORECASE)
        if m: r['reclamante'] = clean(m.group(1))
    # Extrair TODAS as reclamadas; nomes podem ser multi-linha (legacy txt_first)
    # ou estarem em linhas indentadas (ex.: "  RECLAMADO: NOME\n  ADVOGADO:")
    # O \s* após \n permite capturar ambos os formatos (com ou sem indentação).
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

    return r

# ─────────────────────────────────────────────────────────────────────────────
# ATA DE AUDIÊNCIA
# ─────────────────────────────────────────────────────────────────────────────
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


# ─────────────────────────────────────────────────────────────────────────────
# ADVOGADOS E ASSISTENTES TÉCNICOS
# ─────────────────────────────────────────────────────────────────────────────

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


def extract_email_reclamante(peticao_text='', full_text=''):
    """Extrai email do reclamante da petição inicial.

    Busca padrões como:
      - "endereço eletrônico: email@dominio.com"
      - "e-mail: email@dominio.com" (próximo ao nome do reclamante)
      - "E-mail do reclamante: email@dominio.com"
    """
    for src in [peticao_text, full_text]:
        if not src:
            continue
        # Padrão 1a: "endereço eletrônico: email" (petição, sem intermediário)
        m = re.search(
            r'endere[çc]o\s+eletr[ôo]nico\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE)
        if m:
            return m.group(1).strip()
        # Padrão 1b: "endereço eletrônico da reclamante, e-mail: email"
        m = re.search(
            r'endere[çc]o\s+eletr[ôo]nico[^.]{0,60}?:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()
        # Padrão 2: "e-mail do reclamante: email"
        m = re.search(
            r'e-?\s*mail\s+d[oa]\s+reclamante\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE)
        if m:
            return m.group(1).strip()
        # Padrão 3: "E-mail do reclamante:" na ATA (texto completo)
        m = re.search(
            r'e-?\s*mail\s+d[oa]\s+reclamante\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ''


def extract_telefones_processo(peticao_text='', full_text=''):
    """Extrai telefones de partes e advogados mencionados na petição/ATA.

    Returns:
        dict: {'tel_reclamada_1': '', 'tel_reclamada_2': '', 'tel_escritorio': ''}
    """
    r = {}
    for src in [peticao_text, full_text]:
        if not src:
            continue
        # TELEFONE DA 1ª RECLAMADA: (11) 3812-5511 / (11) 3814-7810
        for m in re.finditer(
                r'TELEFONE\s+D[OA]\s+(\d[ªº]?\s+)?RECLAMAD[AO]\s*:\s*'
                r'([\d()\s./-]+)',
                src[:30000], re.IGNORECASE):
            key = f'tel_reclamada_{m.group(1).strip() if m.group(1) else "1"}'
            r[key] = m.group(2).strip()
        # TELEFONE DO ESCRITÓRIO: (11) 4747-2929
        m = re.search(
            r'TELEFONE\s+D[OA]\s+ESCRIT[ÓO]RIO\s*:\s*([\d()\s./-]+)',
            src[:30000], re.IGNORECASE)
        if m:
            r['tel_escritorio'] = m.group(1).strip()
        if r:
            break
    return r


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


def extract_emails(full_text, peticao='', ata='', intimacao=''):
    """Extrai emails relevantes para notificação (advogados, perito, assistente técnico).
    Exclui emails de sistema (automatico@trt, ajude4.0, naoresponder, etc.).
    Retorna emails únicos separados por '; '.
    """
    # Emails de sistema/ruído a descartar
    _NOISE = re.compile(
        r'automatico@trt|ajude\d|naoresponder|nao\.responder|nao_responder'
        r'|NAORESPONDER|assinaturadecontrato@|no.?reply|noreply'
        r'|notificac|certidao@|sigad@|pje@|protocolo@trt',
        re.IGNORECASE)

    all_emails = []
    # Prioridade: intimação > ATA > petição (para capturar emails de notificação)
    for src in [intimacao, ata, peticao, full_text]:
        if not src:
            continue
        found = re.findall(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', src)
        all_emails.extend(found)

    # Limpar artefatos do PJe: "email@dominio.BRTELEFONE" → "email@dominio.BR"
    # e "email@dominio.BRLocal" → "email@dominio.BR"
    cleaned_all = []
    for e in all_emails:
        # Remover sufixos grudados após TLD (.BR, .COM, etc.)
        e = re.sub(r'(\.[A-Za-z]{2,3})(TELEFONE|Local|ENDERE|Fls|MTB|DOU)\b.*', r'\1', e)
        cleaned_all.append(e)
    all_emails = cleaned_all

    # Deduplicar (case-insensitive), manter ordem de aparição, filtrar ruído
    seen = set()
    clean_emails = []
    for e in all_emails:
        key = e.lower()
        if key not in seen and not _NOISE.search(e):
            seen.add(key)
            clean_emails.append(e)

    return '; '.join(clean_emails[:15])  # cap 15 emails por processo


def _extract_cidade(endereco, ata_chunk='', peticao_chunk=''):
    """Extrai o município do endereço de perícia.
    Tenta, em ordem:
      1. 'cidade de X/SP' ou 'cidade de X'
      2. X/SP  (ex: 'Embu das Artes/SP')
      2b. CEP XXXXX, X/SP  (cidade após o CEP no mesmo campo)
      3. X – SP ou X - SP  (ex: 'Cajamar - SP')
      4. X, SP  (ex: 'Itapeví, SP')
      4b. X - São Paulo (estado por extenso)
      5. '- CIDADE' tudo-caps no final
      6. X antes de referência ao CEP
      7. Fim de string sem indicador de UF
      8. Jurisdição em ATA Prova Emprestada
      9. Scan de municípios conhecidos no endereço/ATA/petição (último recurso)
    """
    # Nomes de rua/logradouro/condomínio para evitar falso-positivo
    _NAO_CIDADE = re.compile(
        r'\b(?:Sala|Galpão|Galpao|Edif[ií]cio|Modulo|Módulo|Bloco|Setor|Quadra|Comp'
        r'|Lote|Loja|Empresarial|Condom[ií]nio|Condôminio|Polo|P[aá]tio|Torre|Andar'
        r'|Centro|Paineira|Parque|Mirante|Colina|Porto|Hub)\b',
        re.IGNORECASE)
    # Bairros/distritos conhecidos que NÃO são o município
    _ALIAS = {
        'Nova Itapevi': 'Itapevi', 'Jordanésia': 'Cajamar', 'Jordanesia': 'Cajamar',
        'Polvilho': 'Cajamar',
        # Distritos/bairros de São Paulo capital
        'Vila Paiva': 'São Paulo', 'Anhanguera': 'São Paulo',
        'Vila Guilherme': 'São Paulo', 'Jardim São Luís': 'São Paulo',
        'Lapa': 'São Paulo', 'Mooca': 'São Paulo', 'Penha': 'São Paulo',
        'Pinheiros': 'São Paulo', 'Santana': 'São Paulo', 'Santo Amaro': 'São Paulo',
        'São Miguel': 'São Paulo', 'Jabaquara': 'São Paulo', 'Ipiranga': 'São Paulo',
        'Itaquera': 'São Paulo', 'Capela do Socorro': 'São Paulo',
        'Campo Limpo': 'São Paulo', 'Ermelino Matarazzo': 'São Paulo',
        'Guaianases': 'São Paulo', 'Pirituba': 'São Paulo',
        'Perus': 'São Paulo',
        'Vila Mariana': 'São Paulo', 'Vila Prudente': 'São Paulo',
        'Cidade Tiradentes': 'São Paulo', 'Sapopemba': 'São Paulo',
        'Capão Redondo': 'São Paulo', 'Brasilândia': 'São Paulo',
        'Freguesia do Ó': 'São Paulo', 'Casa Verde': 'São Paulo',
        'Jaraguá': 'São Paulo', 'Mandaqui': 'São Paulo',
        'Sacomã': 'São Paulo', 'Vila Formosa': 'São Paulo',
    }

    # Municípios da Grande São Paulo/TRT2 — fallback de último recurso
    _MUNICIPIOS = [
        'Cajamar', 'Itapevi', 'Jandira', 'Barueri', 'Cotia', 'Santana de Parnaíba',
        'Embu das Artes', 'Embu-Guaçu', 'Carapicuíba', 'Osasco', 'Guarulhos',
        'Diadema', 'Santo André', 'São Bernardo do Campo', 'Mauá', 'Ribeirão Pires',
        'São Caetano do Sul', 'Mogi das Cruzes', 'Suzano', 'Itaquaquecetuba',
        'Poá', 'Ferraz de Vasconcelos', 'Guarujá', 'Santos', 'São Vicente',
        'Taubaté', 'Sorocaba', 'Campinas', 'São Paulo',
    ]

    def _normalize(city):
        city_clean = city.strip().title()
        # Match exato (não substring) para evitar "Campo Limpo" casar com "Campo Limpo Paulista"
        if city_clean in _ALIAS:
            return _ALIAS[city_clean]
        return city_clean

    def _cascade(txt):
        """Aplica os padrões 1-7 a um texto."""
        # 1. "cidade de X"
        m = re.search(
            r'cidade\s+de\s+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)(?:\s*/\s*SP|\s*[,.]|$)',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 2. X/SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*/\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 2b. CEP XXXXX, City/SP  (cidade fica depois do CEP na mesma linha)
        m = re.search(
            r'CEP[:\s]+\d{5}-?\d{3}[,\s]+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*/\s*SP\b',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 3. X – SP ou X - SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[-–]\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 4. X, SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*,\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 4b. X - São Paulo (estado por extenso)
        m = re.search(
            r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[-–/]\s*S[aã]o\s+Paulo\b',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 5. "- CIDADE" tudo-caps no final da string
        m = re.search(r'[-–]\s*([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ]{4,30})\s*$', txt.strip())
        if m: return _normalize(m.group(1))

        # 6. X imediatamente antes de referência ao CEP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[,–\-]\s*CEP\b', txt, re.IGNORECASE)
        if m:
            city_cand = m.group(1).strip()
            if not _NAO_CIDADE.search(city_cand):
                return _normalize(city_cand)

        # 7. Fim de string sem indicador de UF
        m = re.search(r'(?:^|[,;])\s*([A-Za-zÀ-ú][A-Za-zÀ-ú ]{3,30}?)\s*$', txt.strip())
        if m:
            city_cand = m.group(1).strip()
            if not _NAO_CIDADE.search(city_cand) and not re.search(r'\d', city_cand):
                return _normalize(city_cand)

        return ''

    # Aplicar cascata no endereço extraído
    if endereco:
        result = _cascade(endereco)
        if result:
            # Heurística: se resultado é bairro de SP e endereço menciona São Paulo, corrigir
            if result in _ALIAS and re.search(r'\bS[ãa]o\s+Paulo\b', endereco, re.IGNORECASE):
                result = _ALIAS[result]
            return result

    # 8. Jurisdição em ATA Prova Emprestada
    if ata_chunk:
        m = re.search(
            r'Jurisdi[çc][ãa]o\s+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)(?:\s+(?:Classe|A[çc][aã]o|\n)|$)',
            ata_chunk, re.IGNORECASE)
        if m:
            return _normalize(m.group(1))

    # 9. Scan de municípios conhecidos — último recurso
    # Busca no endereço primeiro, depois no trecho da ATA próximo ao endereço
    for source in [endereco or '', ata_chunk[:3000] if ata_chunk else '',
                   peticao_chunk[:5000] if peticao_chunk else '']:
        if not source:
            continue
        for mun in _MUNICIPIOS:
            if re.search(rf'\b{re.escape(mun)}\b', source, re.IGNORECASE):
                return _normalize(mun)

    return ''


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

    _RE_REDESIG = re.compile(
        r'[Rr]edesig[^\n]{0,120}?(?:para\s+o\s+dia\s+|para\s+)(\d{2}/\d{2}/\d{4})',
        re.IGNORECASE)
    m_prox = _RE_REDESIG.search(chunk)
    if m_prox:
        r['data_audiencia'] = m_prox.group(1)
        r['hora_audiencia'] = _extract_hora(chunk, m_prox.group(1))
    else:
        # Prioridade 2: qualquer audiência de instrução (incl. encerramento)
        # Captura padrão com possível quebra de linha antes de "para o dia":
        # Ex.: "Audiência de encerramento de instrução\npara o dia 13/03/2026"
        _RE_INSTRUCAO = re.compile(
            r'[Aa]udi[eê]ncia\s+de\s+(?:\w+\s+){0,3}instru[çc][aã]'
            r'[\s\S]{0,100}?para\s+o\s+dia\s+(\d{2}/\d{2}/\d{4})',
            re.IGNORECASE)
        m_inst = _RE_INSTRUCAO.search(chunk)
        if m_inst:
            r['data_audiencia'] = m_inst.group(1)
            r['hora_audiencia'] = _extract_hora(chunk, m_inst.group(1))
        else:
            # Prioridade 3: formato de videoconferência — sem "para o dia"
            # Ex.: "instrução por videoconferência'\ndesignada com sucesso para 20/03/2026 17:05"
            _RE_VCOF = re.compile(
                r'instru[çc][aã][\s\S]{0,120}?designada\s+com\s+sucesso\s+para\s+(\d{2}/\d{2}/\d{4})',
                re.IGNORECASE)
            for ck in chunks + [text[m.start():m.start()+3000]
                                 for m in re.finditer(r'ATA DE AUDI[ÊE]NCIA', text, re.IGNORECASE)
                                 if text[m.start():m.start()+3000] not in chunks]:
                m_vcof = _RE_VCOF.search(ck)
                if m_vcof:
                    r['data_audiencia'] = m_vcof.group(1)
                    r['hora_audiencia'] = _extract_hora(ck, m_vcof.group(1))
                    break
            if not r['data_audiencia']:
                # Prioridade 4: "prosseguirá em instrução PRESENCIAL no dia DD/MM/YY[YY]"
                # Ex.: "A audiência prosseguirá em instrução PRESENCIAL no dia 21/08/24 às 13h45"
                _RE_PROSSEG = re.compile(
                    r'prosseguir[áa]\s+em\s+instru[çc][aã][^\n]{0,120}?no\s+dia\s+(\d{2}/\d{2}/\d{2,4})',
                    re.IGNORECASE)
                m_pross = _RE_PROSSEG.search(chunk)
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
    m = re.search(r'[Ll]ocal da per[íi]cia[^:]*:\s*(.+?)' + _END_ADDR, chunk, re.DOTALL | re.IGNORECASE)
    if m:
        r['endereco_pericia'] = clean(m.group(1))
    else:
        m = re.search(r'[Ee]ndere[çc]o (?:da |para )?[Pp]er[íi]cia[^:]*:\s*(.+?)' + _END_ADDR, chunk, re.DOTALL | re.IGNORECASE)
        if m:
            r['endereco_pericia'] = clean(m.group(1))
        else:
            m = re.search(r'local da per[íi]cia[^:]*:\s*(.{10,300}?)(?:\n[A-Z]|Poderá)', chunk, re.DOTALL | re.IGNORECASE)
            if m: r['endereco_pericia'] = clean(m.group(1))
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

    return r

# ─────────────────────────────────────────────────────────────────────────────
# INTIMAÇÃO — data limite laudo
# ─────────────────────────────────────────────────────────────────────────────
def extract_intimacao(text):
    r = {'data_limite_laudo': ''}
    matches = list(re.finditer(
        r'(?:laudo pericial|laudo)\s+até o dia\s+(\d{2}/\d{2}/\d{4})', text, re.IGNORECASE))
    if matches:
        r['data_limite_laudo'] = matches[-1].group(1)
    return r

# ─────────────────────────────────────────────────────────────────────────────
# DESPACHO — fallbacks para local perícia, data limite, pedido, nomeação
# ─────────────────────────────────────────────────────────────────────────────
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


# ─────────────────────────────────────────────────────────────────────────────
# QUESITOS PERICIAIS
# ─────────────────────────────────────────────────────────────────────────────
def extract_quesitos(intimacao_text: str, full_text: str = '',
                     reclamante_name: str = '', reclamada_name: str = '',
                     contest_text: str = '') -> dict:
    """
    Extrai quesitos periciais do texto do processo, separando por parte.

    Retorna dict com chaves:
        'quesitos_reclamante': str  — quesitos formulados pelo reclamante
        'quesitos_reclamada':  str  — quesitos formulados pela reclamada
        'quesitos':            str  — todos formatados (legado, para compatibilidade)
    """
    # Normalizar texto fragmentado de PDF (ex: 'INSALUBRIDAD E' → 'INSALUBRIDADE')
    def _normalize_pdf(text):
        text = re.sub(r'([A-ZÁÉÍÓÚÂÊÔ])\n([A-ZÁÉÍÓÚÂÊÔ]{2,})', r'\1\2', text)
        text = re.sub(r'(?<=[A-ZÁÉÍÓÚÂÊÔ])\s(?=[A-ZÁÉÍÓÚÂÊÔ](?:\s|[^A-Za-záéíóú]))', '', text)
        text = re.sub(r'([a-záéíóúâêô])\s*\n\s*([a-záéíóúâêô])', r'\1\2', text)
        return text

    # Fontes a escanear em ordem de prioridade
    # Gap 7: contestação como source adicional (quesitos da reclamada frequentemente lá)
    sources = [_normalize_pdf(s) for s in [intimacao_text, contest_text, full_text] if s]

    # ── Padrão: cabeçalho de bloco de quesitos ────────────────────────────────
    _HEAD = re.compile(
        r'[-–]?\s*(?:DOS?\s+)?QUESITOS?\s*'
        r'(?:DE\s+(?:PERICULOSIDADE|INSALUBRIDADE|DOEN[ÇC]A|ACIDENTE|NR[-\s]\d+)'
        r'|(?:PARA\s+A\s+)?PER[IÍ]CIA\s+DE\s+(?:INSALUBRIDADE|PERICULOSIDADE)'
        r'|DO\s+(?:RECLAMANTE|AUTOR[A]?|JU[IÍ]Z[OA]?|MM\.?\s*JU[IÍ]Z|PERITO)'
        r'|DA\s+(?:RECLAMAD[AO]|EMPRESA|PARTE\s+R[EÉ]|AUTORA)'
        r'|AO\s+(?:PERITO|SR\.?\s*PERITO)'
        r'|FORMULADOS?\s+(?:PELO?|PELA?)\s+\w+'
        r'|PERICIAIS?'
        r'|T[ÉE]CNICOS?'
        r'|[-–]\s*(?:PERICULOSIDADE|INSALUBRIDADE)'
        r')?[:\s\-–]*$',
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

    # ── Padrão: item numerado ──────────────────────────────────────────────────
    _ITEM = re.compile(
        r'^\s*(?:(?:QUESITO\s+)?\d{1,3}\s*[\.\-–\):]|[a-z]\))\s+(.+)',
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
        r'|\x0c',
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
            if _HEAD.match(stripped) and re.search(r'quesito', stripped, re.I):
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
            if m_item:
                current_items.append(_clean_q(m_item.group(1)))
            elif current_items and len(stripped) > 4:
                last = current_items[-1]
                if not last.rstrip().endswith('?') and \
                        not re.match(r'^[A-ZÁÉÍÓÚ\s]{8,}$', stripped):
                    current_items[-1] = _clean_q(last + ' ' + stripped)

        if current_label and current_items:
            sections.setdefault(current_label, []).extend(current_items)

        return sections

    # ── Localizar TODAS as seções de quesitos no texto ────────────────────────
    all_sections: dict = {}

    for src in sources:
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
            r')\b'
            r'|^\s{10,}QUESITOS\s*$'
            r'|[-–]\s*QUESITOS\s+DO\s+JU[IÍ]ZO\s*[-–]',
            src, re.IGNORECASE | re.MULTILINE
        ):
            # Janela de 15k a partir de cada match
            window = src[m.start(): m.start() + 15_000]
            sections = _scan_block(window, src, m.start())
            for lbl, items in sections.items():
                all_sections.setdefault(lbl, []).extend(items)

        if all_sections:
            break

    # ── Busca reversa: últimas 50k chars (contestação/páginas finais) ──────
    if not all_sections.get('reclamada') and full_text and len(full_text) > 50_000:
        tail = full_text[-50_000:]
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
            # Posição real no full_text
            real_pos = len(full_text) - 50_000 + m.start()
            sections = _scan_block(window, full_text, real_pos)
            for lbl, items in sections.items():
                # Se está nas páginas finais e não foi atribuído → provavelmente reclamada
                if lbl == 'geral' and not all_sections.get('reclamada'):
                    # Verificar contexto: se está após CONTESTAÇÃO ou nome da reclamada
                    ctx_antes = full_text[max(0, real_pos - 5000):real_pos].lower()
                    if 'contestação' in ctx_antes or 'contestacao' in ctx_antes or \
                       (reclamada_name and reclamada_name.lower().split()[0] in ctx_antes):
                        lbl = 'reclamada'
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
    for lbl in ['Insalubridade', 'Periculosidade', 'Doença/Acidente',
                'Perito', 'Quesitos']:
        items = all_sections.get(lbl, [])
        if not items:
            continue
        # Se já temos quesitos classificados, atribuir à parte que ainda não tem
        if rte_items and not rda_items:
            rda_items.extend(items)
        elif rda_items and not rte_items:
            rte_items.extend(items)
        elif not rte_items and not rda_items:
            rte_items.extend(items)  # default: atribuir ao reclamante
        # Se ambos já têm, não duplicar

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


# ─────────────────────────────────────────────────────────────────────────────
# AGENTES — insalubridade e periculosidade
# ─────────────────────────────────────────────────────────────────────────────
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

    # ── Periculosidade ────────────────────────────────────────────────────────
    if buscar_peric:
        for m in re.finditer(r'periculosidade', text, re.IGNORECASE):
            start = max(0, m.start() - 300)
            end   = min(len(text), m.end() + 8000)  # 8000: janela ampla consistente com insalubridade
            peric_parts.append(text[start:end])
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
        print(f'    ℹ Reclassificados INS→PER: {", ".join(moved)}')

    return {
        'insalubridade': ' | '.join(insal_agents),
        'periculosidade': ' | '.join(peric_agents),
    }

# ─────────────────────────────────────────────────────────────────────────────
# CTPS DIGITAL — fonte prioritária para admissão/demissão
# ─────────────────────────────────────────────────────────────────────────────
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


# ─────────────────────────────────────────────────────────────────────────────
# DADOS EMPREGATÍCIOS
# ─────────────────────────────────────────────────────────────────────────────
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
            r'admitid[ao][^.]{0,100}?(\d{2}[./]\d{2}[./]\d{4})',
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
            r'admitid[ao][^.]{0,100}?em\s+(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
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
        (r'(?:admitid[ao]|contratad[ao]|exerc\w+|trabalh\w+)[^.]{0,80}?como\s*["\u201C\u201c]([^"\u201D\u201d]{3,60}?)["\u201D\u201d]', txt_n),
        (r'admitid[ao][^.]{0,100}?fun[çc][aã]o\s+de\s+([^,;(\n]{3,60}?)(?=[,;(\n])', txt_n),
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

# ─────────────────────────────────────────────────────────────────────────────
# PIPELINE PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────
def process_file(base_name, perito_name=''):
    """
    Processa um processo judicial com pipeline guiado por SUMÁRIO.

    Fluxo otimizado:
      1. Ler texto completo (Dados/txt/) ou concat txt_first+txt_last (legado)
      2. parse_sumario() → mapeia IDs → categorias de documento
      3. split_by_documents() → roteia cada página para a categoria correta
      4. Identificar perícia do perito logado (quando há múltiplos peritos)
      5. Extrações direcionadas: cada função recebe apenas o texto relevante

    Fallback (SUMÁRIO ausente ou malformado):
      Usa heurística de posição no texto concatenado.

    Args:
        base_name: nome do arquivo sem extensão
        perito_name: nome do perito logado (para filtrar perícia em docs multi-perito)
    """
    full_text, mode = read_full(base_name)

    # ── Fase 0: Carregar TRT Profile (se disponível) ──────────────────────────
    _trt_profile = None
    try:
        from trt_profiler import extract_trt_code, load_profile, analyze_and_save
        # Tentar detectar TRT do número do processo (pode falhar se número não foi extraído ainda)
        _pre_numero = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}', full_text[:5000])
        if _pre_numero:
            _trt_code = f"TRT{int(_pre_numero.group(1))}"
            _trt_profile = load_profile(_trt_code)
            if not _trt_profile:
                # TRT novo — criar profile automaticamente
                print(f'    [TRT] Novo TRT detectado: {_trt_code} — criando profile...')
                _trt_profile = analyze_and_save([full_text], _trt_code)
    except Exception as _e:
        pass  # Profile é opcional; extração funciona sem ele

    # ── Fase 1: Parse do SUMÁRIO ───────────────────────────────────────────────
    id_map     = parse_sumario(full_text)
    sumario_ok = len(id_map) >= 3
    # Guardar doc_ids para extração incremental futura
    _doc_ids_processados = list(id_map.keys()) if sumario_ok else []

    # ── Fase 2: Roteamento de segmentos ───────────────────────────────────────
    if sumario_ok:
        segs           = split_by_documents(full_text, id_map)
        capa_text      = segs.get(TIPO_CAPA, '')       or full_text[:3000]
        peticao_text   = segs.get(TIPO_PETICAO, '')
        ata_text       = segs.get(TIPO_ATA, '')
        intimacao_text = segs.get(TIPO_INTIMACAO, '')
        ppp_text       = segs.get(TIPO_PPP, '')
        contest_text   = segs.get(TIPO_CONTESTACAO, '')
        despacho_text  = segs.get(TIPO_DESPACHO, '')
    else:
        print(f'    [AVISO] SUMÁRIO não encontrado — método legado ({mode})')
        n = len(full_text)
        capa_text      = full_text[:3000]
        peticao_text   = full_text[:int(n * 0.50)]
        ata_text       = full_text[int(n * 0.50):]
        intimacao_text = full_text[int(n * 0.50):]
        ppp_text       = full_text
        contest_text   = ''
        despacho_text  = ''

    # ── Fase 3: Extrações direcionadas ────────────────────────────────────────
    cover  = extract_cover(capa_text)
    numero = cover['numero_processo']

    # ── Patterns aprendidos do TRT Profile ──────────────────────────────
    _learned = _load_learned_patterns(numero)

    # ── Fase 3.0: Base Matcher — pré-carregar dados conhecidos ────────────
    # Cruzar reclamante/reclamada com a base ANTES das extrações pesadas.
    # Se a empresa já está cadastrada com CNPJ/ramo/cidade, não precisa
    # re-extrair do PDF. Se o advogado já tem OAB/email, pula a busca.
    _base_data = {}
    try:
        from base_matcher import match_empresa, match_reclamante, match_advogado
        # Match empresa pela reclamada extraída da capa
        if cover.get('reclamada'):
            _emp_match = match_empresa(cover['reclamada'])
            if _emp_match:
                _base_data['empresa'] = _emp_match
                print(f'    [BASE] Empresa conhecida: {_emp_match.get("nome", "")[:30]}'
                      f' (cnpj={_emp_match.get("cnpj") or "-"})')
        # Match reclamante
        if cover.get('reclamante'):
            _rec_match = match_reclamante(cover['reclamante'])
            if _rec_match:
                _base_data['reclamante'] = _rec_match
    except Exception:
        pass  # Base matcher é opcional

    # ── Fase 3.1: Identificar perícia do perito logado ──────────────────────
    # Quando há múltiplos peritos no processo (ex: Segurança + Saúde),
    # filtrar para extrair apenas dados relevantes à perícia do perito logado.
    cover_peritos = extract_cover_peritos(capa_text)
    is_multi_perito = len(cover_peritos) > 1
    perito_info = None  # dict com {nome, tipo, email} do perito logado
    perito_tipo = ''    # tipo de perícia do perito logado
    peritos_nomeados = []  # lista de peritos nomeados com tipo

    if perito_name and is_multi_perito:
        # Extrair nomeações da ata (com tipo de perícia associado)
        peritos_nomeados = extract_peritos_nomeados(
            ata_text if ata_text else full_text, full_text)
        # Gap 8: buscar nomeações também no despacho
        if despacho_text:
            peritos_despacho = extract_peritos_nomeados(despacho_text, '')
            seen_nomes = {p['nome'].upper() for p in peritos_nomeados}
            for p in peritos_despacho:
                if p['nome'].upper() not in seen_nomes:
                    peritos_nomeados.append(p)
                    seen_nomes.add(p['nome'].upper())
        perito_info = match_perito(perito_name, peritos_nomeados)
        if perito_info:
            perito_tipo = perito_info['tipo']
            print(f'    [PERITO] {perito_name} → {perito_tipo} (multi-perito: {len(cover_peritos)})')
        else:
            # Perito logado não encontrado nas nomeações → verificar se está na capa
            if match_perito_in_cover(perito_name, cover_peritos):
                print(f'    [PERITO] {perito_name} na capa mas tipo não identificado na ata')
            else:
                print(f'    [PERITO] {perito_name} NÃO encontrado neste processo')
    elif perito_name and not is_multi_perito:
        # Perito único → toda a perícia é dele (não precisa filtrar)
        perito_tipo = ''

    # Ata: seção dedicada, fallback texto completo
    ata = extract_ata(ata_text if ata_text else full_text, numero)
    if not ata['data_audiencia'] and ata_text:
        ata = extract_ata(full_text, numero)

    # Intimação: seção dedicada, fallback texto completo
    intim = extract_intimacao(intimacao_text if intimacao_text else full_text)
    if not intim['data_limite_laudo'] and intimacao_text:
        intim = extract_intimacao(full_text)

    # Despacho: extrair dados de fallback (Gaps 4, 5, 6, 8)
    despacho = extract_despacho(despacho_text)

    # Gap 4: Local perícia — fallback Despacho → Intimação
    if not ata['endereco_pericia'] and despacho['endereco_pericia']:
        ata['endereco_pericia'] = despacho['endereco_pericia']
    # Fallback: buscar LOCAL DA PERÍCIA em intimação E texto completo
    if not ata['endereco_pericia']:
        for fallback_src in [intimacao_text, full_text]:
            if not fallback_src:
                continue
            for pat in [
                r'local\s+(?:da\s+)?per[íi]cia[^:]*:\s*(.+?)(?=\n\n|\nPrazo|\nDocumento|\nPoderá)',
                r'endere[çc]o\s+(?:da\s+|para\s+)?per[íi]cia[^:]*:\s*(.+?)(?=\n\n|\nPrazo|\nDocumento)',
            ]:
                m = re.search(pat, fallback_src, re.DOTALL | re.IGNORECASE)
                if m:
                    ata['endereco_pericia'] = clean(m.group(1))
                    if ata['endereco_pericia']:
                        ata['endereco_pericia'] = re.sub(r'(\d{5})-\s+(\d{3})', r'\1-\2', ata['endereco_pericia'])
                    break
            if ata['endereco_pericia']:
                break

    # Gap 5: Data limite laudo — fallback Despacho
    if not intim['data_limite_laudo'] and despacho['data_limite_laudo']:
        intim['data_limite_laudo'] = despacho['data_limite_laudo']

    # Gap 6: Pedido — fallback Petição → Despacho, E augmentar quando incompleto
    pet_check = peticao_text if peticao_text else ''
    if not ata['pedido_ata']:
        # Tentar na petição inicial primeiro
        pedidos_pet = []
        if re.search(r'insalubridade', pet_check, re.IGNORECASE):
            pedidos_pet.append('Insalubridade')
        if re.search(r'periculosidade', pet_check, re.IGNORECASE):
            pedidos_pet.append('Periculosidade')
        if pedidos_pet:
            ata['pedido_ata'] = ' e '.join(pedidos_pet)
        # Se petição também não trouxe, tentar despacho
        elif despacho['pedido_despacho']:
            ata['pedido_ata'] = despacho['pedido_despacho']
    else:
        # Augmentar: ATA trouxe pedido parcial, verificar se petição menciona mais
        # Exigir pedido EXPLÍCITO (não "e/ou" genérico) para augmentar
        _pedido_lower = ata['pedido_ata'].lower()
        if 'periculosidade' not in _pedido_lower and pet_check:
            # Buscar menções de periculosidade que NÃO sejam "e/ou periculosidade"
            _peric_matches = list(re.finditer(r'periculosidade', pet_check, re.IGNORECASE))
            _peric_explicit = False
            for _pm in _peric_matches:
                _pctx = pet_check[max(0, _pm.start()-30):_pm.start()].lower()
                if 'e/ou' not in _pctx:
                    _peric_explicit = True
                    break
            if _peric_explicit:
                ata['pedido_ata'] += ' e Periculosidade'
        if 'insalubridade' not in _pedido_lower and pet_check:
            _insal_matches = list(re.finditer(r'insalubridade', pet_check, re.IGNORECASE))
            _insal_explicit = False
            for _im in _insal_matches:
                _ictx = pet_check[max(0, _im.start()-30):_im.start()].lower()
                if 'e/ou' not in _ictx:
                    _insal_explicit = True
                    break
            if _insal_explicit:
                ata['pedido_ata'] = 'Insalubridade e ' + ata['pedido_ata']

    # Determinar quais agentes buscar.
    # Se é multi-perito e sabemos o tipo do perito logado, restringir busca:
    #   - Perito de Segurança (insalubridade/periculosidade) → buscar apenas esses
    #   - Perito de Saúde (doença profissional) → não buscar insalubridade/periculosidade
    #     (esses campos serão preenchidos pelo outro perito)
    if perito_tipo:
        tipo_upper = perito_tipo.upper()
        if 'DOEN' in tipo_upper:
            # Perito de saúde → NÃO buscar insalubridade/periculosidade
            buscar_insal = False
            buscar_peric = False
        elif 'INSALUBRIDADE' in tipo_upper:
            buscar_insal = True
            buscar_peric = False
        elif 'PERICULOSIDADE' in tipo_upper:
            buscar_insal = False
            buscar_peric = True
        else:
            # Tipo desconhecido → buscar tudo (fallback seguro)
            buscar_insal = buscar_peric = True
    else:
        # Perito único ou tipo não identificado → lógica original (ATA-first)
        pedido_ata = ata['pedido_ata']
        if pedido_ata:
            buscar_insal = 'insalubridade' in pedido_ata.lower()
            buscar_peric = 'periculosidade' in pedido_ata.lower()
        else:
            # ATA sem pedido → verificar petição como fallback
            pet_check    = peticao_text if peticao_text else full_text[:50000]
            buscar_insal = bool(re.search(r'insalubridade', pet_check, re.IGNORECASE))
            buscar_peric = bool(re.search(r'periculosidade', pet_check, re.IGNORECASE))
            if not buscar_insal and not buscar_peric:
                # Nem ATA nem petição mencionam — buscar tudo (fallback seguro)
                buscar_insal = buscar_peric = True

    # Agentes: petição + PPP separados, guiados pela validação ATA-first
    agents = extract_agents(
        peticao_text if peticao_text else full_text,
        ppp_text,
        buscar_insal=buscar_insal,
        buscar_peric=buscar_peric,
    )

    # ── Emprego: CTPS (verdade) → TRCT (fallback datas) → petição (só cargo) ──
    _reclamada = cover['reclamada']

    # 1. CTPS Digital: fonte PRIMÁRIA para cargo + datas
    ctps = extract_ctps(full_text, reclamada_name=_reclamada)
    emp = {'ocupacao': '', 'data_admissao': '', 'data_demissao': '',
           'cargo2': '', 'data_mudanca_cargo2': '',
           'cargo3': '', 'data_mudanca_cargo3': ''}
    if ctps['data_admissao']:
        emp['data_admissao'] = ctps['data_admissao']
        emp['data_demissao'] = ctps['data_demissao']
    if ctps.get('ocupacao'):
        emp['ocupacao'] = ctps['ocupacao']

    # 2. TRCT / extract_employment: fallback para datas e cargo (se CTPS não trouxe)
    #    extract_employment busca TRCT, DADOS Admissão/Término, e patterns de contrato
    if not emp['data_admissao'] or not emp['data_demissao'] or not emp['ocupacao']:
        emp_pet = extract_employment(full_text, reclamada_name=_reclamada)
        if not emp['data_admissao'] and emp_pet['data_admissao']:
            emp['data_admissao'] = emp_pet['data_admissao']
        if not emp['data_demissao'] and emp_pet['data_demissao']:
            emp['data_demissao'] = emp_pet['data_demissao']
        # Cargo: só preencher se CTPS não trouxe
        if not emp['ocupacao'] and emp_pet['ocupacao']:
            emp['ocupacao'] = emp_pet['ocupacao']
        # Cargos extras (mudança de cargo)
        for ck in ['cargo2', 'data_mudanca_cargo2', 'cargo3', 'data_mudanca_cargo3']:
            if emp_pet.get(ck) and not emp.get(ck):
                emp[ck] = emp_pet[ck]

    # Contrato Vigente: se tem admissão mas não tem demissão, verificar
    # se o texto indica contrato aberto/vigente
    if emp['data_admissao'] and not emp['data_demissao']:
        _vigente_patterns = [
            r'\baberto\b', r'\bvigente\b', r'\batual\s+empregad',
            r'\bainda\s+(?:trabalha|empregad)', r'\bem\s+atividade\b',
            r'\bcontrato\s+(?:de\s+trabalho\s+)?(?:em\s+)?vigor',
        ]
        _is_vigente = any(
            re.search(p, full_text[:50000], re.IGNORECASE)
            for p in _vigente_patterns
        )
        if _is_vigente:
            emp['contrato_vigente'] = True

    # Pós-processamento endereço: fix OCR "S /n" → "S/n", trailing period
    if ata['endereco_pericia']:
        ata['endereco_pericia'] = re.sub(r'([Ss])\s+/', r'\1/', ata['endereco_pericia'])
        ata['endereco_pericia'] = ata['endereco_pericia'].rstrip('.')

    # Cidade: extrair do endereço de perícia; fallback no texto da ATA e petição
    cidade = _extract_cidade(ata['endereco_pericia'], ata_text, peticao_text)

    # Impugnação: data limite para impugnar o laudo (após entrega do laudo)
    impugnacao = extract_impugnacao(intimacao_text if intimacao_text else full_text)

    # Advogados: capa → petição → ATA
    advogados = extract_advogados(capa_text, peticao_text, ata_text)

    # Assistentes técnicos: ATA → texto completo
    assistentes = extract_assistentes_tecnicos(ata_text, full_text)

    # Emails: varrer todos os documentos, prioridade intimação > ATA > petição
    emails = extract_emails(
        full_text,
        peticao=peticao_text,
        ata=ata_text,
        intimacao=intimacao_text,
    )

    # Email do reclamante: campo dedicado
    email_reclamante = extract_email_reclamante(peticao_text, full_text)

    # Telefones do processo: reclamadas e escritório
    telefones = extract_telefones_processo(peticao_text, full_text)

    # Quesitos: intimação → contestação (Gap 7) → fallback texto completo
    quesitos_dict = extract_quesitos(
        intimacao_text if intimacao_text else '', full_text,
        reclamante_name=cover['reclamante'],
        reclamada_name=cover['reclamada'],
        contest_text=contest_text,
    )

    # CNPJ: base → extração do PDF
    demais_reclam = cover['demais_reclamadas'] or ata['demais_reclamadas']
    _emp = _base_data.get('empresa', {})
    if _emp.get('cnpj'):
        # Base já tem CNPJ — usar diretamente, pular regex pesado
        cnpjs = {'cnpj_reclamada': _emp['cnpj'], 'cnpj_demais_reclamadas': ''}
        print(f'    [BASE] CNPJ da base: {_emp["cnpj"]}')
    else:
        cnpjs = extract_cnpj(
            peticao_text if peticao_text else full_text,
            full_text,
            reclamada_name=cover['reclamada'],
            demais_reclamadas=demais_reclam,
            contest_text=contest_text,
            ppp_text=ppp_text,
        )

    # Ramo de atividade: base → PPP → petição → texto completo
    if _emp.get('ramo_atividade'):
        ramo = _emp['ramo_atividade']
    else:
        ramo = extract_ramo_atividade(ppp_text, peticao_text, full_text)

    # CNAE numérico: base → PPP → petição → texto completo
    if _emp.get('cnae'):
        cnae_code = _emp['cnae']
    else:
        cnae_code = extract_cnae_code(ppp_text, peticao_text, full_text)

    # ── Campos críticos: ausência INESPERADA merece revisão manual ───────────
    # Campos opcionais (ausência é normal em certos estágios):
    #   Cargo 2/3, Data Mudança, Hora Audiência, Demais Reclamadas,
    #   Data Limite Impugnação (só existe pós-laudo), Emails, Periculosidade
    _CRITICOS = [
        ('Número do Processo',             numero),
        ('Reclamante',                     cover['reclamante']),
        ('Reclamada',                      cover['reclamada']),
        ('Pedido (Ata de Audiência)',       ata['pedido_ata']),
        ('Endereço para Perícia',          ata['endereco_pericia']),
        ('Cargo',                          emp['ocupacao']),
        ('Data de Autuação',               cover['data_autuacao']),
        ('Data de Admissão',               emp['data_admissao']),
        ('Data de Demissão',               emp['data_demissao']),
        ('Insalubridade',                  agents['insalubridade']),
        ('Cidade',                         cidade),
        ('Data da Audiência de Instrução', ata['data_audiencia']),
    ]
    campos_faltando = [campo for campo, val in _CRITICOS if not val]

    # ── LLM Fallback: tentar recuperar campos faltantes via RAG + LLM ──────
    campos_recuperados_llm = {}
    if campos_faltando and not os.environ.get('SKIP_LLM'):
        try:
            from extract_llm import extrair_campos_faltantes
            print(f"  ⚡ {len(campos_faltando)} campos faltando → tentando RAG + LLM...")
            campos_recuperados_llm = extrair_campos_faltantes(
                numero, campos_faltando, texto_completo=full_text
            )
            if campos_recuperados_llm:
                # Mapear campos recuperados de volta para as variáveis
                _MAP_CAMPO = {
                    'Pedido (Ata de Audiência)': ('ata', 'pedido_ata'),
                    'Endereço para Perícia':     ('ata', 'endereco_pericia'),
                    'Cargo':                     ('emp', 'ocupacao'),
                    'Data de Autuação':          ('cover', 'data_autuacao'),
                    'Data de Admissão':           ('emp', 'data_admissao'),
                    'Data de Demissão':           ('emp', 'data_demissao'),
                    'Insalubridade':             ('agents', 'insalubridade'),
                    'Cidade':                    ('cidade', None),
                    'Data da Audiência de Instrução': ('ata', 'data_audiencia'),
                    'Reclamante':                ('cover', 'reclamante'),
                    'Reclamada':                 ('cover', 'reclamada'),
                }
                for campo, valor in campos_recuperados_llm.items():
                    target = _MAP_CAMPO.get(campo)
                    if target:
                        container, key = target
                        if container == 'ata':
                            ata[key] = valor
                        elif container == 'emp':
                            emp[key] = valor
                        elif container == 'cover':
                            cover[key] = valor
                        elif container == 'agents':
                            agents[key] = valor
                        elif container == 'cidade':
                            cidade = valor
                # Recalcular campos_faltando após recuperação
                _CRITICOS_POS = [
                    ('Número do Processo',             numero),
                    ('Reclamante',                     cover['reclamante']),
                    ('Reclamada',                      cover['reclamada']),
                    ('Pedido (Ata de Audiência)',       ata['pedido_ata']),
                    ('Endereço para Perícia',          ata['endereco_pericia']),
                    ('Cargo',                          emp['ocupacao']),
                    ('Data de Autuação',               cover['data_autuacao']),
                    ('Data de Admissão',               emp['data_admissao']),
                    ('Data de Demissão',               emp['data_demissao']),
                    ('Insalubridade',                  agents['insalubridade']),
                    ('Cidade',                         cidade),
                    ('Data da Audiência de Instrução', ata['data_audiencia']),
                ]
                campos_faltando_antes = len(campos_faltando)
                campos_faltando = [c for c, v in _CRITICOS_POS if not v]
                n_recuperados = campos_faltando_antes - len(campos_faltando)
                print(f"  ✓ LLM recuperou {n_recuperados}/{campos_faltando_antes} campos")
        except Exception as e:
            print(f"  ⚠ LLM fallback falhou: {e}")

    # ── Ajustar Pedido quando multi-perito ──────────────────────────────────
    # Se o perito logado é de Segurança (insalubridade/periculosidade),
    # o pedido deve refletir apenas o que é da responsabilidade dele.
    pedido_final = ata['pedido_ata']
    if perito_tipo:
        tipo_upper = perito_tipo.upper()
        if 'DOEN' in tipo_upper:
            pedido_final = 'Doença Profissional'
        elif 'INSALUBRIDADE' in tipo_upper and 'PERICULOSIDADE' not in tipo_upper:
            pedido_final = 'Insalubridade'
        elif 'PERICULOSIDADE' in tipo_upper and 'INSALUBRIDADE' not in tipo_upper:
            pedido_final = 'Periculosidade'
        # Se o tipo combina ambos (raro), manter o pedido_ata original

    # ── Normalização de casing para cargos ──────────────────────────────────
    _LOWER_WORDS_CARGO = {'de', 'do', 'da', 'dos', 'das', 'e', 'em', 'para', 'com'}

    def _normalize_cargo_case(cargo_str):
        """Normaliza casing de cargo: Title Case com preposições minúsculas."""
        if not cargo_str or not isinstance(cargo_str, str):
            return cargo_str or ''
        cargo_str = cargo_str.strip()
        if not cargo_str:
            return ''
        # Se já é mixed case (tem maiúsculas e minúsculas), preservar
        alpha = [c for c in cargo_str if c.isalpha()]
        if not alpha:
            return cargo_str
        has_lower = any(c.islower() for c in alpha)
        has_upper = any(c.isupper() for c in alpha)
        if has_lower and has_upper:
            return cargo_str  # Já formatado
        # Tudo MAIÚSCULO ou tudo minúsculo → normalizar
        words = cargo_str.split()
        result_words = []
        for i, w in enumerate(words):
            w_clean = w.strip('.,;:()-')
            if i > 0 and w_clean.lower() in _LOWER_WORDS_CARGO:
                result_words.append(w.lower())
            else:
                result_words.append(w.capitalize())
        return ' '.join(result_words)

    # ── Aplicar patterns aprendidos (Tier 1 self-learning) ──────────────
    _LEARNED_FIELD_MAP = {
        "cargo": ("ocupacao", emp),
        "cidade": (None, None),
        "endereco": ("endereco_pericia", ata),
        "pedido": ("pedido_ata", ata),
    }
    for campo_key, patterns in _learned.items():
        mapping = _LEARNED_FIELD_MAP.get(campo_key)
        if not mapping:
            continue
        dict_key, source_dict = mapping
        current_val = ""
        if source_dict and dict_key:
            current_val = source_dict.get(dict_key, "")
        elif campo_key == "cidade":
            current_val = cidade
        if current_val:
            continue
        for p in sorted(patterns, key=lambda x: x.get("validation_rate", 0), reverse=True):
            try:
                m = re.search(p["pattern"], full_text, re.IGNORECASE)
                if m:
                    learned_val = m.group(1).strip()
                    if len(learned_val) >= 3:
                        if source_dict and dict_key:
                            source_dict[dict_key] = learned_val
                        elif campo_key == "cidade":
                            cidade = learned_val
                        break
            except re.error:
                continue

    # ── Track field origins (extraction vs LLM) ─────────────────────────────
    _META_KEYS = {'campos_faltando', 'campos_recuperados_llm', 'Arquivo',
                  'multi_perito', 'perito_tipo', 'peritos_no_processo', 'campo_origem'}
    result = {
        'Arquivo':                        base_name,
        'Perito Responsável':             perito_name or '',
        'Número do Processo':             numero,
        'Região TRT':                     cover['regiao_trt'],
        'Vara':                           ata['vara'],
        'Reclamante':                     cover['reclamante'],
        'Reclamada':                      cover['reclamada'],
        'CNPJ Reclamada':                 cnpjs['cnpj_reclamada'],
        'Ramo de Atividade':              campos_recuperados_llm.get('Ramo de Atividade', ramo) if not ramo else ramo,
        'CNAE':                           cnae_code,
        'Demais Reclamadas':              cover['demais_reclamadas'] or ata['demais_reclamadas'],
        'CNPJ Demais Reclamadas':         cnpjs['cnpj_demais_reclamadas'],
        'Valor da Causa':                 cover['valor_causa'],
        'Data Limite Entrega Laudo':      intim['data_limite_laudo'],
        'Data Limite Impugnação':         impugnacao,
        'Pedido (Ata de Audiência)':      pedido_final,
        'Endereço para Perícia':          ata['endereco_pericia'],
        'Cargo':                          _normalize_cargo_case(emp['ocupacao']),
        'Cargo 2':                        _normalize_cargo_case(emp['cargo2']),
        'Data Mudança Cargo 2':           emp['data_mudanca_cargo2'],
        'Cargo 3':                        _normalize_cargo_case(emp['cargo3']),
        'Data Mudança Cargo 3':           emp['data_mudanca_cargo3'],
        'Data de Autuação':               cover['data_autuacao'],
        'Data Autuação (-5 anos)':        cover['data_autuacao_menos5'],
        'Data de Admissão':               emp['data_admissao'],
        'Data de Demissão':               emp['data_demissao'],
        'Insalubridade':                  agents['insalubridade'],
        'Periculosidade':                 agents['periculosidade'],
        'Cidade':                         cidade,
        'Data da Audiência de Instrução': ata['data_audiencia'],
        'Hora da Audiência':              ata['hora_audiencia'],
        'Juiz':                           ata['juiz'],
        'Emails':                         emails,
        'Email Reclamante':               email_reclamante,
        'Telefones':                      telefones,
        'Quesitos Reclamante':            quesitos_dict['quesitos_reclamante'],
        'Quesitos Reclamada':             quesitos_dict['quesitos_reclamada'],
        'Quesitos Juízo':                 quesitos_dict.get('quesitos_juizo', ''),
        'Quesitos':                       quesitos_dict['quesitos'],
        'Advogados':                      advogados,
        'Assistentes Técnicos':           assistentes,
        # Metadados de qualidade e perito — não exibidos na planilha, usados para alertas
        'campos_faltando':                campos_faltando,
        'campos_recuperados_llm':         list(campos_recuperados_llm.keys()),
        'multi_perito':                   is_multi_perito,
        'perito_tipo':                    perito_tipo,
        'peritos_no_processo':            [p['nome'] for p in (peritos_nomeados if perito_name and is_multi_perito else [])],
    }

    # ── Cruzamento com base existente (advogados + assistentes) ──────────────
    # Empresa/reclamante já cruzados na Fase 3.0 (antes das extrações pesadas)
    # Aqui enriquecer apenas advogados e assistentes com dados da base
    try:
        from base_matcher import enrich_from_base
        result = enrich_from_base(result)
    except Exception as _e:
        pass

    # Build campo_origem: track which fields came from extraction vs LLM
    campo_origem = {}
    for key in result:
        if key not in _META_KEYS:
            if result[key]:
                campo_origem[key] = 'extraction'
    for key in campos_recuperados_llm:
        campo_origem[key] = 'llm'
    result['campo_origem'] = campo_origem
    result['doc_ids_processados'] = _doc_ids_processados

    return result

# ─────────────────────────────────────────────────────────────────────────────
# WRAPPER PARA MULTIPROCESSING (deve estar no nível do módulo, não em main())
# ─────────────────────────────────────────────────────────────────────────────
_PERITO_GLOBAL = ''  # Set by main() before Pool; used by _safe_process()

def _safe_process(name):
    """Wrapper de process_file com tratamento de erros para Pool.map()."""
    try:
        return process_file(name, perito_name=_PERITO_GLOBAL)
    except Exception as e:
        print(f'  ERRO em {name}: {e}', flush=True)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────
# VALIDAÇÃO PÓS-EXTRAÇÃO
# ─────────────────────────────────────────────────────────────────────────────

def _validate_cnpj(cnpj_str):
    """Valida CNPJ por dígito verificador. Retorna True se válido."""
    if not cnpj_str:
        return True  # Vazio é ok
    if not isinstance(cnpj_str, str):
        return True  # Tipo inesperado → não validar
    digits = re.sub(r'[^\d]', '', cnpj_str)
    if len(digits) != 14:
        return False
    if digits == digits[0] * 14:
        return False
    # Dígitos verificadores
    def calc(d, weights):
        s = sum(int(d[i]) * w for i, w in enumerate(weights))
        r = s % 11
        return 0 if r < 2 else 11 - r
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return calc(digits, w1) == int(digits[12]) and calc(digits, w2) == int(digits[13])


def validate_result(result):
    """Valida dados extraídos e adiciona alertas de qualidade.

    Returns:
        list: alertas de validação (vazios = tudo ok)
    """
    alertas = []

    # 1. CNPJ inválido
    cnpj = result.get('CNPJ Reclamada', '')
    if cnpj and not _validate_cnpj(cnpj):
        alertas.append(f'CNPJ inválido: {cnpj}')

    # 2. Data de admissão > demissão
    adm = result.get('Data de Admissão', '')
    dem = result.get('Data de Demissão', '')
    if adm and dem:
        try:
            from datetime import datetime
            d_adm = datetime.strptime(adm, '%d/%m/%Y')
            d_dem = datetime.strptime(dem, '%d/%m/%Y')
            if d_adm > d_dem:
                alertas.append(f'Admissão ({adm}) posterior à demissão ({dem})')
        except ValueError:
            pass

    # 3. Cargo = nome do reclamante (OCR confundiu)
    cargo = (result.get('Cargo') or '').lower()
    reclamante = (result.get('Reclamante') or '').lower()
    if cargo and reclamante and (cargo in reclamante or reclamante in cargo):
        alertas.append(f'Cargo parece ser nome do reclamante: {cargo}')

    # 4. Número do processo incompleto
    numero = result.get('Número do Processo', '')
    if numero and len(numero) < 20:
        alertas.append(f'Número incompleto: {numero}')

    # 5. Data de autuação no futuro
    aut = result.get('Data de Autuação', '')
    if aut:
        try:
            from datetime import datetime
            d_aut = datetime.strptime(aut, '%d/%m/%Y')
            if d_aut.year > 2027:
                alertas.append(f'Data de autuação no futuro: {aut}')
        except ValueError:
            pass

    if alertas:
        result['alertas_validacao'] = alertas

    return alertas


def _deduplicate_results(results):
    """Remove duplicatas: mantém a versão com menos campos faltando."""
    by_numero = {}
    for r in results:
        num = r.get('Número do Processo', '')
        if not num:
            continue
        # Normalizar número (remover sufixo -1, -2)
        num_base = re.sub(r'-\d+$', '', num)
        if num_base in by_numero:
            existing = by_numero[num_base]
            # Manter o que tem menos campos faltando
            faltando_existing = len(existing.get('campos_faltando', []))
            faltando_new = len(r.get('campos_faltando', []))
            if faltando_new < faltando_existing:
                by_numero[num_base] = r
        else:
            by_numero[num_base] = r
    return list(by_numero.values())


def main():
    # ── Argumentos de linha de comando ────────────────────────────────────────
    force_all  = '--all'  in sys.argv
    force_file = None
    perito_name = ''
    if '--file' in sys.argv:
        idx = sys.argv.index('--file')
        if idx + 1 < len(sys.argv):
            force_file = sys.argv[idx + 1]
    if '--perito' in sys.argv:
        idx = sys.argv.index('--perito')
        if idx + 1 < len(sys.argv):
            perito_name = sys.argv[idx + 1]

    # ── Detectar diretório de textos ──────────────────────────────────────────
    if os.path.isdir('Dados/txt') and os.listdir('Dados/txt'):
        txt_dir = 'Dados/txt'
    elif os.path.isdir('txt_first'):
        txt_dir = 'Dados/txt_first'
    else:
        print('ERRO: Nenhum diretório Dados/txt/ ou txt_first/ encontrado.')
        return []

    all_names = sorted([f[:-4] for f in os.listdir(txt_dir) if f.endswith('.txt')])

    # ── Carregar resultados existentes (incremental) ──────────────────────────
    existing: dict = {}
    if os.path.exists('Dados/json/results.json'):
        with open('Dados/json/results.json', encoding='utf-8') as f:
            for r in json.load(f):
                existing[r['Arquivo']] = r

    # ── Determinar quais arquivos processar ───────────────────────────────────
    if force_file:
        names_to_process = [n for n in all_names if force_file in n]
        print(f'Reprocessando arquivo(s) com "{force_file}": {len(names_to_process)} encontrado(s)')
    elif force_all:
        names_to_process = all_names
        print(f'Reprocessando TODOS os {len(all_names)} arquivos (--all)...')
    else:
        names_to_process = [n for n in all_names if n not in existing]
        skipped = len(all_names) - len(names_to_process)
        if skipped:
            print(f'Incremental: {skipped} arquivo(s) já processado(s), pulando.')
        if not names_to_process:
            print('Nenhum arquivo novo para processar.')
            return list(existing.values())
        print(f'Processando {len(names_to_process)} arquivo(s) novo(s) de {txt_dir}/...')

    # ── Configurar perito global para multiprocessing ─────────────────────────
    global _PERITO_GLOBAL
    _PERITO_GLOBAL = perito_name

    # ── Processamento paralelo ────────────────────────────────────────────────
    t0 = time.time()
    workers = min(cpu_count(), 6)

    if len(names_to_process) == 1 or workers == 1:
        # Modo sequencial (1 arquivo ou máquina monoprocessador)
        new_results = []
        for name in names_to_process:
            data = _safe_process(name)
            if data:
                new_results.append(data)
                print(f'  {name[:60]}')
                missing = data.get('campos_faltando', [])
                if missing:
                    print(f'    ⚠ FALTANDO: {", ".join(missing)}')
    else:
        print(f'Usando {workers} workers paralelos...')
        with Pool(workers) as pool:
            raw = pool.map(_safe_process, names_to_process)
        new_results = [r for r in raw if r is not None]
        for data in new_results:
            name = data.get('Arquivo', '')
            missing = data.get('campos_faltando', [])
            if missing:
                print(f'  {name[:55]}\n    ⚠ FALTANDO: {", ".join(missing)}')

    elapsed = time.time() - t0
    print(f'  → {len(new_results)} processado(s) em {elapsed:.1f}s '
          f'({elapsed/max(len(new_results),1):.2f}s/arquivo)')

    # ── Mesclar novos resultados com existentes ───────────────────────────────
    existing.update({r['Arquivo']: r for r in new_results})
    results = [existing[n] for n in all_names if n in existing]

    # ── Validação pós-extração ────────────────────────────────────────────────
    alertas_total = 0
    for r in results:
        alertas = validate_result(r)
        if alertas:
            alertas_total += len(alertas)
            print(f'  ⚠ {r.get("Número do Processo", "?")[:25]}: {"; ".join(alertas[:2])}')
    if alertas_total:
        print(f'  → {alertas_total} alertas de validação')

    # ── Deduplicação ──────────────────────────────────────────────────────────
    before = len(results)
    results = _deduplicate_results(results)
    if len(results) < before:
        print(f'  → Deduplicação: {before} → {len(results)} (removidas {before - len(results)} duplicatas)')

    # ── Salvar resultados ─────────────────────────────────────────────────────
    with open('Dados/json/results.json', 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f'\nSalvo: {len(results)} registros totais → Dados/json/results.json')

    # ── Pipeline automático: Supabase ────────────────────────────────────────
    if '--no-supabase' not in sys.argv and new_results:
        try:
            print('\n── Gravando no Supabase... ──')
            import create_supabase
            create_supabase.main()
        except Exception as e:
            print(f'  ⚠ Supabase: {e}')

        # Selfhealing NÃO roda automaticamente após extração.
        # O perito precisa de ~48h para revisar e corrigir os dados.
        # Rodar manualmente: python selfhealing.py
        # Ou agendar: python selfhealing.py --auto (só processa com 48h+)
        print('\n  ℹ Selfhealing disponível após revisão do perito (48h)')
        print('    → python selfhealing.py --auto')

    return results


if __name__ == '__main__':
    main()
