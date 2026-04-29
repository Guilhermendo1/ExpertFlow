"""Listagem de processos elegíveis para entrar em uma rota.

Critério principal: fase='agendamento' do perito logado.
Filtros adicionais: cidade, vara, urgência, tipo de perícia.
"""
from __future__ import annotations

import urllib.parse
from datetime import date, timedelta
from typing import Optional

from database.supabase._http import _get


def listar_elegiveis(
    perito_id: str,
    cidade: Optional[str] = None,
    vara: Optional[str] = None,
    urgencia: Optional[str] = None,  # 'urgente' | 'proximo' | None
    tipo: Optional[str] = None,      # 'insalubridade' | 'periculosidade' | None
    limit: int = 100,
) -> list[dict]:
    """Lista processos elegíveis para entrar numa rota.

    Args:
        perito_id: filtra processos vinculados a este perito (via processo_peritos M2M).
        cidade: filtra por nome exato da cidade.
        vara: filtra por LIKE no nome da vara.
        urgencia: 'urgente' (data_limite ≤ hoje+7d) | 'proximo' (≤ hoje+15d).
        tipo: filtra processos com tipo daquele tipo (substring no campo tipo_pericia).
        limit: máximo de resultados.

    Returns:
        Lista de dicts com campos básicos do processo.
    """
    # Vínculo perito↔processo é via tabela M2M `processo_peritos`.
    # PostgREST permite embed inner join: o filtro processo_peritos.perito_id=eq.X
    # combinado com `processo_peritos!inner(perito_id)` no select faz join e filtra.
    select = (
        "id,numero_processo,reclamante_nome,cidade,"
        "endereco_pericia,vara,tipo_pericia,data_limite,fase,"
        "processo_peritos!inner(perito_id)"
    )
    parts = [
        f"select={select}",
        "fase=eq.agendamento",
        f"processo_peritos.perito_id=eq.{perito_id}",
        f"limit={limit}",
        "order=data_limite.asc.nullslast",
    ]

    if cidade:
        parts.append(f"cidade=eq.{urllib.parse.quote(cidade)}")
    if vara:
        parts.append(f"vara=ilike.*{urllib.parse.quote(vara)}*")
    if urgencia == "urgente":
        limite = (date.today() + timedelta(days=7)).isoformat()
        parts.append(f"data_limite=lte.{limite}")
    elif urgencia == "proximo":
        limite = (date.today() + timedelta(days=15)).isoformat()
        parts.append(f"data_limite=lte.{limite}")
    if tipo:
        parts.append(f"tipo_pericia=ilike.*{urllib.parse.quote(tipo)}*")

    url = "processos?" + "&".join(parts)
    return _get(url)
