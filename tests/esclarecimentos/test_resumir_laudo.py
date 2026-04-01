import pytest, json, sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from esclarecimentos.resumir_laudo import gerar_resumo_estruturado, RESUMO_SCHEMA


def test_schema_tem_campos():
    assert "conclusao" in RESUMO_SCHEMA
    assert "agentes_encontrados" in RESUMO_SCHEMA
    assert "enquadramento_normativo" in RESUMO_SCHEMA
    assert "grau" in RESUMO_SCHEMA


@patch("esclarecimentos.resumir_laudo._call_sonnet")
def test_gera_resumo(mock_llm):
    mock_llm.return_value = json.dumps({
        "conclusao": "Insalubridade deferida em grau máximo",
        "agentes_encontrados": ["Biológico"],
        "epis_avaliados": "Fornecidos mas insuficientes",
        "enquadramento_normativo": ["NR-15 Anexo 14"],
        "fundamentacao": "Exposição habitual a agentes biológicos",
        "grau": "maximo",
        "periculosidade": False
    })
    resumo = gerar_resumo_estruturado("LAUDO TÉCNICO PERICIAL\nConclusão: insalubridade.")
    assert resumo["conclusao"] == "Insalubridade deferida em grau máximo"
    assert "Biológico" in resumo["agentes_encontrados"]
    assert resumo["grau"] == "maximo"
    mock_llm.assert_called_once()


@patch("esclarecimentos.resumir_laudo._call_sonnet")
def test_fallback_json_invalido(mock_llm):
    mock_llm.return_value = "Isso não é JSON válido"
    resumo = gerar_resumo_estruturado("texto qualquer")
    assert resumo["conclusao"] is not None
    assert resumo["agentes_encontrados"] is None
