#!/usr/bin/env python3
"""
Indexação de textos de processos judiciais para busca semântica (RAG).
Chunka o texto, gera embeddings e salva no Supabase (tabela processo_chunks).

Reutiliza o modelo e lógica de chunking do indexar_conhecimento.py.
"""

import os
import sys
import json
import ssl
import urllib.request
import urllib.parse
from pathlib import Path

# ============================================================
# CONFIG
# ============================================================

CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200
BATCH_SIZE = 50

_BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
_env_path = _BASE_DIR / ".env"
_env_vars = {}
if _env_path.exists():
    for line in _env_path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            _env_vars[k.strip()] = v.strip()

SUPABASE_URL = _env_vars.get("SUPABASE_URL", os.environ.get("SUPABASE_URL", ""))
SUPABASE_KEY = _env_vars.get("SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_SERVICE_KEY", ""))

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

# Embedding model (lazy load)
_model = None


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
    return _model


# ============================================================
# CHUNKING (mesma lógica do indexar_conhecimento.py)
# ============================================================

def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Divide texto em chunks com overlap, cortando em parágrafos/sentenças."""
    if not text or len(text) <= chunk_size:
        return [text] if text else []

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size

        if end < len(text):
            last_para = text.rfind("\n\n", start, end)
            if last_para > start + chunk_size // 2:
                end = last_para
            else:
                last_sent = text.rfind(". ", start, end)
                if last_sent > start + chunk_size // 2:
                    end = last_sent + 1

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        start = end - overlap if end < len(text) else len(text)

    return chunks


# ============================================================
# SUPABASE HELPERS
# ============================================================

def _request(url, method="GET", data=None):
    """Request ao Supabase."""
    full_url = f"{SUPABASE_URL}/rest/v1/{url}"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(full_url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, context=_SSL_CTX) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text.strip() else []
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8")
        print(f"  ERRO {e.code}: {err[:200]}")
        return []


def _rpc(func_name, params):
    """Chama função RPC no Supabase."""
    url = f"{SUPABASE_URL}/rest/v1/rpc/{func_name}"
    data = json.dumps(params).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, context=_SSL_CTX) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text.strip() else []
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8")
        print(f"  ERRO RPC {e.code}: {err[:200]}")
        return []


# ============================================================
# INDEXAÇÃO
# ============================================================

def processo_ja_indexado(numero_processo):
    """Verifica se o processo já tem chunks indexados."""
    result = _request(
        f"processo_chunks?numero_processo=eq.{urllib.parse.quote(numero_processo)}&select=id&limit=1"
    )
    return len(result) > 0


def limpar_chunks_processo(numero_processo):
    """Remove chunks existentes de um processo (para reindexação)."""
    _request(
        f"processo_chunks?numero_processo=eq.{urllib.parse.quote(numero_processo)}",
        method="DELETE"
    )


def indexar_processo(numero_processo, texto_completo, tipo_documento=None, processo_id=None, force=False):
    """
    Indexa um processo judicial no vector store.

    Args:
        numero_processo: número do processo (ex: "1000158-67.2026.5.02.0221")
        texto_completo: texto extraído do PDF
        tipo_documento: tipo do documento (peticao, ata, ppp, etc.)
        processo_id: UUID do processo no Supabase (opcional)
        force: reindexar mesmo se já existir

    Returns:
        Número de chunks indexados
    """
    if not texto_completo or not numero_processo:
        return 0

    # Verificar se já indexado
    if not force and processo_ja_indexado(numero_processo):
        return -1  # Já indexado

    # Limpar chunks anteriores se reindexando
    if force:
        limpar_chunks_processo(numero_processo)

    # Limpar null bytes e caracteres problemáticos
    texto_limpo = texto_completo.replace("\x00", "").replace("\ufffd", "")

    # Chunkar
    chunks = chunk_text(texto_limpo)
    if not chunks:
        return 0

    print(f"  → {len(chunks)} chunks ({len(texto_limpo)} chars)")

    # Gerar embeddings
    model = _get_model()
    embeddings = model.encode(chunks, show_progress_bar=False)

    # Preparar records
    records = []
    for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        record = {
            "numero_processo": numero_processo,
            "tipo_documento": tipo_documento,
            "chunk_index": i,
            "conteudo": chunk,
            "embedding": emb.tolist(),
            "metadata": json.dumps({
                "chunk_total": len(chunks),
                "char_count": len(chunk),
            }),
        }
        if processo_id:
            record["processo_id"] = processo_id
        records.append(record)

    # Upload em batches
    total_ok = 0
    for batch_start in range(0, len(records), BATCH_SIZE):
        batch = records[batch_start:batch_start + BATCH_SIZE]
        result = _request("processo_chunks", method="POST", data=batch)
        if result:
            total_ok += len(batch)

    print(f"  ✓ {total_ok}/{len(chunks)} chunks indexados")
    return total_ok


# ============================================================
# BUSCA SEMÂNTICA
# ============================================================

def buscar_chunks(query, numero_processo=None, top_k=5, threshold=0.3):
    """
    Busca semântica nos chunks de processos.
    Usa busca client-side: baixa chunks do processo e calcula similaridade localmente.

    Args:
        query: texto de busca
        numero_processo: filtrar por processo específico
        top_k: número máximo de resultados
        threshold: similaridade mínima (0-1)

    Returns:
        Lista de dicts com conteudo, similarity, tipo_documento, etc.
    """
    import numpy as np

    model = _get_model()
    query_emb = model.encode([query])[0]

    # Buscar chunks do processo (sem embeddings, para economizar banda)
    filter_url = "processo_chunks?select=id,numero_processo,tipo_documento,chunk_index,conteudo,metadata,embedding"
    if numero_processo:
        filter_url += f"&numero_processo=eq.{urllib.parse.quote(numero_processo)}"
    filter_url += "&order=chunk_index.asc&limit=500"

    chunks = _request(filter_url)
    if not chunks:
        return []

    # Calcular similaridade localmente
    results = []
    for chunk in chunks:
        emb_str = chunk.get("embedding")
        if not emb_str:
            continue

        # Parse embedding (vem como string "[0.1, 0.2, ...]")
        try:
            if isinstance(emb_str, str):
                emb = np.array(json.loads(emb_str), dtype=np.float32)
            elif isinstance(emb_str, list):
                emb = np.array(emb_str, dtype=np.float32)
            else:
                continue
        except (json.JSONDecodeError, ValueError):
            continue

        # Cosine similarity
        sim = float(np.dot(query_emb, emb) / (np.linalg.norm(query_emb) * np.linalg.norm(emb) + 1e-8))

        if sim >= threshold:
            results.append({
                "id": chunk.get("id"),
                "numero_processo": chunk.get("numero_processo"),
                "tipo_documento": chunk.get("tipo_documento"),
                "chunk_index": chunk.get("chunk_index"),
                "conteudo": chunk.get("conteudo"),
                "metadata": chunk.get("metadata"),
                "similarity": round(sim, 4),
            })

    # Ordenar por similaridade e limitar
    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results[:top_k]


# ============================================================
# INDEXAÇÃO EM LOTE
# ============================================================

def indexar_todos_processos(txt_dir=None, force=False):
    """
    Indexa todos os textos de processos disponíveis.

    Args:
        txt_dir: diretório com arquivos .txt (default: Dados/txt/)
        force: reindexar todos
    """
    if txt_dir is None:
        txt_dir = _BASE_DIR / "Dados" / "txt"

    txt_dir = Path(txt_dir)
    if not txt_dir.exists():
        print(f"✗ Diretório não encontrado: {txt_dir}")
        return

    arquivos = sorted(txt_dir.glob("*.txt"))
    print(f"Encontrados {len(arquivos)} arquivos .txt")

    total_chunks = 0
    total_skip = 0
    total_err = 0

    for i, arq in enumerate(arquivos, 1):
        # Extrair número do processo do nome do arquivo
        nome = arq.stem  # "Processo_1000158-67.2026.5.02.0221"
        numero = nome.replace("Processo_", "").strip()

        print(f"\n[{i}/{len(arquivos)}] {numero}")

        try:
            texto = arq.read_text(encoding="utf-8", errors="replace")
            n = indexar_processo(numero, texto, force=force)
            if n == -1:
                print(f"  ⏭ Já indexado")
                total_skip += 1
            elif n > 0:
                total_chunks += n
            else:
                total_err += 1
        except Exception as e:
            print(f"  ✗ Erro: {e}")
            total_err += 1

    print(f"\n{'='*50}")
    print(f"Indexação concluída:")
    print(f"  ✓ {total_chunks} chunks indexados")
    print(f"  ⏭ {total_skip} já indexados")
    print(f"  ✗ {total_err} erros")


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Indexar processos para RAG")
    parser.add_argument("--dir", help="Diretório com .txt", default=None)
    parser.add_argument("--force", action="store_true", help="Reindexar todos")
    parser.add_argument("--processo", help="Indexar processo específico")
    args = parser.parse_args()

    if args.processo:
        txt_dir = Path(args.dir) if args.dir else _BASE_DIR / "Dados" / "txt"
        txt_file = txt_dir / f"Processo_{args.processo}.txt"
        if txt_file.exists():
            texto = txt_file.read_text(encoding="utf-8", errors="replace")
            n = indexar_processo(args.processo, texto, force=args.force)
            print(f"Resultado: {n} chunks")
        else:
            print(f"Arquivo não encontrado: {txt_file}")
    else:
        indexar_todos_processos(args.dir, args.force)
