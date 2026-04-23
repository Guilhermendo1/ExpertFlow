#!/usr/bin/env python3
"""Testes para funções do pipeline extract_final — read_full, route_segments, config."""
import os
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock


# ============================================================
# read_full — validação de path
# ============================================================

class TestReadFull:
    def test_path_traversal_bloqueado(self):
        from extrator.extract_final import read_full
        with pytest.raises(ValueError, match="path traversal"):
            read_full("../../../etc/passwd")

    def test_path_com_barra_bloqueado(self):
        from extrator.extract_final import read_full
        with pytest.raises(ValueError, match="path traversal"):
            read_full("subdir/file")

    def test_path_com_backslash_bloqueado(self):
        from extrator.extract_final import read_full
        with pytest.raises(ValueError, match="path traversal"):
            read_full("subdir\\file")

    def test_nome_valido_sem_arquivo(self):
        from extrator.extract_final import read_full
        # Arquivo não existe, retorna texto vazio via legado
        text, mode = read_full("Processo_inexistente_12345")
        assert mode == "legacy"
        assert isinstance(text, str)


# ============================================================
# _load_trt_profile
# ============================================================

class TestLoadTrtProfile:
    def test_retorna_none_sem_trt(self):
        from extrator.extract_final import _load_trt_profile
        result = _load_trt_profile("texto sem número de processo")
        assert result is None

    def test_retorna_none_com_texto_vazio(self):
        from extrator.extract_final import _load_trt_profile
        result = _load_trt_profile("")
        assert result is None

    def test_retorna_none_com_numero_invalido(self):
        from extrator.extract_final import _load_trt_profile
        result = _load_trt_profile("processo numero 12345 sem formato CNJ")
        assert result is None


# ============================================================
# _route_segments
# ============================================================

class TestRouteSegments:
    def test_sem_sumario_retorna_legado(self):
        from extrator.extract_final import _route_segments
        texto = "a" * 10000  # Texto sem sumário
        segs, id_map, doc_ids = _route_segments(texto, "full")
        assert len(id_map) < 3
        assert doc_ids == []
        assert segs['capa'] == texto[:3000]
        assert segs['contestacao'] == ''
        assert segs['despacho'] == ''

    def test_segmentos_tem_todas_chaves(self):
        from extrator.extract_final import _route_segments
        segs, _, _ = _route_segments("texto curto", "full")
        expected_keys = {'capa', 'peticao', 'ata', 'intimacao', 'ppp', 'contestacao', 'despacho'}
        assert set(segs.keys()) == expected_keys


# ============================================================
# config.py
# ============================================================

class TestConfig:
    def test_importa_config(self):
        from config import (
            MODEL_HAIKU, MODEL_SONNET, MODEL_VISION, MODEL_GEMINI,
            SSL_CTX, HTTP_TIMEOUT, HTTP_MAX_RETRIES, get_logger,
        )
        assert "claude" in MODEL_HAIKU.lower() or "haiku" in MODEL_HAIKU.lower()
        assert "claude" in MODEL_SONNET.lower() or "sonnet" in MODEL_SONNET.lower()
        assert HTTP_TIMEOUT > 0
        assert HTTP_MAX_RETRIES >= 1

    def test_get_logger(self):
        from config import get_logger
        log = get_logger("test_module")
        assert log.name == "smartflow.test_module"

    def test_ssl_context_tem_verificacao(self):
        import ssl
        from config import SSL_CTX
        # Deve verificar certificados (não CERT_NONE)
        assert SSL_CTX.verify_mode != ssl.CERT_NONE

    def test_paths_definidos(self):
        from config import PROJECT_ROOT, DATA_DIR, TEMPLATES_DIR
        assert PROJECT_ROOT.exists()
        assert isinstance(DATA_DIR, Path)
        assert isinstance(TEMPLATES_DIR, Path)
