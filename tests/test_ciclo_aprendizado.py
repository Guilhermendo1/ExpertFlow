# tests/test_ciclo_aprendizado.py
import pytest
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "database"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "extrator"))


def test_detectar_correcoes_encontra_divergencia():
    from ciclo_aprendizado import detectar_novas_correcoes

    results = [{"Número do Processo": "1000001-00.2025.5.02.0221", "Cargo": "Auxiliar"}]
    supabase = [{"numero_processo": "1000001-00.2025.5.02.0221", "cargo": "Auxiliar de Enfermagem"}]

    correcoes = detectar_novas_correcoes(results, supabase, correcoes_existentes=set())
    assert len(correcoes) >= 1
    assert correcoes[0]["campo"] == "cargo"
    assert correcoes[0]["valor_corrigido"] == "Auxiliar de Enfermagem"


def test_detectar_correcoes_ignora_iguais():
    from ciclo_aprendizado import detectar_novas_correcoes

    results = [{"Número do Processo": "1000001-00.2025.5.02.0221", "Cargo": "Montador Industrial"}]
    supabase = [{"numero_processo": "1000001-00.2025.5.02.0221", "cargo": "Montador Industrial"}]

    correcoes = detectar_novas_correcoes(results, supabase, correcoes_existentes=set())
    # Cargo deve ser igual apos normalizacao
    cargo_corr = [c for c in correcoes if c["campo"] == "cargo"]
    assert len(cargo_corr) == 0


def test_detectar_correcoes_pula_ja_registradas():
    from ciclo_aprendizado import detectar_novas_correcoes

    results = [{"Número do Processo": "1000001-00.2025.5.02.0221", "Cargo": "Auxiliar"}]
    supabase = [{"numero_processo": "1000001-00.2025.5.02.0221", "cargo": "Auxiliar de Enfermagem"}]

    # Ja registrada
    existentes = {("1000001-00.2025.5.02.0221", "cargo")}
    correcoes = detectar_novas_correcoes(results, supabase, correcoes_existentes=existentes)
    cargo_corr = [c for c in correcoes if c["campo"] == "cargo"]
    assert len(cargo_corr) == 0


def test_aprender_tier1_gera_pattern():
    from ciclo_aprendizado import aprender_correcao

    correcao = {
        "numero_processo": "1000001-00.2025.5.02.0221",
        "campo": "cargo",
        "valor_extraido": "Auxiliar",
        "valor_corrigido": "Auxiliar de Enfermagem",
        "trt_code": "TRT2",
    }
    pdf_text = "O reclamante exercia a funcao de Auxiliar de Enfermagem na reclamada."

    resultado = aprender_correcao(correcao, pdf_text, outros_textos=[])
    assert resultado["tier"] in ("regex", "example")
    if resultado["tier"] == "regex":
        assert resultado["pattern"] is not None


def test_calcular_metricas():
    from ciclo_aprendizado import calcular_metricas

    results = [
        {"Número do Processo": "P1", "Cargo": "Montador", "Cidade": "SP"},
        {"Número do Processo": "P2", "Cargo": "Auxiliar", "Cidade": "RJ"},
    ]
    supabase = [
        {"numero_processo": "P1", "cargo": "Montador", "cidade": "SP"},
        {"numero_processo": "P2", "cargo": "Auxiliar de Enf", "cidade": "RJ"},
    ]

    metricas = calcular_metricas(results, supabase)
    assert metricas["acuracia_cidade"] == 1.0
    assert metricas["acuracia_cargo"] < 1.0
