"""Pipeline orquestrador do extrator de quesitos v3 (refactor de v2).

Fluxo enxuto:
  full_text → cover → sumario → filter pre-laudo → segment → (classify + extract) → dedup

Cada etapa é uma chamada nomeada, sem lógica inline. A transformação
RawItem → Quesito é feita em Quesito.from_raw().
"""
from typing import Optional

from .pje import (
    PJeCover, PJeDocument,
    parse_cover, parse_sumario, segment_documents,
    is_quesito_doc_type, find_laudo_date,
)
from .quesitos import (
    Quesito, ExtractionResult,
    split_into_blocks,
    extract_items,
    dedup_per_block,
)
from .classification import (
    ClassificationContext, ClassificationMatch,
    build_default_cascade,
)
from .text import normalize_text


def extract_quesitos(
    full_text: str,
    cover: Optional[PJeCover] = None,
) -> ExtractionResult:
    """Extrai quesitos de um processo PJe.

    Args:
        full_text: texto do PDF (pdftotext -layout)
        cover: partes conhecidas (opcional; se None, parse da capa)

    Returns:
        ExtractionResult com reclamante/reclamada/juizo/unmatched
    """
    result = ExtractionResult()
    if not full_text:
        return result

    # 1. Cover (partes conhecidas)
    cover = cover or parse_cover(full_text)
    context = ClassificationContext(cover=cover)
    # Diagnósticos em formato plano (compat com testes v2)
    result.diagnostics['nome_reclamante'] = cover.nome_reclamante
    result.diagnostics['advogados_reclamante'] = cover.advogados_reclamante
    result.diagnostics['reclamadas'] = [
        {'nome': r.nome, 'advogados': r.advogados} for r in cover.reclamadas
    ]

    # 2. Sumário PJe
    all_docs = parse_sumario(full_text)
    result.diagnostics['n_documents_total'] = len(all_docs)

    # 3. Filtrar docs pre-laudo de tipo "quesitos"
    quesito_docs = _filter_pre_laudo_quesitos(all_docs)
    result.diagnostics['n_quesito_documents'] = len(quesito_docs)

    if not quesito_docs:
        return result

    # 4. Segmentar texto de cada doc
    quesito_docs = segment_documents(full_text, quesito_docs)

    # 5. Classificar + extrair items
    cascade = build_default_cascade()
    diag_docs: list[dict] = []
    bloco_idx = 0

    for doc in quesito_docs:
        if not doc.text:
            diag_docs.append({'id': doc.id, 'reason': 'no_text'})
            continue

        clean = normalize_text(doc.text)
        match = cascade.classify(doc, context)

        blocks = split_into_blocks(clean)
        n_items_doc = 0

        for header_text, body_text in blocks:
            items = extract_items(body_text)
            if not items:
                continue
            for raw in items:
                result.add(_build_quesito(raw, header_text, bloco_idx, match))
            n_items_doc += len(items)
            bloco_idx += 1

        diag_docs.append({
            'id': doc.id,
            'signer': doc.signer,
            'parte': match.party,
            'parte_nome': match.parte_nome,
            'strategy': match.strategy_name,
            'rule': match.rule_name,
            'confidence': match.confidence,
            'n_blocks': len(blocks),
            'n_items': n_items_doc,
        })

    result.diagnostics['documents'] = diag_docs

    # 6. Dedup per-block
    result.reclamante = dedup_per_block(result.reclamante)
    result.reclamada = dedup_per_block(result.reclamada)
    result.juizo = dedup_per_block(result.juizo)

    return result


def _filter_pre_laudo_quesitos(docs: list[PJeDocument]) -> list[PJeDocument]:
    """Filtra docs tipo 'quesitos' juntados ANTES do laudo pericial."""
    laudo_date = find_laudo_date(docs)
    out: list[PJeDocument] = []
    for d in docs:
        if not is_quesito_doc_type(d):
            continue
        if laudo_date and d.juntada_date and d.juntada_date >= laudo_date:
            continue  # pós-laudo = esclarecimento
        out.append(d)
    return out


def _build_quesito(
    raw,
    header: str,
    bloco_idx: int,
    match: ClassificationMatch,
) -> Quesito:
    """Constrói Quesito a partir de RawItem + ClassificationMatch."""
    parte = match.party or ''  # '' → vai para unmatched
    return Quesito.from_raw(
        raw=raw,
        block_header=header,
        bloco_idx=bloco_idx,
        parte=parte if parte else 'reclamante',  # placeholder; add() vê parte=''
        parte_nome=match.parte_nome,
    ) if parte else Quesito(
        numero=raw.numero,
        texto=raw.texto,
        parte='',  # type: ignore[arg-type]
        parte_nome='',
        bloco_header=header,
        bloco_idx=bloco_idx,
        sub_items=list(raw.sub_items),
    )
