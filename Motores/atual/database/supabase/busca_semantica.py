"""Busca semântica via pgvector (RPC) + fallback client-side."""
from __future__ import annotations

import json
import threading

from ._http import _get, _request, log

_embedding_model = None
_embedding_lock = threading.Lock()


def _get_embedding_model():
    """Carrega o modelo de embeddings (lazy, thread-safe)."""
    global _embedding_model
    if _embedding_model is None:
        with _embedding_lock:
            if _embedding_model is None:  # double-check após lock
                from sentence_transformers import SentenceTransformer
                _embedding_model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
    return _embedding_model


def buscar_conhecimento(query, tipo=None, top_k=5, threshold=0.3):
    """
    Busca semântica na base de conhecimento via RPC (server-side pgvector).

    Args:
        query: texto de busca (ex: "análise de ruído em fábrica")
        tipo: filtrar por tipo (laudo_referencia, norma_regulamentadora, guia, impugnacao)
        top_k: número máximo de resultados
        threshold: similaridade mínima (0-1)

    Returns:
        Lista de dicts com titulo, tipo, conteudo, similarity
    """
    model = _get_embedding_model()
    query_embedding = model.encode([query])[0].tolist()

    # Chamar RPC match_documents (busca server-side, muito mais rápido)
    try:
        rpc_params = {
            "query_embedding": query_embedding,
            "match_threshold": threshold,
            "match_count": top_k,
        }
        if tipo:
            rpc_params["filter_tipo"] = tipo

        results = _request("rpc/match_documents", method="POST", data=rpc_params)
        return [
            {
                'id': r['id'],
                'titulo': r.get('titulo', ''),
                'tipo': r.get('tipo', ''),
                'conteudo': r.get('conteudo', ''),
                'similarity': round(r.get('similarity', 0), 4),
            }
            for r in (results or [])
        ]
    except Exception as e:
        log.warning("RPC match_documents falhou, usando fallback client-side: %s", e)
        return _buscar_conhecimento_fallback(query_embedding, tipo, top_k, threshold)


def _buscar_conhecimento_fallback(query_embedding, tipo=None, top_k=5, threshold=0.3):
    """Fallback client-side caso RPC falhe."""
    import numpy as np

    filter_query = "documentos_conhecimento?select=id,titulo,tipo,conteudo,embedding"
    if tipo:
        filter_query += f"&tipo=eq.{tipo}"
    filter_query += "&limit=500"

    try:
        rows = _get(filter_query)
    except Exception as e:
        log.warning("Erro ao buscar base_conhecimento: %s", e)
        return []

    if not rows:
        return []

    query_emb = np.array(query_embedding, dtype=np.float32)
    results = []
    for row in rows:
        emb_str = row.get('embedding')
        if not emb_str:
            continue
        try:
            emb = np.array(json.loads(emb_str) if isinstance(emb_str, str) else emb_str, dtype=np.float32)
            sim = float(np.dot(query_emb, emb) / (np.linalg.norm(query_emb) * np.linalg.norm(emb) + 1e-8))
            if sim >= threshold:
                results.append({
                    'id': row['id'], 'titulo': row.get('titulo', ''),
                    'tipo': row.get('tipo', ''), 'conteudo': row.get('conteudo', ''),
                    'similarity': round(sim, 4),
                })
        except (json.JSONDecodeError, ValueError):
            continue

    results.sort(key=lambda x: x['similarity'], reverse=True)
    return results[:top_k]


def buscar_processos_similares(query, numero_processo_excluir=None, top_k=3, threshold=0.3):
    """
    Busca semântica nos chunks de processos via RPC (server-side pgvector).

    Args:
        query: texto de busca (cargo + atividades + agentes)
        numero_processo_excluir: número do processo atual (excluir)
        top_k: número máximo de resultados
        threshold: similaridade mínima (0-1)

    Returns:
        Lista de dicts com numero_processo, conteudo, similarity, tipo_documento
    """
    model = _get_embedding_model()
    query_embedding = model.encode([query])[0].tolist()

    try:
        rpc_params = {
            "query_embedding": query_embedding,
            "match_threshold": threshold,
            "match_count": top_k * 3,  # buscar mais para deduplica por processo
        }
        if numero_processo_excluir:
            rpc_params["exclude_numero"] = numero_processo_excluir

        results = _request("rpc/match_similar_processes", method="POST", data=rpc_params)

        # Deduplicar por processo (1 resultado por processo)
        vistos = set()
        filtrados = []
        for r in (results or []):
            num = r.get('numero_processo', '')
            if num in vistos:
                continue
            vistos.add(num)
            filtrados.append({
                'numero_processo': num,
                'conteudo': r.get('conteudo', ''),
                'tipo_documento': r.get('tipo_documento', ''),
                'similarity': round(r.get('similarity', 0), 4),
            })
            if len(filtrados) >= top_k:
                break

        return filtrados
    except Exception as e:
        log.warning("RPC match_similar_processes falhou: %s", e)
        return []
