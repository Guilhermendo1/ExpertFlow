#!/usr/bin/env python3
"""Testes para learning_loop.py — Learning Loop module."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "extrator"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "database"))


# ============================================================
# _normalize
# ============================================================

class TestNormalize:
    def test_normalizes_whitespace(self):
        from learning_loop import _normalize
        assert _normalize("  João   da   Silva  ") == "joão da silva"

    def test_normalizes_case(self):
        from learning_loop import _normalize
        assert _normalize("AUXILIAR DE LIMPEZA") == "auxiliar de limpeza"

    def test_empty_string(self):
        from learning_loop import _normalize
        assert _normalize("") == ""

    def test_none_returns_empty(self):
        from learning_loop import _normalize
        assert _normalize(None) == ""


# ============================================================
# _should_skip_campo
# ============================================================

class TestShouldSkipCampo:
    def test_skip_demissao_when_contrato_aberto(self):
        from extract_llm import _should_skip_campo
        skip, motivo = _should_skip_campo("Data de Demissão", "contrato aberto vigente")
        assert skip is True
        assert "aberto" in motivo

    def test_no_skip_demissao_when_contrato_encerrado(self):
        from extract_llm import _should_skip_campo
        skip, _ = _should_skip_campo("Data de Demissão", "contrato encerrado em 2024")
        assert skip is False

    def test_skip_audiencia_when_arquivado(self):
        from extract_llm import _should_skip_campo
        skip, motivo = _should_skip_campo("Data da Audiência de Instrução", "processo arquivado")
        assert skip is True

    def test_no_skip_for_regular_campo(self):
        from extract_llm import _should_skip_campo
        skip, _ = _should_skip_campo("Cargo", "qualquer contexto")
        assert skip is False

    def test_no_skip_without_context(self):
        from extract_llm import _should_skip_campo
        skip, _ = _should_skip_campo("Data de Demissão", None)
        assert skip is False


# ============================================================
# detect_corrections
# ============================================================

class TestDetectCorrections:
    def test_detects_cargo_correction(self):
        from learning_loop import detect_corrections
        results = [{"Número do Processo": "1000001-00.2024.5.02.0001", "Cargo": "Aux. Limp."}]
        supabase = [{"numero_processo": "1000001-00.2024.5.02.0001", "cargo": "Auxiliar de Limpeza"}]
        corrections = detect_corrections(results, supabase)
        assert len(corrections) >= 1
        assert corrections[0]["campo"] == "cargo"
        assert corrections[0]["valor_corrigido"] == "Auxiliar de Limpeza"

    def test_no_correction_when_values_match(self):
        from learning_loop import detect_corrections
        results = [{"Número do Processo": "1000001-00.2024.5.02.0001", "Cargo": "Motorista"}]
        supabase = [{"numero_processo": "1000001-00.2024.5.02.0001", "cargo": "Motorista"}]
        corrections = detect_corrections(results, supabase)
        cargo_corrections = [c for c in corrections if c["campo"] == "cargo"]
        assert len(cargo_corrections) == 0

    def test_no_correction_when_supabase_empty(self):
        from learning_loop import detect_corrections
        results = [{"Número do Processo": "1000001-00.2024.5.02.0001", "Cargo": "Motorista"}]
        supabase = [{"numero_processo": "1000001-00.2024.5.02.0001", "cargo": None}]
        corrections = detect_corrections(results, supabase)
        cargo_corrections = [c for c in corrections if c["campo"] == "cargo"]
        assert len(cargo_corrections) == 0

    def test_detects_cidade_correction(self):
        from learning_loop import detect_corrections
        results = [{"Número do Processo": "1000001-00.2024.5.02.0001", "Cidade": ""}]
        supabase = [{"numero_processo": "1000001-00.2024.5.02.0001", "cidade": "São Paulo"}]
        corrections = detect_corrections(results, supabase)
        cidade_corrections = [c for c in corrections if c["campo"] == "cidade"]
        assert len(cidade_corrections) >= 1

    def test_extracts_trt_code(self):
        from learning_loop import detect_corrections
        results = [{"Número do Processo": "1000001-00.2024.5.15.0001", "Cargo": "Motorista"}]
        supabase = [{"numero_processo": "1000001-00.2024.5.15.0001", "cargo": "Operador de Empilhadeira"}]
        corrections = detect_corrections(results, supabase)
        assert len(corrections) >= 1
        assert corrections[0]["trt_code"] == "TRT15"

    def test_empty_inputs(self):
        from learning_loop import detect_corrections
        corrections = detect_corrections([], [])
        assert corrections == []


# ============================================================
# generate_pattern_for_correction
# ============================================================

class TestGeneratePattern:
    def test_generates_pattern_from_pdf_text(self):
        from learning_loop import generate_pattern_for_correction
        pdf_text = "O reclamante foi contratado para a função de Auxiliar de Limpeza em 01/01/2020"
        pattern = generate_pattern_for_correction("Auxiliar de Limpeza", "cargo", pdf_text)
        assert pattern is not None

    def test_returns_none_when_value_not_in_text(self):
        from learning_loop import generate_pattern_for_correction
        pdf_text = "Texto que não contém o valor procurado"
        pattern = generate_pattern_for_correction("Engenheiro Civil", "cargo", pdf_text)
        assert pattern is None

    def test_returns_none_without_pdf_text(self):
        from learning_loop import generate_pattern_for_correction
        pattern = generate_pattern_for_correction("Valor", "campo", None)
        assert pattern is None

    def test_returns_none_without_value(self):
        from learning_loop import generate_pattern_for_correction
        pattern = generate_pattern_for_correction("", "campo", "texto")
        assert pattern is None

    def test_generated_pattern_matches_value(self):
        """O pattern gerado deve conseguir capturar o valor no texto original."""
        import re
        from learning_loop import generate_pattern_for_correction
        pdf_text = "cargo de Operador de Empilhadeira, admitido em 2020"
        pattern = generate_pattern_for_correction("Operador de Empilhadeira", "cargo", pdf_text)
        if pattern:
            m = re.search(pattern, pdf_text, re.IGNORECASE)
            assert m is not None


# ============================================================
# extract_llm optimizations
# ============================================================

class TestExtractLlmOptimizations:
    def test_campos_complexos_defined(self):
        from extract_llm import _CAMPOS_COMPLEXOS
        assert "Insalubridade" in _CAMPOS_COMPLEXOS
        assert "Periculosidade" in _CAMPOS_COMPLEXOS

    def test_campos_skip_defined(self):
        from extract_llm import _CAMPOS_SKIP_CONDICIONAL
        assert "Data de Demissão" in _CAMPOS_SKIP_CONDICIONAL

    def test_haiku_model_defined(self):
        from extract_llm import MODEL_HAIKU
        assert "haiku" in MODEL_HAIKU

    def test_sonnet_model_defined(self):
        from extract_llm import MODEL_SONNET
        assert "sonnet" in MODEL_SONNET

    def test_campo_config_has_all_fields(self):
        from extract_llm import CAMPO_CONFIG
        expected = ["Data de Demissão", "Data de Admissão", "Insalubridade",
                    "Cargo", "Cidade", "Endereço para Perícia"]
        for campo in expected:
            assert campo in CAMPO_CONFIG, f"Campo '{campo}' faltando em CAMPO_CONFIG"
