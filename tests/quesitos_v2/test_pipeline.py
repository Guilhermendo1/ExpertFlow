"""Tests E2E do extrator de quesitos v2 vs golden.json."""
import sys
from pathlib import Path

import pytest

# Adiciona path para importar o módulo
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "Motores" / "atual" / "extrator"))

from quesitos_v2 import extract_quesitos


PROCESSOS = [
    "1001709-04.2023.5.02.0087",
    "1000666-93.2024.5.02.0023",
    "1000486-77.2024.5.02.0023",
    "1000485-88.2024.5.02.0089",
    "1000479-81.2024.5.02.0089",
    "1000437-80.2024.5.02.0073",
    "1000224-30.2024.5.02.0023",
    "1000051-02.2024.5.02.0089",
    "1000023-34.2024.5.02.0089",
]


@pytest.mark.parametrize("processo", PROCESSOS)
def test_extraction_exact_count_per_party(processo, golden_data, pdf_text):
    """Contagem RTE/RDA/JUI deve bater EXATAMENTE com o golden."""
    text = pdf_text(processo)
    result = extract_quesitos(text)
    g = golden_data[processo]

    g_rte = len(g["reclamante"])
    g_rda = len(g["reclamada"])
    g_jui = len(g["juizo"])
    v_rte = len(result.reclamante)
    v_rda = len(result.reclamada)
    v_jui = len(result.juizo)

    assert v_rte == g_rte, f"{processo} RTE: extraído {v_rte} ≠ esperado {g_rte}"
    assert v_rda == g_rda, f"{processo} RDA: extraído {v_rda} ≠ esperado {g_rda}"
    assert v_jui == g_jui, f"{processo} JUÍZO: extraído {v_jui} ≠ esperado {g_jui}"


@pytest.mark.parametrize("processo", PROCESSOS)
def test_no_unmatched_blocks(processo, pdf_text):
    """Não deve haver blocos com classificação ambígua."""
    text = pdf_text(processo)
    result = extract_quesitos(text)
    assert len(result.unmatched) == 0, f"{processo}: {len(result.unmatched)} unmatched: {[q.texto[:60] for q in result.unmatched[:3]]}"


@pytest.mark.parametrize("processo", PROCESSOS)
def test_no_post_laudo_items(processo, golden_data, pdf_text):
    """Garante que não vazam itens do corpo do laudo (Resposta:)."""
    text = pdf_text(processo)
    result = extract_quesitos(text)
    all_items = result.reclamante + result.reclamada + result.juizo
    for q in all_items:
        assert "Resposta: Favor" not in q.texto, f"{processo}: item vazado do laudo: {q.texto[:60]}"
        assert "deste Laudo Técnico" not in q.texto, f"{processo}: ref ao laudo: {q.texto[:60]}"


@pytest.mark.parametrize("processo", PROCESSOS)
def test_partes_detected(processo, pdf_text):
    """A detecção de partes deve achar pelo menos o reclamante e 1 reclamada (exceto 1001709)."""
    text = pdf_text(processo)
    result = extract_quesitos(text)
    diag = result.diagnostics
    if processo == "1001709-04.2023.5.02.0087":
        return  # processo sem quesitos, pode ter ou não partes
    assert diag.get("nome_reclamante"), f"{processo}: reclamante não detectado"
    assert diag.get("reclamadas"), f"{processo}: nenhuma reclamada detectada"


def test_semantic_similarity_available():
    """Verifica que o módulo de similaridade pode ser importado (com ou sem sentence-transformers)."""
    from quesitos_v2.semantic_similarity import semantic_match, levenshtein_ratio
    assert semantic_match("teste igual", "teste igual")
    assert levenshtein_ratio("abc", "abc") == 1.0
