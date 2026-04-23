"""CRUD de agentes insalubres/periculosos."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post


def upsert_agentes(processo_id, agentes_list, tipo="insalubre"):
    """
    Gerencia agentes insalubres/periculosos de um processo.
    agentes_list: lista de nomes de agentes
    """
    if not agentes_list:
        return

    nr = "NR15" if tipo == "insalubre" else "NR16"

    for nome in agentes_list:
        nome = nome.strip()
        if not nome or len(nome) < 2:
            continue

        encoded_nome = urllib.parse.quote(nome)
        existing = _get(f"agentes?nome=eq.{encoded_nome}&tipo=eq.{tipo}&select=id")
        if existing:
            agente_id = existing[0]["id"]
        else:
            result = _post("agentes", [{"nome": nome, "tipo": tipo, "nr": nr}])
            agente_id = result[0]["id"] if result else None

        if agente_id:
            assoc = _get(f"processo_agentes?processo_id=eq.{processo_id}&agente_id=eq.{agente_id}&select=id")
            if not assoc:
                try:
                    _post("processo_agentes", [{"processo_id": processo_id, "agente_id": agente_id}])
                except Exception as e:
                    if "23505" not in str(e):  # Ignorar UNIQUE violation (já existe)
                        raise
