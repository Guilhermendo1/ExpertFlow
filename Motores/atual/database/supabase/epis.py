"""CRUD de EPIs e EPCs."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post


def upsert_epis(processo_id, epis_list, tipo="EPI"):
    """
    Gerencia EPIs/EPCs de um processo.
    epis_list: lista de nomes de EPIs
    """
    if not epis_list:
        return

    for nome in epis_list:
        nome = nome.strip().lower()
        if not nome or len(nome) < 2:
            continue

        # Buscar ou criar no catálogo
        encoded = urllib.parse.quote(nome)
        existing = _get(f"catalogo_epis?nome=eq.{encoded}&select=id")
        if existing:
            epi_id = existing[0]["id"]
        else:
            result = _post("catalogo_epis", [{"nome": nome, "tipo": tipo}])
            epi_id = result[0]["id"] if result else None

        if epi_id:
            # Verificar se associação já existe
            assoc = _get(f"processo_epis?processo_id=eq.{processo_id}&epi_id=eq.{epi_id}&select=id")
            if not assoc:
                _post("processo_epis", [{"processo_id": processo_id, "epi_id": epi_id}])
