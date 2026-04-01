#!/usr/bin/env python3
"""
SmartFlow — Indexa Base de Conhecimento no Supabase com embeddings vetoriais.
Extrai texto de laudos .doc/.docx, .md, .json e gera embeddings com sentence-transformers.
"""

import os
import sys
import json
import re
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from supabase_client import _post, _get, _delete

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
CONHECIMENTO_DIR = BASE_DIR / "Base_Conhecimento"
LAUDOS_REF_DIR = CONHECIMENTO_DIR / "Laudos_Referencia"
NRS_DIR = CONHECIMENTO_DIR / "NRs"
TEMPLATES_RESP_DIR = CONHECIMENTO_DIR / "Templates_Respostas"

# Tamanho máximo de cada chunk (em caracteres)
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200


# ============================================================
# EXTRAÇÃO DE TEXTO
# ============================================================

def extract_text_docx(filepath):
    """Extrai texto de .docx usando python-docx."""
    try:
        from docx import Document
        doc = Document(str(filepath))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n".join(paragraphs)
    except Exception as e:
        print(f"    ⚠ Erro docx {filepath.name}: {e}")
        return None


def extract_text_doc(filepath):
    """Extrai texto de .doc usando textutil (macOS) ou antiword.
    Filtra dados binários e limita tamanho."""
    text = None

    try:
        # macOS: textutil converte .doc para texto
        result = subprocess.run(
            ["textutil", "-convert", "txt", "-stdout", str(filepath)],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0 and result.stdout.strip():
            text = result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    if not text:
        try:
            result = subprocess.run(
                ["antiword", str(filepath)],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                text = result.stdout
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

    if not text:
        print(f"    ⚠ Não foi possível extrair texto de {filepath.name}")
        return None

    # Filtrar lixo binário: remover linhas com muitos chars não-imprimíveis
    clean_lines = []
    for line in text.split("\n"):
        # Contar chars imprimíveis vs total
        printable = sum(1 for c in line if c.isprintable() or c in '\t\n')
        if len(line) > 0 and printable / len(line) < 0.7:
            continue  # Linha com >30% lixo binário
        line = line.strip()
        if line and len(line) > 2:
            clean_lines.append(line)

    clean_text = "\n".join(clean_lines)

    # Se o texto limpo é muito pequeno comparado ao arquivo, provavelmente falhou
    if len(clean_text) < 500:
        print(f"    ⚠ Texto extraído muito curto ({len(clean_text)} chars), pode estar corrompido")
        return clean_text if len(clean_text) > 100 else None

    # Limitar a 200KB de texto (laudos grandes têm imagens que geram lixo)
    MAX_TEXT = 200_000
    if len(clean_text) > MAX_TEXT:
        clean_text = clean_text[:MAX_TEXT]
        print(f"    ⚠ Texto truncado para {MAX_TEXT} chars")

    return clean_text


def extract_text_md(filepath):
    """Lê arquivo markdown."""
    return filepath.read_text(encoding="utf-8")


def extract_text_json(filepath):
    """Converte JSON estruturado para texto legível."""
    data = json.loads(filepath.read_text(encoding="utf-8"))
    return _json_to_text(data)


def _json_to_text(obj, prefix=""):
    """Converte JSON aninhado para texto legível."""
    lines = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            if isinstance(val, (dict, list)):
                lines.append(f"{prefix}{key}:")
                lines.append(_json_to_text(val, prefix + "  "))
            else:
                lines.append(f"{prefix}{key}: {val}")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            if isinstance(item, (dict, list)):
                lines.append(_json_to_text(item, prefix + "  "))
            else:
                lines.append(f"{prefix}- {item}")
    else:
        lines.append(f"{prefix}{obj}")
    return "\n".join(lines)


# ============================================================
# CHUNKING
# ============================================================

def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Divide texto em chunks com overlap."""
    if not text or len(text) <= chunk_size:
        return [text] if text else []

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size

        # Tentar cortar em parágrafo ou sentença
        if end < len(text):
            # Procurar último \n\n antes do limite
            last_para = text.rfind("\n\n", start, end)
            if last_para > start + chunk_size // 2:
                end = last_para
            else:
                # Procurar último ". " antes do limite
                last_sent = text.rfind(". ", start, end)
                if last_sent > start + chunk_size // 2:
                    end = last_sent + 1

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        start = end - overlap if end < len(text) else len(text)

    return chunks


# ============================================================
# EMBEDDINGS
# ============================================================

_model = None

def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        print("  Carregando modelo de embeddings...")
        _model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
        print("  ✓ Modelo carregado (384 dimensões)")
    return _model


def generate_embeddings(texts):
    """Gera embeddings para uma lista de textos."""
    model = get_model()
    embeddings = model.encode(texts, show_progress_bar=len(texts) > 10)
    return embeddings.tolist()


# ============================================================
# UPLOAD PARA SUPABASE
# ============================================================

def upload_documents(docs):
    """Envia documentos com embeddings para o Supabase."""
    if not docs:
        return 0

    # Gerar embeddings em batch
    texts = [d["conteudo"] for d in docs]
    print(f"  Gerando embeddings para {len(texts)} chunks...")
    embeddings = generate_embeddings(texts)

    # Preparar records (remover null bytes que PostgreSQL rejeita)
    records = []
    for doc, emb in zip(docs, embeddings):
        conteudo = doc["conteudo"].replace("\x00", "").replace("\\u0000", "")
        titulo = doc["titulo"].replace("\x00", "")
        records.append({
            "titulo": titulo,
            "tipo": doc["tipo"],
            "fonte": doc.get("fonte"),
            "conteudo": conteudo,
            "metadata": json.dumps(doc.get("metadata", {})),
            "embedding": str(emb),
        })

    # Upload em lotes
    BATCH = 50
    total = 0
    for i in range(0, len(records), BATCH):
        batch = records[i:i + BATCH]
        result = _post("documentos_conhecimento", batch)
        total += len(result)

    return total


# ============================================================
# PROCESSAMENTO POR TIPO
# ============================================================

def processar_laudos_referencia():
    """Processa os 28 laudos de referência."""
    print("\n=== LAUDOS DE REFERÊNCIA ===")

    if not LAUDOS_REF_DIR.exists():
        print("  ⚠ Diretório não encontrado")
        return 0

    docs = []
    files = list(LAUDOS_REF_DIR.rglob("*.doc")) + list(LAUDOS_REF_DIR.rglob("*.docx"))
    print(f"  {len(files)} arquivos encontrados")

    for filepath in sorted(files):
        print(f"  → {filepath.name[:60]}...")

        if filepath.suffix == ".docx":
            text = extract_text_docx(filepath)
        else:
            text = extract_text_doc(filepath)

        if not text or len(text) < 100:
            print(f"    ⚠ Texto muito curto ou vazio, pulando")
            continue

        # Extrair metadata do nome do arquivo
        metadata = {"arquivo": filepath.name, "chars": len(text)}
        nome = filepath.stem
        if "INS+PER" in nome:
            metadata["tipo_laudo"] = "INS+PER"
        elif "PER" in nome:
            metadata["tipo_laudo"] = "PER"
        elif "INS" in nome:
            metadata["tipo_laudo"] = "INS"
        if "CORREÇÃO" in nome:
            metadata["status"] = "correção"
        elif "OK" in nome:
            metadata["status"] = "aprovado"

        # Extrair localidade
        for loc, label in [("CAJ", "Cajamar"), ("EMBU", "Embu das Artes"), ("ITV", "Itapecerica")]:
            if loc in nome:
                metadata["localidade"] = label

        # Chunkar
        chunks = chunk_text(text)
        print(f"    {len(text)} chars → {len(chunks)} chunks")

        for i, chunk in enumerate(chunks):
            docs.append({
                "titulo": f"{filepath.stem} (parte {i+1}/{len(chunks)})",
                "tipo": "laudo_referencia",
                "fonte": filepath.name,
                "conteudo": chunk,
                "metadata": {**metadata, "chunk": i + 1, "total_chunks": len(chunks)},
            })

    total = upload_documents(docs)
    print(f"  ✓ {total} chunks indexados")
    return total


def processar_normas():
    """Processa NR15, NR16, CLT."""
    print("\n=== NORMAS REGULAMENTADORAS ===")

    if not NRS_DIR.exists():
        print("  ⚠ Diretório não encontrado")
        return 0

    docs = []
    for filepath in sorted(NRS_DIR.glob("*.json")):
        print(f"  → {filepath.name}")
        text = extract_text_json(filepath)
        if not text:
            continue

        chunks = chunk_text(text)
        print(f"    {len(text)} chars → {len(chunks)} chunks")

        norma_nome = filepath.stem.replace("_resumo_pericial", "").replace("_pericias", "")
        for i, chunk in enumerate(chunks):
            docs.append({
                "titulo": f"{norma_nome.upper()} (parte {i+1}/{len(chunks)})",
                "tipo": "norma_regulamentadora",
                "fonte": filepath.name,
                "conteudo": chunk,
                "metadata": {"norma": norma_nome, "chunk": i + 1, "total_chunks": len(chunks)},
            })

    total = upload_documents(docs)
    print(f"  ✓ {total} chunks indexados")
    return total


def processar_guia():
    """Processa BASE_CONHECIMENTO_LAUDOS.md."""
    print("\n=== GUIA DE CONHECIMENTO ===")

    md_path = CONHECIMENTO_DIR / "BASE_CONHECIMENTO_LAUDOS.md"
    if not md_path.exists():
        print("  ⚠ Arquivo não encontrado")
        return 0

    print(f"  → {md_path.name}")
    text = extract_text_md(md_path)

    # Dividir por seções (## headers)
    sections = re.split(r'\n(?=## )', text)
    docs = []

    for section in sections:
        title_match = re.match(r'^##\s+(.+)', section)
        title = title_match.group(1).strip() if title_match else "Introdução"

        chunks = chunk_text(section)
        for i, chunk in enumerate(chunks):
            docs.append({
                "titulo": f"Guia: {title}" + (f" ({i+1}/{len(chunks)})" if len(chunks) > 1 else ""),
                "tipo": "guia",
                "fonte": "BASE_CONHECIMENTO_LAUDOS.md",
                "conteudo": chunk,
                "metadata": {"secao": title, "chunk": i + 1},
            })

    print(f"  {len(text)} chars → {len(docs)} chunks")
    total = upload_documents(docs)
    print(f"  ✓ {total} chunks indexados")
    return total


def processar_impugnacoes():
    """Processa templates de resposta a impugnações."""
    print("\n=== TEMPLATES DE IMPUGNAÇÕES ===")

    if not TEMPLATES_RESP_DIR.exists():
        print("  ⚠ Diretório não encontrado")
        return 0

    docs = []
    for filepath in sorted(TEMPLATES_RESP_DIR.glob("*.json")):
        print(f"  → {filepath.name}")
        data = json.loads(filepath.read_text(encoding="utf-8"))

        # Processar cada categoria separadamente
        for cat in data.get("categorias", []):
            cat_nome = cat.get("categoria", "")
            text = _json_to_text(cat)

            docs.append({
                "titulo": f"Impugnação: {cat_nome}",
                "tipo": "impugnacao",
                "fonte": filepath.name,
                "conteudo": text,
                "metadata": {"categoria": cat_nome},
            })

    # Boas práticas como documento separado
    if data.get("boas_praticas_resposta"):
        docs.append({
            "titulo": "Boas Práticas: Resposta a Impugnações",
            "tipo": "impugnacao",
            "fonte": filepath.name if filepath else "impugnacoes_comuns.json",
            "conteudo": "\n".join(f"- {p}" for p in data["boas_praticas_resposta"]),
            "metadata": {"tipo_conteudo": "boas_praticas"},
        })

    print(f"  {len(docs)} documentos")
    total = upload_documents(docs)
    print(f"  ✓ {total} chunks indexados")
    return total


# ============================================================
# MAIN
# ============================================================

def main():
    print("=" * 60)
    print("SmartFlow — Indexação da Base de Conhecimento")
    print("=" * 60)

    # Limpar tabela existente
    print("\nLimpando índice anterior...")
    _delete("documentos_conhecimento?id=not.is.null")
    print("  ✓ Tabela limpa")

    total = 0
    total += processar_guia()
    total += processar_normas()
    total += processar_impugnacoes()
    total += processar_laudos_referencia()

    print("\n" + "=" * 60)
    print(f"INDEXAÇÃO CONCLUÍDA — {total} chunks no vector store")
    print("=" * 60)


if __name__ == "__main__":
    main()
