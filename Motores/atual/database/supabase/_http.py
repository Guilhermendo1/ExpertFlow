"""HTTP helpers + configuração do Supabase.

Este módulo é a BASE de tudo em `database/supabase/`. Não deve importar
de nenhum outro módulo do subpacote — apenas de `config` (que vem do pacote
`smartflow` instalado editable).

Exports:
    _request, _get, _post, _patch, _upsert, _delete, _insert_batch
    log, SUPABASE_URL, SUPABASE_KEY, HTTP_TIMEOUT, HTTP_MAX_RETRIES, _SSL_CTX
"""
from __future__ import annotations

import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ============================================================
# CONFIG (centralizado via config.py — pacote smartflow editable)
# ============================================================
try:
    from config import (
        SUPABASE_URL, SUPABASE_KEY, SSL_CTX as _SSL_CTX,
        HTTP_TIMEOUT, HTTP_MAX_RETRIES, get_logger,
    )
    log = get_logger("database")
except ImportError:
    # Fallback para execução standalone (sem pacote instalado)
    _BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent.parent
    _env_path = _BASE_DIR / ".env"
    _env_vars: dict[str, str] = {}
    if _env_path.exists():
        for line in _env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                _env_vars[k.strip()] = v.strip()
    SUPABASE_URL = _env_vars.get("SUPABASE_URL", os.environ.get("SUPABASE_URL", ""))
    SUPABASE_KEY = _env_vars.get("SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_SERVICE_KEY", ""))
    HTTP_TIMEOUT = 10
    HTTP_MAX_RETRIES = 3
    try:
        import certifi
        _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        _SSL_CTX = ssl.create_default_context()
    log = logging.getLogger("smartflow.database")


# ============================================================
# HTTP HELPERS
# ============================================================

def _request(path, method="GET", data=None, headers_extra=None):
    """Request genérico ao Supabase REST API com timeout e retry."""
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    if headers_extra:
        headers.update(headers_extra)

    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    last_error = None
    for attempt in range(1, HTTP_MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, context=_SSL_CTX, timeout=HTTP_TIMEOUT) as resp:
                text = resp.read().decode("utf-8")
                return json.loads(text) if text.strip() else []
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            log.error("HTTP %d em %s %s: %s", e.code, method, path, error_body[:300])
            if e.code < 500:
                raise  # 4xx não vale retry
            last_error = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log.warning("Tentativa %d/%d falhou em %s %s: %s", attempt, HTTP_MAX_RETRIES, method, path, e)
            last_error = e
        if attempt < HTTP_MAX_RETRIES:
            wait = 2 ** (attempt - 1)  # 1s, 2s
            log.info("Retry em %ds...", wait)
            time.sleep(wait)
    raise last_error


def _get(path):
    return _request(path, method="GET")


def _post(path, data):
    return _request(path, method="POST", data=data)


def _patch(path, data):
    return _request(path, method="PATCH", data=data)


def _upsert(table, data, on_conflict=None):
    """Insert com merge em duplicatas."""
    headers_extra = {"Prefer": "return=representation,resolution=merge-duplicates"}
    return _request(table, method="POST", data=data, headers_extra=headers_extra)


def _delete(path):
    return _request(path, method="DELETE")


def _insert_batch(table, records, batch_size=200):
    """Insert em lotes."""
    if not records:
        return []
    results = []
    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        results.extend(_post(table, batch))
    return results
