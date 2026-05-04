"""CRUD de assistentes técnicos (catálogo) + vínculos processo_assistentes."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _patch


def upsert_assistente_tecnico(nome, email=None):
    """Cria ou retorna ID de assistente técnico no catálogo."""
    if not nome or not nome.strip():
        return None
    nome = nome.strip()
    existing = _get(f"assistentes_tecnicos?nome=eq.{urllib.parse.quote(nome)}&limit=1")
    if existing:
        ast_id = existing[0]["id"]
        if email and not existing[0].get("email"):
            _patch(f"assistentes_tecnicos?id=eq.{ast_id}", {"email": email})
        return ast_id
    record = {"nome": nome}
    if email:
        record["email"] = email
    result = _post("assistentes_tecnicos", record)
    return result[0]["id"] if result else None


def vincular_assistente_processo(processo_id, assistente_id, parte="reclamada"):
    """Vincula assistente técnico ao processo (idempotente)."""
    existing = _get(f"processo_assistentes?processo_id=eq.{processo_id}&assistente_id=eq.{assistente_id}&limit=1")
    if existing:
        return existing[0]
    try:
        return _post("processo_assistentes", {
            "processo_id": processo_id,
            "assistente_id": assistente_id,
            "parte": parte,
        })
    except Exception as e:
        if "23505" not in str(e):
            raise
        return _get(f"processo_assistentes?processo_id=eq.{processo_id}&assistente_id=eq.{assistente_id}&limit=1")
