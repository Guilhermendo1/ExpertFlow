"""CRUD de empresas (catálogo global) + vínculos processo_empresas."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _patch, _delete, _insert_batch


def upsert_empresa(nome, cnpj=None, ramo_atividade=None, cnae=None,
                   endereco=None, cidade=None, estado=None):
    """Upsert empresa no catálogo global.

    Lookup: por CNPJ (se disponível) ou por nome exato.
    Returns: empresa_id (UUID string)
    """
    if not nome:
        return None

    # Tentar buscar por CNPJ primeiro
    if cnpj:
        encoded_cnpj = urllib.parse.quote(cnpj.strip())
        existing = _get(f"empresas?cnpj=eq.{encoded_cnpj}&select=id")
        if existing:
            update = {}
            if ramo_atividade:
                update["ramo_atividade"] = ramo_atividade
            if cnae:
                update["cnae"] = cnae
            if endereco:
                update["endereco"] = endereco
            if cidade:
                update["cidade"] = cidade
            if estado:
                update["estado"] = estado
            if update:
                _patch(f"empresas?id=eq.{existing[0]['id']}", update)
            return existing[0]["id"]

    # Buscar por nome exato
    encoded_nome = urllib.parse.quote(nome.strip())
    existing = _get(f"empresas?nome=eq.{encoded_nome}&select=id")
    if existing:
        return existing[0]["id"]

    # Criar nova
    record = {"nome": nome}
    if cnpj:
        record["cnpj"] = cnpj
    if ramo_atividade:
        record["ramo_atividade"] = ramo_atividade
    if cnae:
        record["cnae"] = cnae
    if endereco:
        record["endereco"] = endereco
    if cidade:
        record["cidade"] = cidade
    if estado:
        record["estado"] = estado

    result = _post("empresas", [record])
    return result[0]["id"] if result else None


def upsert_processo_empresas(processo_id, empresas_list):
    """Vincula empresas a um processo.
    empresas_list: [{"empresa_id": "uuid", "ordem": 1, "principal": True}, ...]
    Deletes existing links and inserts new ones.
    """
    if not processo_id or not empresas_list:
        return []

    # Deletar vínculos existentes
    _delete(f"processo_empresas?processo_id=eq.{processo_id}")

    # Inserir novos
    records = [{"processo_id": processo_id, **e} for e in empresas_list]
    return _insert_batch("processo_empresas", records) if records else []


def upsert_reclamadas(processo_id, reclamadas_list):
    """DEPRECATED: usar upsert_empresa() + upsert_processo_empresas() em vez disso.
    Mantida apenas para compatibilidade com scripts antigos.
    """
    # Deletar existentes
    _delete(f"reclamadas?processo_id=eq.{processo_id}")

    # Inserir novas
    records = [{"processo_id": processo_id, **r} for r in reclamadas_list]
    return _insert_batch("reclamadas", records) if records else []
