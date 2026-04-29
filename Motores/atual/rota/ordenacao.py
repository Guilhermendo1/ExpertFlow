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
