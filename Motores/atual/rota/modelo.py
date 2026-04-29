"""CRUD de rotas e paradas via PostgREST/Supabase."""
from __future__ import annotations

import urllib.parse
from datetime import date, time
from typing import Optional

from database.supabase._http import _get, _post, _patch, _delete


# ============================================================
# ROTAS — CRUD
# ============================================================

def criar_rota(
    perito_id: str,
    data: date,
    hora_inicio: str = "09:00",
    duracao_padrao_min: int = 60,
    buffer_padrao_min: int = 30,
    observacoes: Optional[str] = None,
) -> str:
    """Cria uma rota nova com status='draft'. Retorna rota_id."""
    payload = {
        "perito_id": perito_id,
        "data": data.isoformat() if isinstance(data, date) else data,
        "hora_inicio": hora_inicio,
        "duracao_padrao_min": duracao_padrao_min,
        "buffer_padrao_min": buffer_padrao_min,
        "status": "draft",
    }
    if observacoes:
        payload["observacoes"] = observacoes
    result = _post("rotas", [payload])
    return result[0]["id"]


def get_rota(rota_id: str) -> Optional[dict]:
    """Busca uma rota pelo ID. Retorna None se não existe."""
    rows = _get(f"rotas?id=eq.{rota_id}&select=*")
    return rows[0] if rows else None
