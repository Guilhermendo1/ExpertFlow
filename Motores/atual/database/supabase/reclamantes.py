"""CRUD de reclamantes + vínculo com processo."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _patch


def upsert_reclamante(nome):
    """Cria ou retorna ID de reclamante no catálogo."""
    if not nome or not nome.strip():
        return None
    nome = nome.strip()
    existing = _get(f"reclamantes?nome=eq.{urllib.parse.quote(nome)}&limit=1")
    if existing:
        return existing[0]["id"]
    result = _post("reclamantes", {"nome": nome})
    return result[0]["id"] if result else None


def vincular_reclamante_processo(processo_id, reclamante_id):
    """Vincula reclamante ao processo via FK reclamante_id."""
    return _patch(f"processos?id=eq.{processo_id}", {"reclamante_id": reclamante_id})
