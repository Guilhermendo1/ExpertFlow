#!/usr/bin/env bash
# ============================================================
# Pipeline de Extração — Processos Trabalhistas (v3.0)
# ============================================================
# DEVE ser executado a partir da raiz da pasta da perita:
#   cd "Anna Paula Marsiglia"
#   bash Motores/atual/extrator/run_pipeline.sh processos/ [opções]
#
# Estrutura esperada:
#   Processos/           ← PDFs dos processos
#   Dados/txt/           ← textos extraídos dos PDFs
#   Dados/json/          ← results.json (fonte única)
#   Motores/atual/extrator/  ← este script + extract_final.py + create_excel.py
#   Base_Pericias.xlsx  ← planilha central
# ============================================================

set -euo pipefail

PDF_DIR=""
EXTRACT_FLAGS=""
PERITO_FILTER=""
NEXT_IS_PERITO=0
NEXT_IS_FILE=0

# ── Caminhos da nova estrutura ────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TXT_DIR="Dados/txt"
JSON_DIR="Dados/json"
RESULTS="$JSON_DIR/results.json"
EXTRACT_PY="$SCRIPT_DIR/extract_final.py"
EXCEL_PY="$SCRIPT_DIR/create_excel.py"
SUPABASE_PY="$SCRIPT_DIR/create_supabase.py"
BACKUP_DIR="Dados/temp"

# ── Parse de argumentos ───────────────────────────────────────
for arg in "$@"; do
    if [[ "$NEXT_IS_PERITO" -eq 1 ]]; then
        PERITO_FILTER="$arg"
        EXTRACT_FLAGS="$EXTRACT_FLAGS --perito \"$arg\""
        NEXT_IS_PERITO=0
        continue
    fi
    if [[ "$NEXT_IS_FILE" -eq 1 ]]; then
        EXTRACT_FLAGS="$EXTRACT_FLAGS $arg"
        NEXT_IS_FILE=0
        continue
    fi
    case "$arg" in
        --all)     EXTRACT_FLAGS="$EXTRACT_FLAGS --all" ;;
        --file)    EXTRACT_FLAGS="$EXTRACT_FLAGS --file"; NEXT_IS_FILE=1 ;;
        --perito)  NEXT_IS_PERITO=1 ;;
        --*)       EXTRACT_FLAGS="$EXTRACT_FLAGS $arg" ;;
        *)         if [[ -d "$arg" ]]; then PDF_DIR="$arg"; fi ;;
    esac
done

# ── Auto-detectar perito pelo nome da pasta workspace ────────
if [[ -z "$PERITO_FILTER" ]]; then
    WORKSPACE_DIR="$(pwd)"
    PERITO_FILTER="$(basename "$WORKSPACE_DIR")"
fi

echo "========================================"
echo " Pipeline v3.1 — Extração por SUMÁRIO  "
echo " Perito: $PERITO_FILTER"
echo "========================================"

# ── Etapa 0: Backup da planilha central ───────────────────────
if [[ -f "Base_Pericias.xlsx" ]]; then
    mkdir -p "$BACKUP_DIR"
    TIMESTAMP=$(date +%Y%m%d_%H%M%S)
    cp "Base_Pericias.xlsx" "$BACKUP_DIR/Base_Pericias_${TIMESTAMP}.xlsx"
    echo ""
    echo "[0/3] Backup: Base_Pericias_${TIMESTAMP}.xlsx → $BACKUP_DIR/"
    # Manter apenas os 5 backups mais recentes
    ls -t "$BACKUP_DIR"/Base_Pericias_*.xlsx 2>/dev/null | tail -n +6 | xargs rm -f 2>/dev/null || true
fi

# ── Etapa 1: Conversão de PDFs novos → texto ─────────────────
if [[ -n "$PDF_DIR" && -d "$PDF_DIR" ]]; then
    PDF_COUNT=$(find "$PDF_DIR" -maxdepth 1 -name "*.pdf" | wc -l)
    if [[ "$PDF_COUNT" -eq 0 ]]; then
        echo "ERRO: Nenhum PDF encontrado em '$PDF_DIR'"
        exit 1
    fi
    echo ""
    echo "[1/3] Verificando $PDF_COUNT PDFs em '$PDF_DIR'..."
    mkdir -p "$TXT_DIR"
    NEW_TXT=0
    for f in "$PDF_DIR"/*.pdf; do
        name=$(basename "$f" .pdf)
        out="$TXT_DIR/${name}.txt"
        if [[ ! -f "$out" ]]; then
            pdftotext -layout "$f" "$out"
            echo "  → Convertido: $name"
            NEW_TXT=$((NEW_TXT + 1))
        fi
    done
    TOTAL_TXT=$(ls "$TXT_DIR"/*.txt 2>/dev/null | wc -l)
    if [[ "$NEW_TXT" -eq 0 ]]; then
        echo "  Nenhum PDF novo para converter ($TXT_DIR/ já atualizado)."
    else
        echo "  $NEW_TXT novo(s) convertido(s). Total: $TOTAL_TXT arquivos em $TXT_DIR/"
    fi

    # ── Detecção de duplicatas (versões -1, -2 do mesmo processo) ──
    # Processos com sufixo -1 são versões atualizadas (documentos novos agregados).
    # A versão mais recente (sufixo maior) é a mais completa.
    python3 - "$TXT_DIR" <<'DUPEOF'
import os, sys, re
from collections import defaultdict
txt_dir = sys.argv[1]
procs = defaultdict(list)
for f in sorted(os.listdir(txt_dir)):
    if not f.endswith('.txt'): continue
    base = f.replace('.txt', '')
    # Extrair número CNJ removendo sufixos -1, -2 etc
    num = re.sub(r'-\d+$', '', base.replace('Processo_', ''))
    procs[num].append(base)
dups = {k: v for k, v in procs.items() if len(v) > 1}
if dups:
    print(f"  ⚠ {len(dups)} processo(s) com múltiplas versões:")
    for num, versions in sorted(dups.items()):
        latest = sorted(versions)[-1]
        old = [v for v in versions if v != latest]
        print(f"    {num}: usando {latest} (anterior: {', '.join(old)})")
DUPEOF
else
    echo ""
    if [[ -d "$TXT_DIR" && "$(ls "$TXT_DIR"/*.txt 2>/dev/null | wc -l)" -gt 0 ]]; then
        echo "[1/3] Usando $TXT_DIR/ existente ($(ls "$TXT_DIR"/*.txt | wc -l) arquivos)."
    else
        echo "ERRO: Informe uma pasta com PDFs ou garanta que $TXT_DIR/ exista."
        echo "Uso: bash Motores/atual/extrator/run_pipeline.sh processos/ [--all | --file NOME]"
        exit 1
    fi
fi

# ── Etapa 2: Extração de dados (Python) ──────────────────────
echo ""
mkdir -p "$JSON_DIR"
# Sempre incluir --perito no extract
PERITO_FLAG="--perito \"$PERITO_FILTER\""
if [[ -n "$EXTRACT_FLAGS" ]]; then
    echo "[2/3] Extraindo dados (extract_final.py $EXTRACT_FLAGS)..."
    eval python3 "$EXTRACT_PY" $EXTRACT_FLAGS $PERITO_FLAG
else
    echo "[2/3] Extraindo dados novos (incremental — extract_final.py)..."
    eval python3 "$EXTRACT_PY" $PERITO_FLAG
fi

# ── Etapa 3: Gravação no Supabase ────────────────────────────
echo ""
echo "[3/3] Gravando no Supabase (create_supabase.py)..."
python3 "$SUPABASE_PY"

# Fallback: também atualiza Excel se existir (backup)
if [[ -f "Base_Pericias.xlsx" ]]; then
    echo "  → Atualizando Excel (backup)..."
    python3 "$EXCEL_PY" 2>/dev/null || true
fi

# ── Relatório de campos faltando (missing_report.txt) ────────
python3 - <<'PYEOF'
import json, sys, datetime, os

results_path = os.path.join('Dados', 'json', 'results.json')
try:
    with open(results_path, encoding='utf-8') as f:
        data = json.load(f)
except FileNotFoundError:
    sys.exit(0)

com_falhas = [(r['Arquivo'], r.get('campos_faltando', [])) for r in data if r.get('campos_faltando')]

if not com_falhas:
    print("  Todos os campos críticos extraídos com sucesso.")
    if os.path.exists('Dados/missing_report.txt'):
        os.remove('Dados/missing_report.txt')
    sys.exit(0)

from collections import Counter
campo_counter = Counter()
for _, campos in com_falhas:
    campo_counter.update(campos)

linhas = []
ts = datetime.datetime.now().strftime('%d/%m/%Y %H:%M')
linhas.append(f'RELATÓRIO DE CAMPOS FALTANDO — {ts}')
linhas.append(f'Total de processos com campos ausentes: {len(com_falhas)} / {len(data)}')
linhas.append('=' * 60)
linhas.append('')
linhas.append('POR CAMPO (padrões sistemáticos):')
linhas.append('-' * 40)
for campo, qtd in campo_counter.most_common():
    processos = [arq for arq, campos in com_falhas if campo in campos]
    linhas.append(f'  {campo} ({qtd}x):')
    for p in processos[:10]:
        linhas.append(f'    - {p}')
    if len(processos) > 10:
        linhas.append(f'    ... e mais {len(processos)-10}')
linhas.append('')
linhas.append('POR PROCESSO (revisão individual):')
linhas.append('-' * 40)
for arq, campos in sorted(com_falhas, key=lambda x: len(x[1]), reverse=True):
    nivel = '🔴' if len(campos) >= 3 else '🟠'
    linhas.append(f'  {nivel} {arq}')
    linhas.append(f'     Faltando: {", ".join(campos)}')

with open('Dados/missing_report.txt', 'w', encoding='utf-8') as f:
    f.write('\n'.join(linhas) + '\n')
print(f'  Relatório salvo → Dados/missing_report.txt ({len(com_falhas)} processo(s))')
PYEOF

echo ""
echo "========================================"
echo " Concluído!                             "
echo "  Dados/json/results.json          → dados brutos"
echo "  Supabase PostgreSQL              → banco de dados"
echo "  Dados/missing_report.txt         → revisão"
if [[ -f "$BACKUP_DIR/Base_Pericias_${TIMESTAMP:-}.xlsx" ]]; then
echo "  $BACKUP_DIR/Base_Pericias_${TIMESTAMP}.xlsx → backup"
fi
echo "========================================"
