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
import os, re, json, sys, time, unicodedata, logging
from datetime import datetime
from dateutil.relativedelta import relativedelta
from multiprocessing import Pool, cpu_count

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("extractor")
except ImportError:
    log = logging.getLogger("smartflow.extractor")

# ─── Imports from utils package (Step 1 of modular extraction refactoring) ───
# These re-import utility functions/constants that are also defined locally below.
# In a future step, the local definitions will be removed and only these imports
# will remain. For now, the local definitions still take precedence.
from extrator.utils.text import clean as _u_clean, fmt as _u_fmt, normalize_date as _u_normalize_date
from extrator.utils.cnpj import _validate_cnpj as _u_validate_cnpj, _cnpj_find_all as _u_cnpj_find_all
from extrator.utils.dates import MONTHS_PT as _u_MONTHS_PT, parse_dmy as _u_parse_dmy, minus5 as _u_minus5
from extrator.utils.regex_patterns import _MAX_PPP_CHARS

# ─── Extractors modulares (refatorados de este arquivo em 2026-04-08) ───────
from extrator.extractors.contatos import extract_email_reclamante, extract_telefones_processo, extract_emails
from extrator.extractors.pessoas import (
    extract_advogados, extract_assistentes_tecnicos, extract_peritos_nomeados,
    extract_cover_peritos, match_perito, match_perito_in_cover,
)
from extrator.extractors.empresa import extract_cnpj, extract_ramo_atividade, extract_cnae_code
from extrator.extractors.capa import extract_cover, extract_impugnacao
from extrator.extractors.ata import extract_ata, extract_intimacao, extract_despacho
from extrator.extractors.emprego import extract_ctps, extract_employment
from extrator.extractors.agentes import extract_agents
from extrator.extractors.quesitos_wrapper import extract_quesitos
from extrator.extractors.cidade import _extract_cidade
from extrator.extractors.vara_4_0 import merge_vara_4_0_into_result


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

# MONTHS_PT foi consolidado em extrator/extractors/_helpers.py — re-exportado abaixo.
from extrator.extractors._helpers import MONTHS_PT  # noqa: F401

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
# read_txt foi consolidado em extractors/_helpers.py — re-export abaixo.
from extrator.extractors._helpers import read_txt  # noqa: F401

def read_full(base_name):
    """
    Lê o texto do processo.
    Prioridade: Dados/txt/ (novo pipeline) → concat txt_first + txt_last (legado).
    Retorna (texto, modo) onde modo é 'full' ou 'legacy'.
    """
    # Sanitizar base_name: bloquear path traversal
    if '..' in base_name or '/' in base_name or '\\' in base_name:
        raise ValueError(f"Nome de arquivo inválido (path traversal): {base_name}")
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
# UTILITÁRIOS (consolidados em extractors/_helpers.py — re-export abaixo)
# ─────────────────────────────────────────────────────────────────────────────
from extrator.extractors._helpers import (  # noqa: F401
    fmt, normalize_date, minus5, clean, parse_dmy,
)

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


# ─────────────────────────────────────────────────────────────────────────────
# CAPA DO PROCESSO (extract_cover, extract_impugnacao → extrator.extractors.capa)
# ATA DE AUDIÊNCIA (extract_ata → extrator.extractors.ata)
# INTIMAÇÃO (extract_intimacao → extrator.extractors.ata)
# DESPACHO (extract_despacho → extrator.extractors.ata)
# ADVOGADOS / ASSISTENTES (extract_advogados, extract_assistentes_tecnicos → extrator.extractors.pessoas)
# PERITOS (extract_peritos_nomeados, extract_cover_peritos, match_perito, match_perito_in_cover → extrator.extractors.pessoas)
# CONTATOS (extract_email_reclamante, extract_telefones_processo, extract_emails → extrator.extractors.contatos)
# EMPRESA (extract_cnpj, extract_ramo_atividade, extract_cnae_code → extrator.extractors.empresa)
# EMPREGO (extract_ctps, extract_employment → extrator.extractors.emprego)
# AGENTES (extract_agents, _ppp_agents → extrator.extractors.agentes)
# QUESITOS (extract_quesitos → extrator.extractors.quesitos_wrapper)
# CIDADE (_extract_cidade → extrator.extractors.cidade)
# ─────────────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────
# PIPELINE PRINCIPAL — FUNÇÕES AUXILIARES
# ─────────────────────────────────────────────────────────────────────────────

_CAMPOS_CRITICOS = [
    'Número do Processo', 'Reclamante', 'Reclamada',
    'Pedido (Ata de Audiência)', 'Endereço para Perícia', 'Cargo',
    'Data de Autuação', 'Data de Admissão', 'Data de Demissão',
    'Insalubridade', 'Cidade', 'Data da Audiência de Instrução',
]

# Mapeamento campo → (container_name, key) para LLM fallback
_LLM_FIELD_MAP = {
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


def _get_campos_faltando(numero, cover, ata, emp, agents, cidade):
    """Retorna lista de campos críticos sem valor."""
    values = {
        'Número do Processo':             numero,
        'Reclamante':                     cover['reclamante'],
        'Reclamada':                      cover['reclamada'],
        'Pedido (Ata de Audiência)':       ata['pedido_ata'],
        'Endereço para Perícia':          ata['endereco_pericia'],
        'Cargo':                          emp['ocupacao'],
        'Data de Autuação':               cover['data_autuacao'],
        'Data de Admissão':               emp['data_admissao'],
        'Data de Demissão':               emp['data_demissao'],
        'Insalubridade':                  agents['insalubridade'],
        'Cidade':                         cidade,
        'Data da Audiência de Instrução': ata['data_audiencia'],
    }
    return [c for c in _CAMPOS_CRITICOS if not values.get(c)]


def _try_llm_fallback(numero, campos_faltando, full_text, cover, ata, emp, agents, cidade):
    """Tenta recuperar campos faltantes via RAG + LLM. Retorna (campos_recuperados, cidade_atualizada)."""
    if not campos_faltando or os.environ.get('SKIP_LLM'):
        return {}, cidade

    try:
        from extrator.extract_llm import extrair_campos_faltantes
        log.info('%d campos faltando → tentando RAG + LLM...', len(campos_faltando))
        recuperados = extrair_campos_faltantes(numero, campos_faltando, texto_completo=full_text)
        if not recuperados:
            return {}, cidade

        containers = {'ata': ata, 'emp': emp, 'cover': cover, 'agents': agents}
        for campo, valor in recuperados.items():
            target = _LLM_FIELD_MAP.get(campo)
            if not target:
                continue
            container_name, key = target
            if container_name == 'cidade':
                cidade = valor
            elif container_name in containers and key:
                containers[container_name][key] = valor

        campos_antes = len(campos_faltando)
        campos_faltando_pos = _get_campos_faltando(numero, cover, ata, emp, agents, cidade)
        n_recuperados = campos_antes - len(campos_faltando_pos)
        log.info('LLM recuperou %d/%d campos', n_recuperados, campos_antes)
        return recuperados, cidade
    except Exception as e:
        log.warning('LLM fallback falhou: %s', e)
        return {}, cidade


def _load_trt_profile(full_text):
    """Fase 0: Carrega TRT Profile (opcional, não bloqueia extração)."""
    try:
        from trt_profiler import extract_trt_code, load_profile, analyze_and_save
        m = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}', full_text[:5000])
        if m:
            trt_code = f"TRT{int(m.group(1))}"
            profile = load_profile(trt_code)
            if not profile:
                profile = analyze_and_save([full_text], trt_code)
            return profile
    except Exception:
        pass
    return None


def _route_segments(full_text, mode):
    """Fases 1-2: Parse SUMÁRIO + roteamento de segmentos.

    Returns:
        (segs_dict, id_map, doc_ids) onde segs_dict contém chaves por tipo de documento.
    """
    id_map = parse_sumario(full_text)
    sumario_ok = len(id_map) >= 3
    doc_ids = list(id_map.keys()) if sumario_ok else []

    if sumario_ok:
        segs = split_by_documents(full_text, id_map)
        return {
            'capa':        segs.get(TIPO_CAPA, '') or full_text[:3000],
            'peticao':     segs.get(TIPO_PETICAO, ''),
            'ata':         segs.get(TIPO_ATA, ''),
            'intimacao':   segs.get(TIPO_INTIMACAO, ''),
            'ppp':         segs.get(TIPO_PPP, ''),
            'contestacao': segs.get(TIPO_CONTESTACAO, ''),
            'despacho':    segs.get(TIPO_DESPACHO, ''),
        }, id_map, doc_ids

    n = len(full_text)
    return {
        'capa':        full_text[:3000],
        'peticao':     full_text[:int(n * 0.50)],
        'ata':         full_text[int(n * 0.50):],
        'intimacao':   full_text[int(n * 0.50):],
        'ppp':         full_text,
        'contestacao': '',
        'despacho':    '',
    }, id_map, doc_ids


# ─────────────────────────────────────────────────────────────────────────────
# PROCESSAMENTO INCREMENTAL
# ─────────────────────────────────────────────────────────────────────────────

# Classificação de documentos novos por tipo
_DOC_ESCLARECIMENTO = {'impugnação', 'manifestação', 'esclarecimento', 'quesitos suplementares',
                        'quesito suplementar', 'quesito complementar', 'contrarrazões'}
_DOC_HONORARIOS = {'sentença', 'decisão', 'acórdão', 'julgamento'}
_DOC_PRAZO = {'intimação', 'despacho', 'redesignação', 'ato ordinatório'}
_DOC_IGNORAR = {'petição inicial', 'contestação', 'procuração', 'laudo', 'ltcat', 'ppp',
                 'substabelecimento', 'guia', 'comprovante', 'certidão'}


def detectar_novos_documentos(full_text, doc_ids_antigos):
    """Compara doc_ids atuais vs antigos e retorna documentos novos classificados.

    Args:
        full_text: texto completo do PDF atualizado
        doc_ids_antigos: set/list de doc_ids já processados

    Returns:
        list of dicts: [{doc_id, tipo, descricao, classificacao}]
    """
    id_map = parse_sumario_full(full_text)
    antigos_set = set(doc_ids_antigos or [])

    novos = []
    for doc_id, info in id_map.items():
        if doc_id in antigos_set:
            continue

        desc = (info.get('desc', '') or '').lower()

        # Classificar
        if any(kw in desc for kw in _DOC_ESCLARECIMENTO):
            classificacao = 'esclarecimento'
        elif any(kw in desc for kw in _DOC_HONORARIOS):
            classificacao = 'honorario'
        elif any(kw in desc for kw in _DOC_PRAZO):
            classificacao = 'prazo'
        elif any(kw in desc for kw in _DOC_IGNORAR):
            classificacao = 'ignorar'
        else:
            classificacao = 'outro'

        novos.append({
            'doc_id': doc_id,
            'tipo': info.get('cat', ''),
            'descricao': info.get('desc', ''),
            'data': info.get('data', ''),
            'classificacao': classificacao,
        })

    return novos


def process_file_incremental(base_name, perito_name=''):
    """Processamento incremental: detecta documentos novos e roteia para o pipeline correto.

    Returns:
        dict com resultados do processamento incremental, ou None se nada novo
    """
    full_text, mode = read_full(base_name)

    # Buscar doc_ids antigos do Supabase
    try:
        numero_match = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', full_text[:5000])
        if not numero_match:
            log.info('Incremental: numero do processo nao encontrado, fallback para full')
            return process_file(base_name, perito_name)

        numero = numero_match.group(1)
        from database.supabase_client import get_processo
        processo = get_processo(numero)
        if not processo:
            log.info('Incremental: processo %s nao encontrado no Supabase, fallback para full', numero)
            return process_file(base_name, perito_name)

        doc_ids_antigos = (processo.get('metadata') or {}).get('doc_ids_processados', [])
        if not doc_ids_antigos:
            log.info('Incremental: sem doc_ids antigos, fallback para full')
            return process_file(base_name, perito_name)

    except Exception as e:
        log.warning('Incremental: erro ao buscar Supabase (%s), fallback para full', e)
        return process_file(base_name, perito_name)

    # Detectar novos documentos
    novos = detectar_novos_documentos(full_text, doc_ids_antigos)
    if not novos:
        log.info('Incremental: %s — nenhum documento novo', numero[:25])
        return None

    # Classificar e contar
    por_tipo = {}
    for doc in novos:
        c = doc['classificacao']
        por_tipo[c] = por_tipo.get(c, 0) + 1
    log.info('Incremental: %s — %d docs novos (%s)',
             numero[:25], len(novos),
             ', '.join(f'{v} {k}' for k, v in por_tipo.items()))

    resultado = {
        'Arquivo': base_name,
        'Número do Processo': numero,
        '_modo': 'incremental',
        '_docs_novos': len(novos),
        '_classificacao': por_tipo,
    }

    processo_id = processo.get('id')

    # ── Esclarecimentos ──
    escl_docs = [d for d in novos if d['classificacao'] == 'esclarecimento']
    if escl_docs:
        try:
            from esclarecimentos.extrair_perguntas import extrair_perguntas_esclarecimentos

            # Extrair texto dos documentos novos
            id_map = parse_sumario(full_text)
            segs = split_by_documents(full_text, id_map)

            all_perguntas = []
            for doc in escl_docs:
                # Buscar texto do documento no full_text pela posição
                for m in re.finditer(re.escape(doc['descricao'][:30]), full_text, re.IGNORECASE):
                    trecho = full_text[m.start():m.start() + 10000]
                    perguntas = extrair_perguntas_esclarecimentos(trecho)
                    for p in perguntas:
                        key = p['pergunta'][:40]
                        if key not in [pp['pergunta'][:40] for pp in all_perguntas]:
                            all_perguntas.append(p)
                    break

            resultado['esclarecimentos'] = all_perguntas
            log.info('  Esclarecimentos: %d perguntas extraidas de %d docs',
                     len(all_perguntas), len(escl_docs))
        except Exception as e:
            log.warning('  Erro em esclarecimentos: %s', e)

    # NOTA: honorários são extraídos posteriormente via
    # `extrair_sentenca_do_processo()` (sumário PJe, 100% de cobertura nos 9 PDFs
    # de teste). O método antigo baseado nos últimos 50k chars foi removido.

    # ── Prazos / Instrução ──
    prazo_docs = [d for d in novos if d['classificacao'] == 'prazo']
    if prazo_docs:
        try:
            for doc in prazo_docs:
                for m in re.finditer(re.escape(doc['descricao'][:30]), full_text, re.IGNORECASE):
                    trecho = full_text[m.start():m.start() + 5000]
                    intim = extract_intimacao(trecho)
                    if intim.get('data_limite_laudo'):
                        resultado['data_limite_laudo'] = intim['data_limite_laudo']
                    ata = extract_ata(trecho, numero)
                    if ata.get('data_audiencia'):
                        resultado['data_audiencia'] = ata['data_audiencia']
                    break
        except Exception as e:
            log.warning('  Erro em prazos: %s', e)

    # Atualizar doc_ids no Supabase
    try:
        todos_ids = list(set(doc_ids_antigos) | {d['doc_id'] for d in novos})
        from database.supabase_client import _patch
        metadata = processo.get('metadata') or {}
        metadata['doc_ids_processados'] = todos_ids
        _patch(f"processos?id=eq.{processo_id}", {"metadata": metadata})
    except Exception as e:
        log.warning('  Erro ao atualizar doc_ids: %s', e)

    return resultado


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

    # ── Fase 0: Carregar TRT Profile ──────────────────────────────────────────
    _trt_profile = _load_trt_profile(full_text)

    # ── Fases 1-2: Parse SUMÁRIO + roteamento ─────────────────────────────────
    segs, id_map, _doc_ids_processados = _route_segments(full_text, mode)
    capa_text      = segs['capa']
    peticao_text   = segs['peticao']
    ata_text       = segs['ata']
    intimacao_text = segs['intimacao']
    ppp_text       = segs['ppp']
    contest_text   = segs['contestacao']
    despacho_text  = segs['despacho']

    # ── Fase 3: Extrações direcionadas ────────────────────────────────────────
    cover  = extract_cover(capa_text, trt_profile=_trt_profile)
    numero = cover['numero_processo']

    # ── Carregar config hierárquica (TRT + Vara) ──────────────────────────
    try:
        from trt_profiler import load_extraction_config, normalizar_vara, register_vara_seen
        _vara_raw = cover.get('vara', '') or ''
        _extraction_config = load_extraction_config(
            cover.get('regiao_trt', ''), _vara_raw
        )
        # Registrar vara no profile (operação leve, idempotente)
        if _vara_raw and cover.get('regiao_trt'):
            register_vara_seen(cover['regiao_trt'], _vara_raw)
    except Exception:
        _extraction_config = {}

    # ── Patterns aprendidos do TRT Profile ──────────────────────────────
    _learned = _load_learned_patterns(numero)

    # ── Fase 3.0: Base Matcher — pré-carregar dados conhecidos ────────────
    # Cruzar reclamante/reclamada com a base ANTES das extrações pesadas.
    # Se a empresa já está cadastrada com CNPJ/ramo/cidade, não precisa
    # re-extrair do PDF. Se o advogado já tem OAB/email, pula a busca.
    _base_data = {}
    try:
        from extrator.base_matcher import match_empresa, match_reclamante, match_advogado
        # Match empresa pela reclamada extraída da capa
        if cover.get('reclamada'):
            _emp_match = match_empresa(cover['reclamada'])
            if _emp_match:
                _base_data['empresa'] = _emp_match
                log.info('BASE: Empresa conhecida: %s (cnpj=%s)',
                         _emp_match.get("nome", "")[:30], _emp_match.get("cnpj") or "-")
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
            log.info('PERITO: %s → %s (multi-perito: %d)', perito_name, perito_tipo, len(cover_peritos))
        else:
            # Perito logado não encontrado nas nomeações → verificar se está na capa
            if match_perito_in_cover(perito_name, cover_peritos):
                log.info('PERITO: %s na capa mas tipo não identificado na ata', perito_name)
            else:
                log.warning('PERITO: %s NÃO encontrado neste processo', perito_name)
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

    # Gap 6: Pedido — fallback Petição → Despacho
    # REGRA TRT2: ATA é source-of-truth. NÃO augmentar com petição.
    # A petição pode pedir mais coisas, mas a ATA tem a DECISÃO do juiz.
    pet_check = peticao_text if peticao_text else ''
    trt_code = cover.get('regiao_trt', '')
    if not ata['pedido_ata']:
        # SEM pedido na ATA — usar petição como fallback
        pedidos_pet = []
        if re.search(r'insalubridade', pet_check, re.IGNORECASE):
            pedidos_pet.append('Insalubridade')
        if re.search(r'periculosidade', pet_check, re.IGNORECASE):
            pedidos_pet.append('Periculosidade')
        if pedidos_pet:
            ata['pedido_ata'] = ' e '.join(pedidos_pet)
        elif despacho['pedido_despacho']:
            ata['pedido_ata'] = despacho['pedido_despacho']
    # NÃO augmentar pedido da ATA com petição para TRT2
    # ATA é documento decisório — petição é o que a parte pediu, não o que foi deferido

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

    # 3. Contestação da reclamada: datas mais confiáveis (registros oficiais)
    #    A reclamada tem os documentos do contrato (CTPS assinada, TRCT)
    #    Priorizar sobre petição se divergir
    if contest_text:
        # Buscar "data de admissão, qual seja, DD/MM/YYYY" na contestação
        _contest_adm = re.search(
            r'(?:data\s+de\s+admiss[ãa]o|admitid[ao]\s+em|contratad[ao]\s+em)'
            r'[\s\S]{0,60}?(\d{2}/\d{2}/\d{4})',
            contest_text, re.IGNORECASE)
        if _contest_adm:
            _new_adm = normalize_date(_contest_adm.group(1))
            if _new_adm and _new_adm != emp['data_admissao']:
                log.info('Admissão corrigida via contestação: %s → %s',
                         emp['data_admissao'], _new_adm)
                emp['data_admissao'] = _new_adm
        # Buscar demissão na contestação
        _contest_dem = re.search(
            r'(?:a\s+partir\s+de|demiss[ãa]o\s+em|rescis[ãa]o\s+em|desligamento\s+em)'
            r'[\s\S]{0,30}?(\d{2}/\d{2}/\d{4})',
            contest_text, re.IGNORECASE)
        if _contest_dem and not emp['data_demissao']:
            _new_dem = normalize_date(_contest_dem.group(1))
            if _new_dem:
                log.info('Demissão encontrada via contestação: %s', _new_dem)
                emp['data_demissao'] = _new_dem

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

    # Emails: prioridade assistentes técnicos → intimação → ATA → petição → full
    emails = extract_emails(
        full_text,
        peticao=peticao_text,
        ata=ata_text,
        intimacao=intimacao_text,
        assistentes=assistentes,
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

    # ── Fase final: Sentença + Honorários ─────────────────────────────────
    # Localiza a sentença via sumário PJe e extrai valor/pagador/resultado.
    # Retorna dict vazio se o processo ainda não tem sentença (normal).
    try:
        from honorarios.extrair_sentenca import extrair_sentenca_do_processo
        sentenca_data = extrair_sentenca_do_processo(full_text)
    except Exception as _e:
        log.debug('Extração de sentença falhou: %s', _e)
        sentenca_data = {
            'sentenca_encontrada': False,
            'valor_arbitrado': None, 'pagador': None,
            'resultado_pericia': None, 'data_sentenca': None,
            'data_previsao_pagamento': None,
        }

    # CNPJ: base → extração do PDF
    demais_reclam = cover['demais_reclamadas'] or ata['demais_reclamadas']
    _emp = _base_data.get('empresa', {})
    _emp_cnpj = _emp.get('cnpj', '')
    # Garantir que CNPJ é string (base pode retornar boolean em alguns casos)
    if _emp_cnpj and isinstance(_emp_cnpj, str) and len(_emp_cnpj) >= 14:
        cnpjs = {'cnpj_reclamada': _emp_cnpj, 'cnpj_demais_reclamadas': ''}
        log.info('BASE: CNPJ da base: %s', _emp["cnpj"])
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
    campos_faltando = _get_campos_faltando(numero, cover, ata, emp, agents, cidade)

    # ── LLM Fallback: tentar recuperar campos faltantes via RAG + LLM ──────
    campos_recuperados_llm, cidade = _try_llm_fallback(
        numero, campos_faltando, full_text, cover, ata, emp, agents, cidade
    )
    if campos_recuperados_llm:
        campos_faltando = _get_campos_faltando(numero, cover, ata, emp, agents, cidade)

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
        'Juiz':                           ata['juiz'],
        'Emails':                         emails,
        'Email Reclamante':               email_reclamante,
        'Telefones':                      telefones,
        'Quesitos Reclamante':            quesitos_dict['quesitos_reclamante'],
        'Quesitos Reclamada':             quesitos_dict['quesitos_reclamada'],
        'Quesitos Juízo':                 quesitos_dict.get('quesitos_juizo', ''),
        'Quesitos':                       quesitos_dict['quesitos'],
        # ── Fase final: Sentença + Honorários ─────────────────────
        'Sentença Encontrada':            sentenca_data.get('sentenca_encontrada', False),
        'Data da Sentença':               sentenca_data.get('data_sentenca') or '',
        'Honorários':                     sentenca_data.get('valor_arbitrado') or '',
        'Pagador Honorários':             sentenca_data.get('pagador') or '',
        'Resultado Perícia':              sentenca_data.get('resultado_pericia') or '',
        'Data Previsão Pagamento':        sentenca_data.get('data_previsao_pagamento') or '',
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
        from extrator.base_matcher import enrich_from_base
        result = enrich_from_base(result)
    except Exception as _e:
        pass

    # ── Ajuste especializado: varas 4.0 (Núcleos Virtuais TRT2) ──────────────
    # Se processo é de vara 4.0 (AJUDE 4.0, Núcleo de Justiça 4.0), preenche
    # gaps que a extração genérica deixou vazios (juiz, cidade, data_audiencia,
    # endereço de perícia telepresencial).
    try:
        merge_vara_4_0_into_result(result, full_text)
    except Exception as _e:
        log.debug('merge_vara_4_0 falhou: %s', _e)

    # ── Extração de EPIs via Claude Vision (opcional) ─────────────────────────
    epis_data = {}
    if not os.environ.get('SKIP_EPI'):
        # Buscar PDF correspondente
        pdf_candidates = [
            os.path.join('Processos', f'{base_name}.pdf'),
            os.path.join('..', 'Processos', f'{base_name}.pdf'),
            os.path.join('Dados', 'pdf', f'{base_name}.pdf'),
        ]
        pdf_path = None
        for p in pdf_candidates:
            if os.path.exists(p):
                pdf_path = p
                break

        if pdf_path:
            try:
                from extrator.extract_epi_vision import extract_epis, save_epis_to_supabase
                epis_data = extract_epis(pdf_path, full_text, id_map if len(id_map) >= 3 else None)
                if epis_data and epis_data.get('epis'):
                    log.info('EPI Vision: %d EPIs extraídos', len(epis_data['epis']))
                    # Gravar no Supabase
                    try:
                        save_epis_to_supabase(numero, epis_data)
                    except Exception as e:
                        log.warning('Erro ao gravar EPIs no Supabase: %s', e)
            except Exception as e:
                log.debug('EPI Vision não disponível: %s', e)

    result['EPIs Fornecidos'] = epis_data.get('epis', [])

    # NOTA: a extração de honorários/sentença é feita acima via
    # `extrair_sentenca_do_processo()` (sumário PJe + LLM fallback + arbitração global).
    # O bloco legado que buscava em despacho/últimos 50K chars foi removido —
    # ver Fase A+ (cobertura 9/9 vs 6/9 do método antigo).

    # ── Validação CNAE (se extraído) ─────────────────────────────────────────
    if result.get('CNAE'):
        try:
            from extrator.utils.cnae_validator import validar_cnae
            cnae_check = validar_cnae(result['CNAE'])
            if cnae_check.get("valido"):
                result['CNAE Descrição'] = cnae_check.get("descricao", "")
            else:
                log.debug("CNAE %s não validado: %s", result['CNAE'], cnae_check.get("erro"))
        except Exception:
            pass

    # Build campo_origem: track which fields came from extraction vs LLM
    campo_origem = {}
    for key in result:
        if key not in _META_KEYS:
            if result[key]:
                campo_origem[key] = 'extraction'
    for key in campos_recuperados_llm:
        campo_origem[key] = 'llm'
    if epis_data.get('epis'):
        campo_origem['EPIs Fornecidos'] = 'vision'
    result['campo_origem'] = campo_origem
    result['doc_ids_processados'] = _doc_ids_processados

    # Contexto de extração (para auto-learning por Vara)
    try:
        from trt_profiler import normalizar_vara
        result['_contexto'] = {
            'trt': cover.get('regiao_trt', ''),
            'vara': normalizar_vara(cover.get('vara', '') or ata.get('vara', '')),
            'juiz': ata.get('juiz', ''),
        }
    except Exception:
        result['_contexto'] = {}

    return result

# ─────────────────────────────────────────────────────────────────────────────
# WRAPPER PARA MULTIPROCESSING (deve estar no nível do módulo, não em main())
# ─────────────────────────────────────────────────────────────────────────────
_PERITO_GLOBAL = ''  # Set by main() before Pool; used by _safe_process()
_INCREMENTAL_GLOBAL = False  # Set by main(); used by _safe_process()

def _safe_process(name):
    """Wrapper de process_file com tratamento de erros para Pool.map()."""
    try:
        if _INCREMENTAL_GLOBAL:
            result = process_file_incremental(name, perito_name=_PERITO_GLOBAL)
            if result is None:
                return None  # Nada novo
            if result.get('_modo') == 'incremental':
                return result  # Processamento incremental
        return process_file(name, perito_name=_PERITO_GLOBAL)
    except Exception as e:
        log.error('ERRO em %s: %s', name, e)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────
# VALIDAÇÃO PÓS-EXTRAÇÃO
# ─────────────────────────────────────────────────────────────────────────────

def _validate_cnpj_checksum(cnpj_str):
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
    if cnpj and isinstance(cnpj, str) and not _validate_cnpj_checksum(cnpj):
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


def _detect_duplicate_txts(txt_dir: str, names: list[str]) -> list[str]:
    """Detecta TXTs com conteúdo idêntico e retorna lista filtrada (sem duplicatas).

    Usa hash MD5 sobre primeiros + últimos 64KB do arquivo (rápido mas confiável
    para processos que têm preâmbulo e cabeçalho distintos quando diferentes).

    Estratégia de escolha quando há duplicata:
      1. Preferir nome canônico (sem sufixo -N)
      2. Se ambos têm sufixo, manter o menor índice
      3. Se ambos sem sufixo, manter alfabeticamente primeiro

    Args:
        txt_dir: diretório dos TXTs
        names: lista de nomes base (sem .txt)

    Returns:
        Lista de nomes sem duplicatas (conteúdo único).
    """
    import hashlib

    hash_to_names: dict[str, list[str]] = {}
    for name in names:
        path = os.path.join(txt_dir, f'{name}.txt')
        try:
            with open(path, 'rb') as f:
                head = f.read(65536)
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size > 131072:
                    f.seek(-65536, os.SEEK_END)
                    tail = f.read()
                else:
                    tail = b''
            h = hashlib.md5(head + tail + str(size).encode()).hexdigest()
        except OSError as e:
            log.warning('Falha ao hash %s: %s', name, e)
            continue
        hash_to_names.setdefault(h, []).append(name)

    def _score(name: str) -> tuple:
        """Menor score vence. Sem sufixo > com sufixo, sufixo menor > maior."""
        m = re.search(r'-(\d+)$', name)
        if m:
            return (1, int(m.group(1)), name)
        return (0, 0, name)

    to_keep = set()
    duplicates_found = []
    for h, group in hash_to_names.items():
        if len(group) == 1:
            to_keep.add(group[0])
        else:
            chosen = min(group, key=_score)
            to_keep.add(chosen)
            discarded = [n for n in group if n != chosen]
            duplicates_found.append((chosen, discarded))

    if duplicates_found:
        log.warning('⚠ Detectadas %d duplicata(s) de conteúdo em %s:',
                    len(duplicates_found), txt_dir)
        for chosen, discarded in duplicates_found:
            log.warning('  Mantendo: %s', chosen)
            for d in discarded:
                log.warning('  Ignorando (conteúdo idêntico): %s', d)

    return sorted(to_keep)


def main():
    # ── Argumentos de linha de comando ────────────────────────────────────────
    force_all  = '--all'  in sys.argv
    incremental = '--incremental' in sys.argv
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
        log.error('Nenhum diretório Dados/txt/ ou txt_first/ encontrado.')
        return []

    all_names = sorted([f[:-4] for f in os.listdir(txt_dir) if f.endswith('.txt')])

    # ── Detectar e ignorar TXTs duplicados (mesmo conteúdo, nome diferente) ───
    all_names = _detect_duplicate_txts(txt_dir, all_names)

    # ── Carregar resultados existentes (incremental) ──────────────────────────
    existing: dict = {}
    if os.path.exists('Dados/json/results.json'):
        with open('Dados/json/results.json', encoding='utf-8') as f:
            for r in json.load(f):
                existing[r['Arquivo']] = r

    # ── Determinar quais arquivos processar ───────────────────────────────────
    if force_file:
        names_to_process = [n for n in all_names if force_file in n]
        log.info('Reprocessando arquivo(s) com "%s": %d encontrado(s)', force_file, len(names_to_process))
    elif force_all:
        names_to_process = all_names
        log.info('Reprocessando TODOS os %d arquivos (--all)...', len(all_names))
    else:
        names_to_process = [n for n in all_names if n not in existing]
        skipped = len(all_names) - len(names_to_process)
        if skipped:
            log.info('Incremental: %d arquivo(s) já processado(s), pulando.', skipped)
        if not names_to_process:
            log.info('Nenhum arquivo novo para processar.')
            return list(existing.values())
        log.info('Processando %d arquivo(s) novo(s) de %s/...', len(names_to_process), txt_dir)

    # ── Configurar perito global para multiprocessing ─────────────────────────
    global _PERITO_GLOBAL
    _PERITO_GLOBAL = perito_name
    _INCREMENTAL_GLOBAL = incremental

    # ── Processamento paralelo ────────────────────────────────────────────────
    t0 = time.time()
    workers = min(cpu_count(), 6)

    if len(names_to_process) == 1 or workers == 1:
        new_results = []
        for name in names_to_process:
            data = _safe_process(name)
            if data:
                new_results.append(data)
                log.info('  %s', name[:60])
                missing = data.get('campos_faltando', [])
                if missing:
                    log.warning('  FALTANDO: %s', ", ".join(missing))
    else:
        log.info('Usando %d workers paralelos...', workers)
        with Pool(workers) as pool:
            raw = pool.map(_safe_process, names_to_process)
        new_results = [r for r in raw if r is not None]
        for data in new_results:
            name = data.get('Arquivo', '')
            missing = data.get('campos_faltando', [])
            if missing:
                log.warning('  %s — FALTANDO: %s', name[:55], ", ".join(missing))

    elapsed = time.time() - t0
    log.info('%d processado(s) em %.1fs (%.2fs/arquivo)',
             len(new_results), elapsed, elapsed / max(len(new_results), 1))

    # ── Mesclar novos resultados com existentes ───────────────────────────────
    existing.update({r['Arquivo']: r for r in new_results})
    results = [existing[n] for n in all_names if n in existing]

    # ── Validação pós-extração ────────────────────────────────────────────────
    alertas_total = 0
    for r in results:
        alertas = validate_result(r)
        if alertas:
            alertas_total += len(alertas)
            log.warning('%s: %s', r.get("Número do Processo", "?")[:25], "; ".join(alertas[:2]))
    if alertas_total:
        log.info('%d alertas de validação', alertas_total)

    # ── Deduplicação ──────────────────────────────────────────────────────────
    before = len(results)
    results = _deduplicate_results(results)
    if len(results) < before:
        log.info('Deduplicação: %d → %d (removidas %d duplicatas)', before, len(results), before - len(results))

    # ── Salvar resultados ─────────────────────────────────────────────────────
    with open('Dados/json/results.json', 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    log.info('Salvo: %d registros totais → Dados/json/results.json', len(results))

    # ── Pipeline automático: Supabase ────────────────────────────────────────
    if '--no-supabase' not in sys.argv and new_results:
        try:
            log.info('Gravando no Supabase...')
            import create_supabase
            create_supabase.main()
        except Exception as e:
            log.warning('Supabase: %s', e)

        # Selfhealing NÃO roda automaticamente após extração.
        # O perito precisa de ~48h para revisar e corrigir os dados.
        # Rodar manualmente: python selfhealing.py
        # Ou agendar: python selfhealing.py --auto (só processa com 48h+)
        print('\n  ℹ Selfhealing disponível após revisão do perito (48h)')
        print('    → python selfhealing.py --auto')

    return results


if __name__ == '__main__':
    main()
