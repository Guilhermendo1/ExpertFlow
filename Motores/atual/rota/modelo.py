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


# ============================================================
# PARADAS — CRUD
# ============================================================

def adicionar_parada(
    rota_id: str,
    processo_id: str,
    ordem: Optional[int] = None,
    hora_inicio: Optional[str] = None,
    hora_fim: Optional[str] = None,
    observacoes: Optional[str] = None,
) -> str:
    """Adiciona uma parada à rota. Se `ordem` não for informada, vai pro fim."""
    if ordem is None:
        existentes = _get(f"rota_paradas?rota_id=eq.{rota_id}&select=ordem")
        max_ordem = max((p["ordem"] for p in existentes), default=0)
        ordem = max_ordem + 1

    payload = {
        "rota_id": rota_id,
        "processo_id": processo_id,
        "ordem": ordem,
        "status_parada": "rascunho",
    }
    if hora_inicio:
        payload["hora_inicio"] = hora_inicio
    if hora_fim:
        payload["hora_fim"] = hora_fim
    if observacoes:
        payload["observacoes"] = observacoes

    result = _post("rota_paradas", [payload])
    return result[0]["id"]


def remover_parada(parada_id: str) -> None:
    """Remove uma parada da rota. Não dispara erros se parada já foi removida."""
    _delete(f"rota_paradas?id=eq.{parada_id}")


def reordenar_paradas(rota_id: str, paradas_ordenadas: list[str]) -> None:
    """Atualiza a ordem das paradas conforme lista (1-indexed).

    Args:
        rota_id: ID da rota (usado apenas para auditoria/log futuro).
        paradas_ordenadas: lista de parada_ids na ordem desejada.
    """
    for i, parada_id in enumerate(paradas_ordenadas, start=1):
        _patch(f"rota_paradas?id=eq.{parada_id}", {"ordem": i})


def listar_rotas(perito_id: str, status: Optional[str] = None) -> list[dict]:
    """Lista rotas do perito (mais recentes primeiro), opcionalmente filtrando por status."""
    url = f"rotas?perito_id=eq.{perito_id}&select=*&order=data.desc"
    if status:
        url += f"&status=eq.{status}"
    return _get(url)


def get_rota_detalhada(rota_id: str) -> Optional[dict]:
    """Retorna rota + paradas + processo de cada parada (join via PostgREST)."""
    rotas = _get(f"rotas?id=eq.{rota_id}&select=*")
    if not rotas:
        return None
    rota = rotas[0]

    # PostgREST embed: paradas + processos relacionados
    paradas = _get(
        f"rota_paradas?rota_id=eq.{rota_id}"
        f"&select=*,processos(numero_processo,cidade,endereco_pericia,reclamante_nome,data_limite,fase)"
        f"&order=ordem.asc"
    )
    # Normaliza estrutura: 'processos' (embed) vira 'processo' (singular)
    rota["paradas"] = [
        {**p, "processo": p.pop("processos", None)}
        for p in paradas
    ]
    return rota
