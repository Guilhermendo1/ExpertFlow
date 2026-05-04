"""Leitura, parse do SUMÁRIO e fatiamento por documento (PJe).

Módulo dedicado à estrutura de arquivos PJe:
  - Leitura de TXT (full ou legado first+last)
  - Parse do SUMÁRIO de documentos (últimas páginas do PDF)
  - Fatiamento do texto por categoria (capa, petição, ata, etc.)
  - Detecção de documentos novos vs já processados (incremental)

Extraído de extract_final.py no Tier 6 da 4ª auditoria.
"""
from __future__ import annotations

import os
import re

from extrator.extractors._helpers import read_txt
from extrator.utils.regex_patterns import _MAX_PPP_CHARS


# ─── Categorias de documento ────────────────────────────────────────────────

TIPO_CAPA        = 'capa'
TIPO_PETICAO     = 'peticao'
TIPO_ATA         = 'ata'
TIPO_INTIMACAO   = 'intimacao'
TIPO_PPP         = 'ppp'
TIPO_CONTESTACAO = 'contestacao'
TIPO_DESPACHO    = 'despacho'
TIPO_IGNORAR     = 'ignorar'


def cat_tipo(texto_tipo: str) -> str:
    """Mapeia o texto do SUMÁRIO (descrição do documento) para uma categoria interna."""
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


# ─── Leitura de arquivos ────────────────────────────────────────────────────

def read_full(base_name: str) -> tuple[str, str]:
    """Lê o texto do processo.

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


# ─── Parse do SUMÁRIO ───────────────────────────────────────────────────────

# Cada entrada: ID (7 hex) + data (DD/MM/YYYY HH:MM) + texto até próximo ID
_SUMARIO_ENTRY_RE = re.compile(
    r'([a-f0-9]{7})\s+'
    r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2})\s+'
    r'(.*?)(?=\n[a-f0-9]{7}\s|\Z)',
    re.DOTALL
)


def _locate_sumario(full_text: str) -> str:
    """Localiza o texto do SUMÁRIO nas últimas páginas. Retorna '' se não encontrar."""
    pages = full_text.split('\x0c')
    tail_pages = pages[-6:] if len(pages) >= 6 else pages
    tail = '\x0c'.join(tail_pages)

    sm = re.search(r'SUMÁRIO\s+Documentos', tail, re.IGNORECASE)
    if not sm:
        sm = re.search(r'Id\.\s+Data\s+da\s+Assinatura\s+Documento\s+Tipo', tail, re.IGNORECASE)
    if not sm:
        return ''
    return tail[sm.start():]


def parse_sumario_full(full_text: str) -> dict:
    """Extrai mapeamento completo do SUMÁRIO: {id_hash -> {cat, data, desc}}.

    Usado para extração incremental: comparar doc_ids já processados com os novos.
    """
    sumario_text = _locate_sumario(full_text)
    if not sumario_text:
        return {}

    result = {}
    for m in _SUMARIO_ENTRY_RE.finditer(sumario_text):
        doc_id   = m.group(1)
        data     = m.group(2)
        raw_text = re.sub(r'\s+', ' ', m.group(3)).strip()
        result[doc_id] = {
            'cat': cat_tipo(raw_text),
            'data': data,
            'desc': raw_text[:100],
        }
    return result


def parse_sumario(full_text: str) -> dict:
    """Extrai mapeamento simples {id_hash -> categoria} do SUMÁRIO do PDF.

    O SUMÁRIO fica nas últimas ~5 páginas (separadas por form feed \\x0c).
    """
    sumario_text = _locate_sumario(full_text)
    if not sumario_text:
        return {}

    id_map = {}
    for m in _SUMARIO_ENTRY_RE.finditer(sumario_text):
        doc_id   = m.group(1)
        raw_text = re.sub(r'\s+', ' ', m.group(3)).strip()
        id_map[doc_id] = cat_tipo(raw_text)
    return id_map


# ─── Fatiador de documentos ─────────────────────────────────────────────────

_SIG_RE = re.compile(
    r'Documento assinado eletronicamente[\s\S]{0,600}-\s*([a-f0-9]{7})',
    re.IGNORECASE
)

# Regex para inferir tipo pelo conteúdo quando ID não está no mapa
_INLINE_RE = {
    TIPO_PETICAO:     re.compile(r'peti[çc][aã]o\s+inicial', re.I),
    TIPO_ATA:         re.compile(r'ata\s+da?\s+audi[êe]ncia|ATA DE AUDI', re.I),
    TIPO_INTIMACAO:   re.compile(r'intima[çc][aã]o\s+ao\s+perito|laudo\s+pericial', re.I),
    TIPO_PPP:         re.compile(r'perfil\s+profissiogr|LTCAT\b|GHE\b', re.I),
    TIPO_CONTESTACAO: re.compile(r'contesta[çc][aã]o', re.I),
    TIPO_DESPACHO:    re.compile(r'DESPACHO|Decis[ãa]o\s+Interlocut[oó]ria', re.I),
}


def split_by_documents(full_text: str, id_map: dict, skip_ids: set | None = None) -> dict:
    """Divide o texto em segmentos por categoria.

    Cada página (separada por \\x0c) é atribuída à categoria correspondente
    ao ID da assinatura eletrônica encontrada nela.

    Args:
        full_text: texto completo do PDF.
        id_map: mapeamento {doc_id -> categoria} do SUMÁRIO.
        skip_ids: set de doc_ids já processados (para extração incremental).

    Returns:
        dict { categoria: texto_concatenado } (apenas categorias com conteúdo).
    """
    skip_ids = skip_ids or set()

    pages = full_text.split('\x0c')
    buckets: dict[str, list[str]] = {
        TIPO_CAPA: [], TIPO_PETICAO: [], TIPO_ATA: [],
        TIPO_INTIMACAO: [], TIPO_PPP: [], TIPO_CONTESTACAO: [],
        TIPO_DESPACHO: [],
    }
    # Tamanho acumulado por bucket (para cap do PPP sem alocar strings desnecessárias)
    bucket_sizes = {k: 0 for k in buckets}

    current_cat = TIPO_CAPA  # primeira página sem assinatura = capa

    for pg in pages:
        # O SUMÁRIO está sempre no final do PDF: ao encontrá-lo, podemos parar
        if re.search(r'SUMÁRIO\s+Documentos', pg, re.IGNORECASE):
            break
        if re.search(r'Id\.\s+Data\s+da\s+Assinatura', pg, re.IGNORECASE):
            break

        sigs = _SIG_RE.findall(pg)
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
                for cat_i, pat in _INLINE_RE.items():
                    if pat.search(pg):
                        inferred = cat_i
                        break
                if inferred:
                    current_cat = inferred
                # else: manter categoria anterior (página interna de documento longo)
        else:
            # Sem assinatura: inferir ou manter
            for cat_i, pat in _INLINE_RE.items():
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


# ─── Detecção de documentos novos (incremental) ─────────────────────────────

# Classificação de documentos novos por tipo
_DOC_ESCLARECIMENTO = {'impugnação', 'manifestação', 'esclarecimento', 'quesitos suplementares',
                        'quesito suplementar', 'quesito complementar', 'contrarrazões'}
_DOC_HONORARIOS = {'sentença', 'decisão', 'acórdão', 'julgamento'}
_DOC_PRAZO = {'intimação', 'despacho', 'redesignação', 'ato ordinatório'}
_DOC_IGNORAR = {'petição inicial', 'contestação', 'procuração', 'laudo', 'ltcat', 'ppp',
                 'substabelecimento', 'guia', 'comprovante', 'certidão'}


def detectar_novos_documentos(full_text: str, doc_ids_antigos) -> list[dict]:
    """Compara doc_ids atuais vs antigos e retorna documentos novos classificados.

    Args:
        full_text: texto completo do PDF atualizado.
        doc_ids_antigos: set/list de doc_ids já processados.

    Returns:
        list of dicts: [{doc_id, tipo, descricao, data, classificacao}]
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
