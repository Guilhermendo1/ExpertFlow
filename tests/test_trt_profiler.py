#!/usr/bin/env python3
"""Testes para trt_profiler.py — TRT Profiler module."""

import sys
from pathlib import Path

# Adicionar paths
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "extrator"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Motores" / "atual" / "database"))


# ============================================================
# extract_trt_code
# ============================================================

class TestExtractTrtCode:
    def test_trt2_from_numero(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code("1000009-45.2024.5.02.0511") == "TRT2"

    def test_trt15_from_numero(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code("0010471-24.2025.5.15.0045") == "TRT15"

    def test_trt4_from_numero(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code("0020123-45.2024.5.04.0001") == "TRT4"

    def test_invalid_numero_returns_none(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code("numero-invalido") is None

    def test_empty_string_returns_none(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code("") is None

    def test_none_returns_none(self):
        from trt_profiler import extract_trt_code
        assert extract_trt_code(None) is None


# ============================================================
# detect_sections
# ============================================================

class TestDetectSections:
    def test_detects_ata_section(self):
        from trt_profiler import detect_sections
        text = "Processo nº 123\nATA DE AUDIÊNCIA\nReunidos no local..."
        result = detect_sections(text)
        assert "ata" in result

    def test_detects_peticao_section(self):
        from trt_profiler import detect_sections
        text = "PETIÇÃO INICIAL\nVem perante este juízo..."
        result = detect_sections(text)
        assert "peticao" in result

    def test_detects_ppp_section(self):
        from trt_profiler import detect_sections
        text = "PERFIL PROFISSIOGRÁFICO PREVIDENCIÁRIO\nNome do trabalhador..."
        result = detect_sections(text)
        assert "ppp" in result

    def test_detects_ctps_section(self):
        from trt_profiler import detect_sections
        text = "CARTEIRA DE TRABALHO E PREVIDÊNCIA SOCIAL\nDados..."
        result = detect_sections(text)
        assert "ctps" in result

    def test_detects_multiple_sections(self):
        from trt_profiler import detect_sections
        text = ("ATA DE AUDIÊNCIA\nTexto da ata...\n"
                "PETIÇÃO INICIAL\nTexto da petição...\n"
                "PERFIL PROFISSIOGRÁFICO\nTexto PPP...")
        result = detect_sections(text)
        assert len(result) >= 2

    def test_empty_text_returns_empty(self):
        from trt_profiler import detect_sections
        result = detect_sections("")
        assert result == {}

    def test_no_sections_found(self):
        from trt_profiler import detect_sections
        result = detect_sections("texto aleatório sem seções judiciais")
        assert result == {}

    def test_section_has_position(self):
        from trt_profiler import detect_sections
        text = "Cabeçalho\nATA DE AUDIÊNCIA\nConteúdo"
        result = detect_sections(text)
        assert "position" in result["ata"]
        assert result["ata"]["position"] > 0


# ============================================================
# detect_field_patterns
# ============================================================

class TestDetectFieldPatterns:
    def test_detects_reclamante(self):
        from trt_profiler import detect_field_patterns
        text = "RECLAMANTE: JOÃO DA SILVA\nCPF: 123.456.789-00"
        result = detect_field_patterns(text)
        assert "reclamante" in result
        assert "JOÃO DA SILVA" in result["reclamante"]["match"]

    def test_detects_autor_as_reclamante(self):
        """TRT15 usa AUTOR em vez de RECLAMANTE."""
        from trt_profiler import detect_field_patterns
        text = "AUTOR: MARIA SOUZA\nAdvogado..."
        result = detect_field_patterns(text)
        assert "reclamante" in result

    def test_detects_reclamada(self):
        from trt_profiler import detect_field_patterns
        text = "RECLAMADA: EMPRESA LTDA\nCNPJ..."
        result = detect_field_patterns(text)
        assert "reclamada" in result

    def test_detects_re_as_reclamada(self):
        """TRT15 usa RÉ em vez de RECLAMADA."""
        from trt_profiler import detect_field_patterns
        text = "RÉ: INDÚSTRIA ABC S.A.\nEndereço..."
        result = detect_field_patterns(text)
        assert "reclamada" in result

    def test_detects_endereco_pericia(self):
        from trt_profiler import detect_field_patterns
        text = "comparecer no endereço: Rua das Flores, 123 - São Paulo/SP"
        result = detect_field_patterns(text)
        assert "endereco_pericia" in result

    def test_detects_vara(self):
        from trt_profiler import detect_field_patterns
        text = "1ª Vara do Trabalho de Campinas"
        result = detect_field_patterns(text)
        assert "vara" in result

    def test_empty_text_returns_empty(self):
        from trt_profiler import detect_field_patterns
        result = detect_field_patterns("")
        assert result == {}


# ============================================================
# generate_profile
# ============================================================

class TestGenerateProfile:
    def test_generates_profile_from_analyses(self):
        from trt_profiler import generate_profile
        analyses = [
            {
                "trt": "TRT2",
                "sections": {"ata": {"pattern": "ATA", "position": 100, "match": "ATA DE AUDIÊNCIA"}},
                "fields": {"reclamante": {"pattern": r"RECLAMANTE:\s*(.+)", "label": "RECLAMANTE:", "match": "JOÃO"}},
                "text_length": 5000,
            },
            {
                "trt": "TRT2",
                "sections": {"ata": {"pattern": "ATA", "position": 200, "match": "ATA DE AUDIÊNCIA"}},
                "fields": {"reclamante": {"pattern": r"RECLAMANTE:\s*(.+)", "label": "RECLAMANTE:", "match": "MARIA"}},
                "text_length": 6000,
            },
        ]
        profile = generate_profile(analyses, "TRT2")
        assert profile["trt"] == "TRT2"
        assert "patterns" in profile
        assert "reclamante" in profile["patterns"]
        assert profile["samples_analyzed"] == 2
        assert profile["confidence"] > 0

    def test_confidence_increases_with_samples(self):
        from trt_profiler import generate_profile
        small = generate_profile([{"trt": "T", "sections": {}, "fields": {}, "text_length": 100}] * 2, "T")
        large = generate_profile([{"trt": "T", "sections": {}, "fields": {}, "text_length": 100}] * 15, "T")
        assert large["confidence"] > small["confidence"]

    def test_profile_has_required_keys(self):
        from trt_profiler import generate_profile
        profile = generate_profile([], "TRT2")
        assert "trt" in profile
        assert "patterns" in profile
        assert "learned_patterns" in profile
        assert "confidence" in profile
        assert "samples_analyzed" in profile
        assert "corrections_applied" in profile
