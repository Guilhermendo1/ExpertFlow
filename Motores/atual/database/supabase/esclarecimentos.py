"""CRUD de esclarecimentos (pós-laudo)."""
from __future__ import annotations

from ._http import _get, _post, _patch


def get_esclarecimentos(processo_id, status=None):
    """Lista esclarecimentos de um processo."""
    query = f"esclarecimentos?processo_id=eq.{processo_id}&order=created_at"
    if status:
        query += f"&status=eq.{status}"
    return _get(query)


def inserir_esclarecimento(processo_id, parte, pergunta, doc_id=None):
    """Insere um esclarecimento (pergunta) pendente."""
    return _post("esclarecimentos", {
        "processo_id": processo_id,
        "parte": parte,
        "pergunta": pergunta,
        "doc_id": doc_id,
        "status": "pendente",
    })


def atualizar_resposta(esclarecimento_id, resposta_sugerida=None, resposta_final=None):
    """Atualiza resposta de um esclarecimento."""
    data = {}
    if resposta_sugerida is not None:
        data["resposta_sugerida"] = resposta_sugerida
    if resposta_final is not None:
        data["resposta_final"] = resposta_final
        data["status"] = "respondido"
    return _patch(f"esclarecimentos?id=eq.{esclarecimento_id}", data)
