#!/usr/bin/env python3
"""
SmartFlow — Utilitários compartilhados para chamadas LLM.

Retry com backoff exponencial, validação de inputs, parsing seguro de JSON.
"""

import re
import time
import json
import logging
from pathlib import Path

log = logging.getLogger("smartflow.utils_llm")

# ============================================================
# RETRY COM BACKOFF EXPONENCIAL
# ============================================================

def call_with_retry(fn, max_retries=3, base_delay=1.0, retryable_errors=None):
    """Executa fn() com retry e backoff exponencial.

    Args:
        fn: callable sem argumentos (use lambda para passar args)
        max_retries: número máximo de tentativas
        base_delay: delay base em segundos (1s, 2s, 4s...)
        retryable_errors: tuple de exceções que permitem retry (default: todas)

    Returns:
        Resultado de fn()

    Raises:
        Última exceção se todas tentativas falharem
    """
    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            return fn()
        except Exception as e:
            last_error = e
            err_msg = str(e).lower()

            # Erros não-retryáveis: auth, billing, bad request
            if any(kw in err_msg for kw in ["invalid_api_key", "authentication", "401", "403"]):
                log.error("Erro de autenticação (não retryável): %s", e)
                raise

            if retryable_errors and not isinstance(e, retryable_errors):
                raise

            if attempt < max_retries:
                wait = base_delay * (2 ** (attempt - 1))
                log.warning("Tentativa %d/%d falhou: %s. Retry em %.1fs...",
                            attempt, max_retries, type(e).__name__, wait)
                time.sleep(wait)
            else:
                log.error("Todas %d tentativas falharam: %s", max_retries, e)
    raise last_error


# ============================================================
# PARSE SEGURO DE JSON
# ============================================================

def safe_parse_json(raw: str, fallback: dict = None) -> dict:
    """Parseia JSON com fallback robusto.

    Remove markdown fences, tenta regex extraction se parse falhar.
    """
    if not raw:
        return fallback or {}

    cleaned = raw.strip()
    # Remover markdown code fences
    cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
    cleaned = re.sub(r'\s*```$', '', cleaned)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Tentar extrair JSON de dentro do texto
        m = re.search(r'\{[\s\S]+\}', cleaned)
        if m:
            try:
                return json.loads(m.group())
            except json.JSONDecodeError:
                pass
        log.warning("Falha ao parsear JSON (len=%d): %s...", len(raw), raw[:100])
        return fallback or {}


# ============================================================
# VALIDAÇÃO DE INPUTS
# ============================================================

_RE_NUMERO_PROCESSO = re.compile(r'^\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}$')

def validar_numero_processo(numero: str) -> bool:
    """Valida formato de número de processo CNJ: NNNNNNN-DD.AAAA.J.TT.OOOO"""
    if not numero or not isinstance(numero, str):
        return False
    return bool(_RE_NUMERO_PROCESSO.match(numero.strip()))


def sanitizar_path(path: str, base_dir: str = None) -> Path:
    """Sanitiza path prevenindo path traversal.

    Args:
        path: caminho a sanitizar
        base_dir: diretório base permitido (se None, aceita qualquer caminho absoluto)

    Returns:
        Path resolvido e validado

    Raises:
        ValueError: se path contém traversal ou está fora de base_dir
    """
    p = Path(path).resolve()

    # Bloquear path traversal
    if ".." in str(path):
        raise ValueError(f"Path traversal detectado: {path}")

    if base_dir:
        base = Path(base_dir).resolve()
        if not str(p).startswith(str(base)):
            raise ValueError(f"Path fora do diretório permitido: {p} (base: {base})")

    return p


_RE_DATE_DMY = re.compile(r'^(\d{2})/(\d{2})/(\d{4})$')

def validar_data_dmy(data: str) -> bool:
    """Valida data no formato DD/MM/YYYY com ranges razoáveis."""
    if not data or not isinstance(data, str):
        return False
    m = _RE_DATE_DMY.match(data.strip())
    if not m:
        return False
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return 1 <= d <= 31 and 1 <= mo <= 12 and 1900 <= y <= 2100
