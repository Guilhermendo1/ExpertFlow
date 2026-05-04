#!/usr/bin/env python3
"""Benchmark do fallback LLM para extração de sentença nos 9 PDFs de teste."""

from __future__ import annotations

from pathlib import Path

# Pacote `smartflow` instalado em editable mode (pip install -e .)
from honorarios.extrair_sentenca import extrair_sentenca_do_processo
from config import PROCESSOS_DIR

PDFS = [
    "Processo_1001709-04.2023.5.02.0087.pdf",
    "Processo_1000666-93.2024.5.02.0023.pdf",
    "Processo_1000486-77.2024.5.02.0023.pdf",
    "Processo_1000485-88.2024.5.02.0089.pdf",
    "Processo_1000479-81.2024.5.02.0089.pdf",
    "Processo_1000437-80.2024.5.02.0073.pdf",
    "Processo_1000224-30.2024.5.02.0023.pdf",
    "Processo_1000051-02.2024.5.02.0089.pdf",
    "Processo_1000023-34.2024.5.02.0089.pdf",
]


def _extract_text(pdf_path: Path) -> str:
    """Extrai texto usando pypdfium2 (rápido) com fallback para pdfplumber."""
    try:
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
    except Exception as e:
        print(f"  pypdfium2 fail ({e}), fallback pdfplumber")
        import pdfplumber
        chunks = []
        with pdfplumber.open(pdf_path) as pdf:
            for p in pdf.pages:
                chunks.append(p.extract_text() or "")
        return "\n".join(chunks)


def main() -> None:
    results = []
    for name in PDFS:
        pdf = PROCESSOS_DIR / name
        if not pdf.exists():
            print(f"[SKIP] {name} not found")
            continue
        print(f"\n═══ {name[:40]}... ═══")
        text = _extract_text(pdf)
        print(f"  text chars: {len(text):,}")
        dados = extrair_sentenca_do_processo(text)
        print(f"  found:    {dados.get('sentenca_encontrada')}")
        print(f"  data:     {dados.get('data_sentenca')}")
        print(f"  valor:    {dados.get('valor_arbitrado')}")
        print(f"  pagador:  {dados.get('pagador')}")
        print(f"  result:   {dados.get('resultado_pericia')}")
        print(f"  previsao: {dados.get('data_previsao_pagamento')}")
        results.append((name, dados))

    print("\n\n═══ RESUMO ═══")
    total = len(results)
    if not total:
        print("Nenhum PDF processado")
        return
    found = sum(1 for _, d in results if d.get("sentenca_encontrada"))
    v = sum(1 for _, d in results if d.get("valor_arbitrado"))
    p = sum(1 for _, d in results if d.get("pagador"))
    r = sum(1 for _, d in results if d.get("resultado_pericia"))
    dt = sum(1 for _, d in results if d.get("data_sentenca"))
    pv = sum(1 for _, d in results if d.get("data_previsao_pagamento"))
    print(f"Sentenca encontrada: {found}/{total}")
    print(f"Valor arbitrado:     {v}/{total}")
    print(f"Pagador:             {p}/{total}")
    print(f"Resultado pericia:   {r}/{total}")
    print(f"Data sentenca:       {dt}/{total}")
    print(f"Previsao pagamento:  {pv}/{total}")


if __name__ == "__main__":
    main()
