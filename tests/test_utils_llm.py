#!/usr/bin/env python3
"""Testes para utils_llm — retry, validação de inputs, safe JSON parse."""
import pytest
from utils_llm import (
    call_with_retry,
    safe_parse_json,
    validar_numero_processo,
    sanitizar_path,
    validar_data_dmy,
)


# ============================================================
# call_with_retry
# ============================================================

class TestCallWithRetry:
    def test_sucesso_na_primeira(self):
        result = call_with_retry(lambda: 42)
        assert result == 42

    def test_sucesso_na_segunda(self):
        calls = {"n": 0}
        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise TimeoutError("timeout")
            return "ok"
        result = call_with_retry(flaky, max_retries=3, base_delay=0.01)
        assert result == "ok"
        assert calls["n"] == 2

    def test_falha_todas_tentativas(self):
        def always_fail():
            raise ConnectionError("down")
        with pytest.raises(ConnectionError):
            call_with_retry(always_fail, max_retries=2, base_delay=0.01)

    def test_auth_error_nao_retenta(self):
        calls = {"n": 0}
        def auth_fail():
            calls["n"] += 1
            raise ValueError("invalid_api_key: bad key")
        with pytest.raises(ValueError, match="invalid_api_key"):
            call_with_retry(auth_fail, max_retries=3, base_delay=0.01)
        assert calls["n"] == 1  # Não retentou

    def test_401_nao_retenta(self):
        calls = {"n": 0}
        def auth_fail():
            calls["n"] += 1
            raise Exception("Error 401 Unauthorized")
        with pytest.raises(Exception, match="401"):
            call_with_retry(auth_fail, max_retries=3, base_delay=0.01)
        assert calls["n"] == 1


# ============================================================
# safe_parse_json
# ============================================================

class TestSafeParseJson:
    def test_json_valido(self):
        result = safe_parse_json('{"a": 1, "b": "hello"}')
        assert result == {"a": 1, "b": "hello"}

    def test_json_com_markdown_fence(self):
        result = safe_parse_json('```json\n{"a": 1}\n```')
        assert result == {"a": 1}

    def test_json_embutido_em_texto(self):
        result = safe_parse_json('Aqui está o resultado:\n{"valor": "teste"}\nFim.')
        assert result == {"valor": "teste"}

    def test_json_invalido_retorna_fallback(self):
        result = safe_parse_json("isso não é json", fallback={"erro": True})
        assert result == {"erro": True}

    def test_vazio_retorna_fallback(self):
        result = safe_parse_json("", fallback={})
        assert result == {}

    def test_none_retorna_fallback(self):
        result = safe_parse_json(None)
        assert result == {}

    def test_json_com_fence_sem_tipo(self):
        result = safe_parse_json('```\n{"x": 2}\n```')
        assert result == {"x": 2}


# ============================================================
# validar_numero_processo
# ============================================================

class TestValidarNumeroProcesso:
    def test_formato_valido(self):
        assert validar_numero_processo("1001424-29.2025.5.02.0511") is True

    def test_formato_valido_outro(self):
        assert validar_numero_processo("0000001-00.2024.5.15.0001") is True

    def test_formato_invalido_curto(self):
        assert validar_numero_processo("1001424") is False

    def test_formato_invalido_letras(self):
        assert validar_numero_processo("abcdefg-29.2025.5.02.0511") is False

    def test_vazio(self):
        assert validar_numero_processo("") is False

    def test_none(self):
        assert validar_numero_processo(None) is False

    def test_com_espacos(self):
        assert validar_numero_processo(" 1001424-29.2025.5.02.0511 ") is True


# ============================================================
# sanitizar_path
# ============================================================

class TestSanitizarPath:
    def test_path_valido(self, tmp_path):
        p = tmp_path / "test.txt"
        p.touch()
        result = sanitizar_path(str(p))
        assert result == p.resolve()

    def test_path_traversal_bloqueado(self):
        with pytest.raises(ValueError, match="traversal"):
            sanitizar_path("../../../etc/passwd")

    def test_path_fora_base_dir(self, tmp_path):
        with pytest.raises(ValueError, match="fora do diretório"):
            sanitizar_path("/etc/passwd", base_dir=str(tmp_path))

    def test_path_dentro_base_dir(self, tmp_path):
        p = tmp_path / "sub" / "file.txt"
        p.parent.mkdir()
        p.touch()
        result = sanitizar_path(str(p), base_dir=str(tmp_path))
        assert result == p.resolve()


# ============================================================
# validar_data_dmy
# ============================================================

class TestValidarDataDmy:
    def test_data_valida(self):
        assert validar_data_dmy("15/03/2025") is True

    def test_data_invalida_mes_13(self):
        assert validar_data_dmy("15/13/2025") is False

    def test_data_invalida_dia_32(self):
        assert validar_data_dmy("32/01/2025") is False

    def test_data_invalida_ano_1800(self):
        assert validar_data_dmy("01/01/1800") is False

    def test_formato_errado(self):
        assert validar_data_dmy("2025-03-15") is False

    def test_vazio(self):
        assert validar_data_dmy("") is False

    def test_none(self):
        assert validar_data_dmy(None) is False

    def test_com_espacos(self):
        assert validar_data_dmy(" 15/03/2025 ") is True
