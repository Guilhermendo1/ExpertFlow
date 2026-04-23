"""CRUD de peritos (catálogo) + vínculos processo_peritos."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _delete, _insert_batch


def get_perito(nome):
    """Busca perfil completo do perito por nome (com CREA, honorários, etc.)."""
    encoded = urllib.parse.quote(nome.strip())
    peritos = _get(f"peritos?nome=eq.{encoded}&select=*&ativo=eq.true")
    if peritos:
        return peritos[0]
    # Tentar por nome_completo
    peritos = _get(f"peritos?nome_completo=ilike.*{encoded}*&select=*&ativo=eq.true")
    return peritos[0] if peritos else None


def get_or_create_perito(nome, nome_completo=None):
    """Busca perito por nome ou cria se não existe."""
    encoded = urllib.parse.quote(nome.strip())
    peritos = _get(f"peritos?nome=eq.{encoded}&select=id,nome")
    if peritos:
        return peritos[0]["id"]

    # Tentar por nome_completo
    if nome_completo:
        encoded_full = urllib.parse.quote(nome_completo.strip())
        peritos = _get(f"peritos?nome_completo=eq.{encoded_full}&select=id,nome")
        if peritos:
            return peritos[0]["id"]

    # Criar novo
    result = _post("peritos", [{"nome": nome, "nome_completo": nome_completo, "ativo": True}])
    return result[0]["id"] if result else None


def upsert_processo_peritos(processo_id, perito_nome, tipo_pericia=None, responsavel=True,
                            outros_peritos=None):
    """
    Gerencia relações processo-perito.
    """
    # Deletar existentes
    _delete(f"processo_peritos?processo_id=eq.{processo_id}")

    records = []

    # Perito responsável
    if perito_nome:
        perito_id = get_or_create_perito(perito_nome)
        if perito_id:
            records.append({
                "processo_id": processo_id,
                "perito_id": perito_id,
                "tipo_pericia": tipo_pericia,
                "responsavel": True,
            })

    # Outros peritos
    if outros_peritos:
        for nome in outros_peritos:
            nome = nome.strip()
            if not nome:
                continue
            pid = get_or_create_perito(nome)
            if pid and pid not in [r["perito_id"] for r in records]:
                records.append({
                    "processo_id": processo_id,
                    "perito_id": pid,
                    "tipo_pericia": None,
                    "responsavel": False,
                })

    return _insert_batch("processo_peritos", records) if records else []
