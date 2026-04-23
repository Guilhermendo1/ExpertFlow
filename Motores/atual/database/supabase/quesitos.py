"""CRUD de quesitos."""
from __future__ import annotations

from ._http import _get, _post, _patch


def upsert_quesitos(processo_id, parte, conteudo):
    """Insert ou update quesitos. Grava no campo 'pergunta' da tabela."""
    existing = _get(f"quesitos?processo_id=eq.{processo_id}&parte=eq.{parte}&select=id")

    if existing:
        _patch(f"quesitos?id=eq.{existing[0]['id']}", {"pergunta": conteudo})
    else:
        _post("quesitos", [{"processo_id": processo_id, "parte": parte, "numero": 1, "pergunta": conteudo}])
