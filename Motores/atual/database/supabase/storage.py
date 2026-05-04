"""Supabase Storage — upload, download, listagem e URLs."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

from ._http import SUPABASE_URL, SUPABASE_KEY, _SSL_CTX, HTTP_TIMEOUT, log


def storage_upload(bucket: str, file_path, storage_path: str = None) -> bool:
    """
    Upload de arquivo para Supabase Storage.

    Args:
        bucket: nome do bucket (templates, checklists, pre-laudos, processospdf)
        file_path: caminho local do arquivo (str ou Path)
        storage_path: caminho no storage (default: nome do arquivo)

    Returns:
        True se sucesso
    """
    import mimetypes
    from pathlib import Path as _Path

    file_path = _Path(file_path)
    if storage_path is None:
        storage_path = file_path.name

    mime_type, _ = mimetypes.guess_type(str(file_path))
    if mime_type is None:
        mime_type = "application/octet-stream"

    with open(file_path, "rb") as f:
        data = f.read()

    encoded_path = urllib.parse.quote(storage_path, safe="/")
    url = f"storage/v1/object/{bucket}/{encoded_path}"

    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/{url}",
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "apikey": SUPABASE_KEY,
                "Content-Type": mime_type,
                "x-upsert": "true",
            },
        )
        urllib.request.urlopen(req, context=_SSL_CTX, timeout=HTTP_TIMEOUT)
        return True
    except Exception as e:
        log.error("Storage upload error: %s", e)
        return False


def storage_download(bucket: str, storage_path: str, local_path) -> bool:
    """
    Download de arquivo do Supabase Storage.

    Args:
        bucket: nome do bucket
        storage_path: caminho no storage
        local_path: caminho local para salvar (str ou Path)

    Returns:
        True se sucesso
    """
    from pathlib import Path as _Path

    local_path = _Path(local_path)
    encoded_path = urllib.parse.quote(storage_path, safe="/")
    url = f"storage/v1/object/{bucket}/{encoded_path}"

    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/{url}",
            headers={
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "apikey": SUPABASE_KEY,
            },
        )
        resp = urllib.request.urlopen(req, context=_SSL_CTX, timeout=HTTP_TIMEOUT)

        local_path.parent.mkdir(parents=True, exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(resp.read())
        return True
    except Exception as e:
        log.error("Storage download error: %s", e)
        return False


def storage_list(bucket: str, prefix: str = "") -> list:
    """
    Lista arquivos em um bucket do Storage.

    Args:
        bucket: nome do bucket
        prefix: prefixo/pasta para filtrar

    Returns:
        Lista de dicts com name, id, metadata
    """
    url = f"{SUPABASE_URL}/storage/v1/object/list/{bucket}"
    data = json.dumps({"prefix": prefix, "limit": 1000}).encode()

    try:
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "apikey": SUPABASE_KEY,
            "Content-Type": "application/json",
        })
        resp = urllib.request.urlopen(req, context=_SSL_CTX, timeout=HTTP_TIMEOUT)
        return json.loads(resp.read()) or []
    except Exception as e:
        log.error("Storage list error: %s", e)
        return []


def storage_get_url(bucket: str, storage_path: str) -> str:
    """Retorna URL pública (signed) para download de arquivo."""
    encoded_path = urllib.parse.quote(storage_path, safe="/")
    return f"{SUPABASE_URL}/storage/v1/object/{bucket}/{encoded_path}"
