#!/usr/bin/env python3
"""
Indexa TODOS os processos (arquivos .txt) no Supabase vector store.
Uso: python3 indexar_todos.py [--force]
"""
import sys, os, time, re
from pathlib import Path

# Configurar paths
BASE = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Carregar .env
env_path = BASE / ".env"
if env_path.exists():
    for line in env_path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ[k.strip()] = v.strip()

from indexar_processos import indexar_processo, processo_ja_indexado

def extrair_numero(filename):
    """Extrai número do processo do nome do arquivo."""
    m = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', filename)
    return m.group(1) if m else None

def main():
    force = "--force" in sys.argv
    txt_dir = BASE / "Dados" / "txt"

    arquivos = sorted(txt_dir.glob("*.txt"))
    print(f"{'='*60}")
    print(f"INDEXAÇÃO EM MASSA — {len(arquivos)} arquivos")
    print(f"Force: {force}")
    print(f"{'='*60}\n")

    total = len(arquivos)
    indexados = 0
    pulados = 0
    erros = 0
    t_start = time.time()

    for i, arq in enumerate(arquivos, 1):
        numero = extrair_numero(arq.name)
        if not numero:
            print(f"[{i}/{total}] ⚠ Número não encontrado: {arq.name}")
            erros += 1
            continue

        # Verificar se já indexado
        if not force and processo_ja_indexado(numero):
            print(f"[{i}/{total}] ⏭ Já indexado: {numero}")
            pulados += 1
            continue

        # Ler texto
        try:
            texto = arq.read_text(errors='replace')
            texto = texto.replace("\x00", "").replace("\ufffd", "")
        except Exception as e:
            print(f"[{i}/{total}] ✗ Erro leitura: {arq.name}: {e}")
            erros += 1
            continue

        if len(texto) < 100:
            print(f"[{i}/{total}] ⚠ Texto muito curto ({len(texto)} chars): {numero}")
            erros += 1
            continue

        # Indexar
        t0 = time.time()
        try:
            n = indexar_processo(numero, texto, force=force)
            dt = time.time() - t0
            if n > 0:
                print(f"[{i}/{total}] ✓ {numero}: {n} chunks ({dt:.1f}s)")
                indexados += 1
            elif n == -1:
                print(f"[{i}/{total}] ⏭ Já indexado: {numero}")
                pulados += 1
            else:
                print(f"[{i}/{total}] ⚠ 0 chunks: {numero}")
                erros += 1
        except Exception as e:
            print(f"[{i}/{total}] ✗ Erro: {numero}: {e}")
            erros += 1

    elapsed = time.time() - t_start
    print(f"\n{'='*60}")
    print(f"CONCLUÍDO em {elapsed:.0f}s ({elapsed/60:.1f}min)")
    print(f"  ✓ Indexados: {indexados}")
    print(f"  ⏭ Pulados:   {pulados}")
    print(f"  ✗ Erros:     {erros}")
    print(f"  Total:       {total}")
    print(f"{'='*60}")

if __name__ == "__main__":
    main()
