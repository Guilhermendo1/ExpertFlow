"""CRUD de honorários + registrar pagamento + arquivamento."""
from __future__ import annotations

from ._http import _get, _patch, _upsert


def get_honorario(processo_id):
    """Busca honorario por processo_id."""
    data = _get(f"honorarios?processo_id=eq.{processo_id}")
    return data[0] if data else None


def upsert_honorario(processo_id, valor_arbitrado=None, pagador=None,
                     data_sentenca=None, resultado_pericia=None,
                     data_previsao_pagamento=None, data_pagamento=None,
                     status=None, observacoes=None):
    """Cria ou atualiza honorario de um processo."""
    record = {"processo_id": processo_id}
    for campo, valor in [
        ("valor_arbitrado", valor_arbitrado),
        ("pagador", pagador),
        ("data_sentenca", data_sentenca),
        ("resultado_pericia", resultado_pericia),
        ("data_previsao_pagamento", data_previsao_pagamento),
        ("data_pagamento", data_pagamento),
        ("status", status),
        ("observacoes", observacoes),
    ]:
        if valor is not None:
            record[campo] = valor
    return _upsert("honorarios", record)


def registrar_pagamento(processo_id, data_pagamento):
    """Registra pagamento e arquiva o processo automaticamente.

    Atualiza honorarios.data_pagamento + status='pago' e processos.fase='arquivado'.
    Campo processos.status é DEPRECATED — use processos.fase.
    """
    existing = get_honorario(processo_id)
    if existing:
        _patch(
            f"honorarios?id=eq.{existing['id']}",
            {"data_pagamento": data_pagamento, "status": "pago"}
        )
    _patch(
        f"processos?id=eq.{processo_id}",
        {"fase": "arquivado"}
    )
    return True
