#!/usr/bin/env python3
"""
SmartFlow — Indexa laudos periciais em chunks para RAG de esclarecimentos.

Reutiliza o chunking de indexar_conhecimento.py e grava na tabela processo_chunks
vinculada ao processo. Usado pelo módulo de esclarecimentos para buscar trechos
relevantes ao gerar respostas.

Uso:
  python3 indexar_laudo.py <processo_id> <texto_laudo>
"""

import sys
import json
import logging
from pathlib import Path


try:
    from config import get_logger
    log = get_logger("indexar_laudo")
except ImportError:
    log = logging.getLogger("smartflow.indexar_laudo")

from database.supabase_client import _post, _get, _delete
from indexar_conhecimento import chunk_text, generate_embeddings

# ============================================================
# CHUNKING DE LAUDO
# ============================================================

CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200


def indexar_laudo_chunks(processo_id: str, texto_laudo: str,
                         tipo_documento: str = "laudo") -> int:
    """Indexa um laudo em chunks com embeddings no Supabase.

    Args:
        processo_id: UUID do processo no Supabase
        texto_laudo: texto completo do laudo
        tipo_documento: tipo do documento ("laudo", "impugnacao", "manifestacao")

    Returns:
        Número de chunks indexados
    """
    if not texto_laudo or len(texto_laudo) < 100:
        log.warning("Texto muito curto para indexar (%d chars)", len(texto_laudo) if texto_laudo else 0)
        return 0

    # Verificar se já tem chunks deste tipo para este processo
    existing = _get(
        f"processo_chunks?processo_id=eq.{processo_id}"
        f"&tipo_documento=eq.{tipo_documento}&select=id"
    )
    if existing:
        log.info("Removendo %d chunks antigos (tipo=%s)", len(existing), tipo_documento)
        _delete(
            f"processo_chunks?processo_id=eq.{processo_id}"
            f"&tipo_documento=eq.{tipo_documento}"
        )

    # Chunking
    chunks = chunk_text(texto_laudo, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP)
    if not chunks:
        return 0

    log.info("Gerando embeddings para %d chunks...", len(chunks))
    embeddings = generate_embeddings(chunks)

    # Preparar records para inserção
    records = []
    for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        records.append({
            "processo_id": processo_id,
            "conteudo": chunk,
            "tipo_documento": tipo_documento,
            "chunk_index": i,
            "embedding": emb,
        })

    # Inserir em batches
    batch_size = 50
    total = 0
    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        try:
            _post("processo_chunks", batch)
            total += len(batch)
        except Exception as e:
            log.error("Erro inserindo batch %d: %s", i // batch_size, e)

    log.info("Indexados %d/%d chunks para processo %s", total, len(chunks), processo_id[:8])
    return total


def buscar_chunks_laudo(query: str, processo_id: str,
                        top_k: int = 5, threshold: float = 0.3) -> list[str]:
    """Busca chunks relevantes do laudo para uma pergunta.

    Args:
        query: pergunta de esclarecimento
        processo_id: UUID do processo
        top_k: número máximo de chunks
        threshold: similaridade mínima

    Returns:
        Lista de textos dos chunks mais relevantes
    """
    from indexar_conhecimento import get_model
    import numpy as np

    # Gerar embedding da query
    model = get_model()
    query_emb = model.encode([query])[0]

    # Buscar todos os chunks do processo
    chunks = _get(
        f"processo_chunks?processo_id=eq.{processo_id}"
        f"&select=conteudo,embedding&order=chunk_index"
    )

    if not chunks:
        log.info("Nenhum chunk encontrado para processo %s", processo_id[:8])
        return []

    # Calcular similaridade por cosseno
    results = []
    for chunk in chunks:
        emb = chunk.get("embedding")
        if not emb:
            continue
        emb_arr = np.array(emb)
        similarity = np.dot(query_emb, emb_arr) / (
            np.linalg.norm(query_emb) * np.linalg.norm(emb_arr) + 1e-8
        )
        if similarity >= threshold:
            results.append((similarity, chunk["conteudo"]))

    # Ordenar por similaridade e retornar top_k
    results.sort(key=lambda x: x[0], reverse=True)
    return [text for _, text in results[:top_k]]


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Uso: python3 indexar_laudo.py <processo_id> <arquivo_laudo>")
        sys.exit(1)

    from esclarecimentos.upload_laudo import converter_para_texto

    processo_id = sys.argv[1]
    arquivo = sys.argv[2]

    texto = converter_para_texto(arquivo)
    if not texto:
        print(f"Erro: não foi possível extrair texto de {arquivo}")
        sys.exit(1)

    n = indexar_laudo_chunks(processo_id, texto)
    print(f"Indexados {n} chunks para processo {processo_id[:8]}")
