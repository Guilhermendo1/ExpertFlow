"""CRUD de advogados (catálogo) + vínculos processo_advogados."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _patch


def upsert_advogado(nome, oab=None, email=None, escritorio=None):
    """Cria ou retorna ID de advogado no catálogo.

    Busca por OAB primeiro (UNIQUE index), depois por nome.
    Atualiza dados faltantes se encontrar existente.
    """
    if not nome or not nome.strip():
        return None
    nome = nome.strip()

    # Prioridade 1: buscar por OAB (identificador único)
    existing = None
    if oab and oab.strip():
        oab = oab.strip()
        existing = _get(f"advogados?oab=eq.{urllib.parse.quote(oab)}&limit=1")

    # Prioridade 2: buscar por nome
    if not existing:
        existing = _get(f"advogados?nome=eq.{urllib.parse.quote(nome)}&limit=1")

    if existing:
        adv_id = existing[0]["id"]
        update = {}
        if oab and not existing[0].get("oab"):
            update["oab"] = oab
        if email and not existing[0].get("email"):
            update["email"] = email
        if escritorio and not existing[0].get("escritorio"):
            update["escritorio"] = escritorio
        # Atualizar nome se o existente veio de OCR ruim e o novo é mais limpo
        if nome and existing[0].get("nome") and len(nome) < len(existing[0]["nome"]):
            update["nome"] = nome
        if update:
            _patch(f"advogados?id=eq.{adv_id}", update)
        return adv_id

    record = {"nome": nome}
    if oab:
        record["oab"] = oab
    if email:
        record["email"] = email
    if escritorio:
        record["escritorio"] = escritorio
    try:
        result = _post("advogados", record)
        return result[0]["id"] if result else None
    except Exception as e:
        # UNIQUE violation: advogado com mesma OAB inserido concorrentemente
        if "23505" in str(e) and oab:
            existing = _get(f"advogados?oab=eq.{urllib.parse.quote(oab)}&limit=1")
            return existing[0]["id"] if existing else None
        raise


def vincular_advogado_processo(processo_id, advogado_id, parte="reclamante"):
    """Vincula advogado ao processo (idempotente — ignora se já existe)."""
    existing = _get(f"processo_advogados?processo_id=eq.{processo_id}&advogado_id=eq.{advogado_id}&limit=1")
    if existing:
        return existing[0]
    try:
        return _post("processo_advogados", {
            "processo_id": processo_id,
            "advogado_id": advogado_id,
            "parte": parte,
        })
    except Exception as e:
        if "23505" not in str(e):
            raise
        return _get(f"processo_advogados?processo_id=eq.{processo_id}&advogado_id=eq.{advogado_id}&limit=1")
