#!/usr/bin/env python3
"""
Batch de extração de honorários em PDFs da pasta Processos/.

Para cada PDF:
  1. Extrai texto via pypdfium2
  2. Detecta sentença via sumário PJe
  3. Se achou → upsert em `honorarios` + recalcula fase

Seguro para rodar múltiplas vezes (idempotente via upsert).
Não toca em outros campos do processo além de `fase`.

Uso:
  python3 honorarios/batch_extract_honorarios.py
  python3 honorarios/batch_extract_honorarios.py --dry-run
  python3 honorarios/batch_extract_honorarios.py --filter "1000666*"
"""

from __future__ import annotations

import time
from pathlib import Path
from datetime import datetime

# Pacote `smartflow` instalado em editable mode (pip install -e .) — imports diretos.
from honorarios.extrair_sentenca import extrair_sentenca_do_processo
from config import PROCESSOS_DIR


def _extract_text(pdf_path: Path) -> str:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(pdf_path))
    chunks: list[str] = []
    for i in range(len(pdf)):
        page = pdf[i]
        tp = page.get_textpage()
        chunks.append(tp.get_text_range() or "")
        tp.close()
        page.close()
    pdf.close()
    return "\n".join(chunks)


def _date_br_to_iso(d: str | None) -> str | None:
    if not d or len(d) != 10:
        return None
    if "/" in d:
        dia, mes, ano = d.split("/")
        return f"{ano}-{mes}-{dia}"
    return d


def _numero_from_filename(pdf_path: Path) -> str:
    """Extrai 'Processo_1000023-34.2024.5.02.0089.pdf' → '1000023-34.2024.5.02.0089'."""
    name = pdf_path.stem
    if name.startswith("Processo_"):
        name = name[len("Processo_"):]
    # Remove sufixos -1, -2 etc
    import re
    name = re.sub(r'-\d+$', '', name)
    return name


def processar_pdf(pdf_path: Path, dry_run: bool = False) -> dict:
    """Extrai, upserta e retorna resumo para 1 PDF."""
    from database.supabase_client import _get, upsert_honorario
    from database.fases import update_fase_for_numero
    import urllib.parse

    numero = _numero_from_filename(pdf_path)
    out = {
        "numero": numero,
        "sentenca_encontrada": False,
        "valor": None,
        "pagador": None,
        "resultado": None,
        "supabase_id": None,
        "fase_antes": None,
        "fase_depois": None,
        "acao": "skip",
        "erro": None,
    }

    # Verifica se processo existe no Supabase
    encoded = urllib.parse.quote(numero, safe="")
    rows = _get(f"processos?numero_processo=eq.{encoded}&select=id,fase&limit=1")
    if not rows:
        out["acao"] = "sem_supabase"
        return out
    pid = rows[0]["id"]
    out["supabase_id"] = pid
    out["fase_antes"] = rows[0].get("fase")

    # Extrai texto + sentença
    try:
        text = _extract_text(pdf_path)
    except Exception as e:
        out["erro"] = f"pdf_read: {e}"
        return out

    try:
        sent = extrair_sentenca_do_processo(text)
    except Exception as e:
        out["erro"] = f"extrair: {e}"
        return out

    out["sentenca_encontrada"] = sent.get("sentenca_encontrada", False)
    out["valor"] = sent.get("valor_arbitrado")
    out["pagador"] = sent.get("pagador")
    out["resultado"] = sent.get("resultado_pericia")

    if not sent.get("sentenca_encontrada"):
        out["acao"] = "sem_sentenca"
        # Ainda assim, recalcula fase (pode ter mudado por outros motivos)
        if not dry_run:
            out["fase_depois"] = update_fase_for_numero(numero)
        return out

    # Upsert honorário
    if dry_run:
        out["acao"] = "would_upsert"
        return out

    try:
        upsert_honorario(
            processo_id=pid,
            valor_arbitrado=sent.get("valor_arbitrado"),
            pagador=sent.get("pagador"),
            data_sentenca=_date_br_to_iso(sent.get("data_sentenca")),
            resultado_pericia=sent.get("resultado_pericia"),
            data_previsao_pagamento=_date_br_to_iso(sent.get("data_previsao_pagamento")),
            status="aguardando",
        )
        out["acao"] = "upserted"
    except Exception as e:
        out["erro"] = f"upsert: {e}"
        out["acao"] = "upsert_fail"
        return out

    # Recalcula fase após upsert
    out["fase_depois"] = update_fase_for_numero(numero)
    return out


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--filter", default="Processo_*.pdf")
    args = parser.parse_args()

    pdfs = sorted(PROCESSOS_DIR.glob(args.filter))
    print(f"PDFs candidatos: {len(pdfs)} (filter={args.filter}) dry_run={args.dry_run}")
    print()

    stats = {
        "total": 0,
        "upserted": 0,
        "would_upsert": 0,
        "sem_sentenca": 0,
        "sem_supabase": 0,
        "erros": 0,
    }
    transicoes: dict[str, int] = {}
    tempos: list[float] = []

    for i, pdf in enumerate(pdfs, 1):
        t0 = time.time()
        r = processar_pdf(pdf, dry_run=args.dry_run)
        dt = time.time() - t0
        tempos.append(dt)
        stats["total"] += 1

        acao = r["acao"]
        if acao == "upserted":
            stats["upserted"] += 1
        elif acao == "would_upsert":
            stats["would_upsert"] += 1
        elif acao == "sem_sentenca":
            stats["sem_sentenca"] += 1
        elif acao == "sem_supabase":
            stats["sem_supabase"] += 1
        elif acao in ("upsert_fail",) or r.get("erro"):
            stats["erros"] += 1

        if r.get("fase_antes") != r.get("fase_depois") and r.get("fase_depois"):
            trans = f"{r['fase_antes']} → {r['fase_depois']}"
            transicoes[trans] = transicoes.get(trans, 0) + 1

        marker = {
            "upserted": "✓",
            "would_upsert": "○",
            "sem_sentenca": "·",
            "sem_supabase": "?",
            "upsert_fail": "✗",
            "skip": "-",
        }.get(acao, "·")

        nome = pdf.name.replace("Processo_", "").replace(".pdf", "")[:28]
        if r.get("sentenca_encontrada"):
            v = r.get("valor") or 0
            p = (r.get("pagador") or "-")[:9]
            info = f"R$ {v:>6.0f} {p:<9}"
        else:
            info = " " * 20
        fase_info = ""
        if r.get("fase_antes") != r.get("fase_depois") and r.get("fase_depois"):
            fase_info = f"  [{r['fase_antes']} → {r['fase_depois']}]"
        print(f"  {marker} [{i:3d}/{len(pdfs)}] {nome:30s} {info} {dt:5.1f}s{fase_info}")
        if r.get("erro"):
            print(f"        └─ erro: {r['erro']}")

    # Resumo
    print()
    print("═" * 70)
    print("RESUMO")
    print("═" * 70)
    for k, v in stats.items():
        print(f"  {k:<18s} {v:>4d}")
    if tempos:
        print(f"  tempo médio:       {sum(tempos)/len(tempos):5.2f}s/processo")
        print(f"  tempo total:       {sum(tempos):5.1f}s")

    if transicoes:
        print()
        print("Transições de fase:")
        for trans, n in sorted(transicoes.items(), key=lambda x: -x[1]):
            print(f"  {trans:40s} {n:>3d}")


if __name__ == "__main__":
    main()
