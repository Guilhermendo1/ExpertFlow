#!/usr/bin/env python3
"""
Upload de arquivos para Supabase Storage.
Sobe Templates, Checklists, Pré-Laudos e PDFs para os buckets correspondentes.
"""

import os
import sys
import ssl
import json
import time
import urllib.request
import mimetypes
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent

# Carregar .env manualmente
_env_path = BASE_DIR / ".env"
if _env_path.exists():
    for line in _env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY")

# SSL context (macOS fix)
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def upload_file(bucket: str, file_path: Path, storage_path: str = None) -> bool:
    """
    Faz upload de um arquivo para o Supabase Storage.

    Args:
        bucket: nome do bucket
        file_path: caminho local do arquivo
        storage_path: caminho no storage (default: nome do arquivo)

    Returns:
        True se sucesso
    """
    if storage_path is None:
        storage_path = file_path.name

    # Detectar MIME type
    mime_type, _ = mimetypes.guess_type(str(file_path))
    if mime_type is None:
        mime_type = "application/octet-stream"

    # Ler arquivo
    with open(file_path, "rb") as f:
        data = f.read()

    # Encode storage_path para URL
    encoded_path = urllib.parse.quote(storage_path, safe="/")
    url = f"{SUPABASE_URL}/storage/v1/object/{bucket}/{encoded_path}"

    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "apikey": SUPABASE_KEY,
        "Content-Type": mime_type,
        "x-upsert": "true",  # Sobrescreve se existir
    })

    try:
        resp = urllib.request.urlopen(req, context=CTX)
        return True
    except urllib.error.HTTPError as e:
        error_body = e.read().decode()
        print(f"    ✗ Erro {e.code}: {error_body[:200]}")
        return False


def upload_directory(bucket: str, local_dir: Path, prefix: str = "", extensions: set = None):
    """
    Faz upload de todos os arquivos de um diretório.

    Args:
        bucket: nome do bucket
        local_dir: diretório local
        prefix: prefixo no storage (subpasta)
        extensions: extensões permitidas (ex: {'.docx', '.pdf'})
    """
    if not local_dir.exists():
        print(f"  ✗ Diretório não encontrado: {local_dir}")
        return 0, 0

    files = []
    for f in sorted(local_dir.rglob("*")):
        if f.is_file():
            if extensions and f.suffix.lower() not in extensions:
                continue
            # Ignorar arquivos temporários
            if f.name.startswith(".") or f.name.startswith("~"):
                continue
            files.append(f)

    total = len(files)
    success = 0
    total_size = 0

    print(f"\n  Bucket: {bucket}")
    print(f"  Diretório: {local_dir}")
    print(f"  Arquivos: {total}")

    for i, f in enumerate(files, 1):
        # Calcular path relativo (mantém subpastas)
        rel_path = f.relative_to(local_dir)
        storage_path = f"{prefix}/{rel_path}" if prefix else str(rel_path)

        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  [{i}/{total}] {rel_path} ({size_mb:.1f}MB)...", end=" ", flush=True)

        if upload_file(bucket, f, storage_path):
            print("✓")
            success += 1
            total_size += f.stat().st_size
        else:
            print("✗")

        # Rate limiting (evitar 429)
        if i % 10 == 0:
            time.sleep(1)

    size_mb = total_size / (1024 * 1024)
    print(f"\n  Resultado: {success}/{total} arquivos ({size_mb:.1f}MB)")
    return success, total


def main():
    print("=" * 70)
    print("UPLOAD PARA SUPABASE STORAGE")
    print("=" * 70)

    if not SUPABASE_URL or not SUPABASE_KEY:
        print("✗ Erro: SUPABASE_URL e SUPABASE_SERVICE_KEY devem estar no .env")
        sys.exit(1)

    # Determinar o que subir
    what = sys.argv[1] if len(sys.argv) > 1 else "all"

    results = {}

    if what in ("all", "templates"):
        print("\n" + "=" * 40)
        print("TEMPLATES")
        print("=" * 40)
        s, t = upload_directory(
            bucket="templates",
            local_dir=BASE_DIR / "Templates",
            extensions={".docx", ".doc", ".md", ".txt"},
        )
        results["templates"] = (s, t)

    if what in ("all", "checklists"):
        print("\n" + "=" * 40)
        print("CHECKLISTS")
        print("=" * 40)
        s, t = upload_directory(
            bucket="checklists",
            local_dir=BASE_DIR / "Checklist",
            extensions={".docx"},
        )
        results["checklists"] = (s, t)

    if what in ("all", "pre-laudos", "prelaudos"):
        print("\n" + "=" * 40)
        print("PRÉ-LAUDOS")
        print("=" * 40)
        s, t = upload_directory(
            bucket="pre-laudos",
            local_dir=BASE_DIR / "Pre_Laudos",
            extensions={".docx"},
        )
        results["pre-laudos"] = (s, t)

    if what in ("all", "pdfs", "processos"):
        print("\n" + "=" * 40)
        print("PROCESSOS (PDFs)")
        print("=" * 40)
        print("  ⚠ PDFs totalizam ~3.1GB (limite gratuito: 1GB)")
        print("  Subindo apenas os 10 mais recentes...")

        pdf_dir = BASE_DIR / "Processos"
        if pdf_dir.exists():
            pdfs = sorted(pdf_dir.glob("*.pdf"), key=lambda f: f.stat().st_mtime, reverse=True)[:10]
            success = 0
            for i, f in enumerate(pdfs, 1):
                size_mb = f.stat().st_size / (1024 * 1024)
                print(f"  [{i}/{len(pdfs)}] {f.name} ({size_mb:.1f}MB)...", end=" ", flush=True)
                if upload_file("processospdf", f):
                    print("✓")
                    success += 1
                else:
                    print("✗")
                time.sleep(0.5)
            results["processos"] = (success, len(pdfs))
        else:
            print("  ✗ Pasta Processos/ não encontrada")

    # Resumo
    print("\n" + "=" * 70)
    print("RESUMO")
    print("=" * 70)
    for name, (s, t) in results.items():
        status = "✓" if s == t else "⚠"
        print(f"  {status} {name}: {s}/{t} arquivos")
    print("=" * 70)


if __name__ == "__main__":
    main()
