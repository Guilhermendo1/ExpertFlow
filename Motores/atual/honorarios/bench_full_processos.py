#!/usr/bin/env python3
"""Benchmark de extração de honorários em TODOS os PDFs da pasta Processos/.

Mede:
  - Quantos processos têm sentença detectável
  - Cobertura por campo (valor, pagador, resultado, data, previsão)
  - Tempo médio por processo
  - Casos suspeitos (acordo sem valor, valor sem pagador, etc.)
"""

from __future__ import annotations

import time
from pathlib import Path
from collections import Counter

# Pacote `smartflow` instalado em editable mode (pip install -e .)
from honorarios.extrair_sentenca import extrair_sentenca_do_processo
from config import PROCESSOS_DIR


def _extract_text(pdf_path: Path) -> str:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(pdf_path))
    chunks: list[str] = []
    for i in range(len(pdf)):
        page = pdf[i]
        textpage = page.get_textpage()
        chunks.append(textpage.get_text_range() or "")
        textpage.close()
        page.close()
    pdf.close()
    return "\n".join(chunks)


def main() -> None:
    pdfs = sorted(PROCESSOS_DIR.glob("Processo_*.pdf"))
    print(f"Total de PDFs na pasta: {len(pdfs)}\n")

    stats = {
        'total': 0,
        'sentenca_encontrada': 0,
        'valor': 0,
        'pagador': 0,
        'resultado': 0,
        'data_sentenca': 0,
        'previsao': 0,
    }
    pagadores = Counter()
    resultados = Counter()
    suspeitos: list[tuple[str, str]] = []
    sem_sentenca: list[str] = []
    completos: list[str] = []
    tempos: list[float] = []

    for i, pdf in enumerate(pdfs, 1):
        nome = pdf.name.replace("Processo_", "").replace(".pdf", "")[:30]
        try:
            t0 = time.time()
            text = _extract_text(pdf)
            dados = extrair_sentenca_do_processo(text)
            tempos.append(time.time() - t0)
        except Exception as e:
            print(f"  [{i:3d}/{len(pdfs)}] {nome:32s}  ERROR: {e}")
            continue

        stats['total'] += 1
        encontrada = dados.get('sentenca_encontrada', False)
        valor = dados.get('valor_arbitrado')
        pagador = dados.get('pagador')
        resultado = dados.get('resultado_pericia')
        data_s = dados.get('data_sentenca')
        previsao = dados.get('data_previsao_pagamento')

        if encontrada:
            stats['sentenca_encontrada'] += 1
        if valor:
            stats['valor'] += 1
        if pagador:
            stats['pagador'] += 1
            pagadores[pagador] += 1
        if resultado:
            stats['resultado'] += 1
            resultados[resultado] += 1
        if data_s:
            stats['data_sentenca'] += 1
        if previsao:
            stats['previsao'] += 1

        if not encontrada:
            sem_sentenca.append(nome)
            marker = "·"
        elif valor and pagador and resultado and previsao:
            completos.append(nome)
            marker = "✓"
        else:
            faltam = []
            if not valor: faltam.append("valor")
            if not pagador: faltam.append("pagador")
            if not resultado: faltam.append("resultado")
            if not previsao: faltam.append("previsao")
            suspeitos.append((nome, ",".join(faltam)))
            marker = "?"

        # Linha curta
        v_str = f"R${valor:>7.0f}" if valor else "    -  "
        p_str = (pagador or "-")[:9]
        r_str = (resultado or "-")[:10]
        d_str = (data_s or "-")[:10]
        prev_str = (previsao or "-")[:10]
        print(f"  {marker} [{i:3d}/{len(pdfs)}] {nome:32s} {v_str} {p_str:<9} {r_str:<10} {d_str:<10} {prev_str:<10}")

    print()
    print("═" * 80)
    print("RESUMO GERAL")
    print("═" * 80)
    total = stats['total']
    if not total:
        print("Nenhum processo analisado")
        return

    enc = stats['sentenca_encontrada']
    print(f"Processos analisados:   {total}")
    print(f"Tempo médio extração:   {sum(tempos)/len(tempos):.2f}s/processo")
    print(f"Tempo total:            {sum(tempos):.1f}s")
    print()
    print(f"Sentença encontrada:    {enc}/{total} ({enc/total*100:.0f}%)")
    if enc > 0:
        print()
        print("Cobertura SOBRE os processos COM sentença:")
        for k in ('valor', 'pagador', 'resultado', 'data_sentenca', 'previsao'):
            n = stats[k]
            print(f"  {k:18s} {n}/{enc} ({n/enc*100:.0f}%)")

    print()
    print(f"Distribuição de pagadores: {dict(pagadores)}")
    print(f"Distribuição de resultados: {dict(resultados)}")
    print()
    print(f"✓ Completos:    {len(completos)}")
    print(f"? Parciais:     {len(suspeitos)}")
    print(f"· Sem sentença: {len(sem_sentenca)}")

    if suspeitos:
        print()
        print("PROCESSOS PARCIAIS (faltando alguns campos):")
        for nome, faltam in suspeitos[:30]:
            print(f"  ? {nome:34s} faltam: {faltam}")

    if sem_sentenca and len(sem_sentenca) <= 30:
        print()
        print("PROCESSOS SEM SENTENÇA (provavelmente em andamento):")
        for nome in sem_sentenca[:30]:
            print(f"  · {nome}")
    elif sem_sentenca:
        print()
        print(f"PROCESSOS SEM SENTENÇA: {len(sem_sentenca)} (lista omitida)")


if __name__ == "__main__":
    main()
