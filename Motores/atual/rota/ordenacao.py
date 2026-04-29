"""Ordenação de paradas: agrupar por cidade + auto-empilhar horários.

Lógica 100% pura — sem dependência de banco de dados.
"""
from __future__ import annotations

from datetime import time, datetime, timedelta
from typing import Iterable


def agrupar_por_cidade(paradas: list[dict]) -> list[dict]:
    """Reordena paradas agrupando as da mesma cidade contiguamente.

    Mantém a ordem relativa de paradas na mesma cidade. Cidades vazias
    (None ou string em branco) vão pro fim. A primeira ocorrência de cada
    cidade define a posição do grupo.

    Args:
        paradas: lista de dicts com pelo menos a chave 'cidade'.

    Returns:
        Nova lista (não muta a entrada) com paradas agrupadas.
    """
    if not paradas:
        return []

    # Mapeia cidade → posição da primeira ocorrência (preserva ordem de chegada)
    primeira_pos: dict[str, int] = {}
    for i, p in enumerate(paradas):
        cidade = (p.get("cidade") or "").strip()
        if cidade and cidade not in primeira_pos:
            primeira_pos[cidade] = i

    def chave(p: dict) -> tuple[int, int]:
        cidade = (p.get("cidade") or "").strip()
        if not cidade:
            # Cidade vazia → vai pro fim
            return (10**9, paradas.index(p))
        return (primeira_pos[cidade], paradas.index(p))

    return sorted(paradas, key=chave)


def auto_empilhar_horarios(
    paradas: list[dict],
    hora_inicio: time,
    duracao_min: int,
    buffer_min: int,
) -> list[dict]:
    """Empilha horários sequencialmente em cada parada.

    Para a parada N (zero-indexed):
        hora_inicio_N = hora_inicio + N * (duracao_min + buffer_min)
        hora_fim_N    = hora_inicio_N + duracao_min

    Args:
        paradas: lista de dicts (qualquer outro campo é preservado).
        hora_inicio: time da primeira parada.
        duracao_min: duração de cada parada em minutos (>= 1).
        buffer_min: tempo de deslocamento/buffer entre paradas em minutos (>= 0).

    Returns:
        Nova lista com hora_inicio e hora_fim preenchidos. Não muta a entrada.
    """
    if not paradas:
        return []
    if duracao_min < 1:
        raise ValueError("duracao_min deve ser >= 1")
    if buffer_min < 0:
        raise ValueError("buffer_min deve ser >= 0")

    base = datetime.combine(datetime.today(), hora_inicio)
    incremento_min = duracao_min + buffer_min

    out: list[dict] = []
    for i, p in enumerate(paradas):
        novo = dict(p)  # cópia rasa
        inicio_dt = base + timedelta(minutes=i * incremento_min)
        fim_dt = inicio_dt + timedelta(minutes=duracao_min)
        novo["hora_inicio"] = inicio_dt.time()
        novo["hora_fim"] = fim_dt.time()
        out.append(novo)
    return out
