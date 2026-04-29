"""Confirmação de rota: insere pericias e dispara transição automática de fase.

Princípio: NÃO mexe diretamente em `processos.fase`. Apenas insere/atualiza
linhas em `pericias` (com data_pericia + hora_pericia) e chama
`update_fase_for_numero` para que a derivação automática em
`database.fases.derive_fase` mova o processo para fase='pericia'.

Idempotência: usa `database.supabase.pericias.upsert_pericia` que faz
INSERT/UPDATE conforme já exista linha em pericias para o processo_id.
"""
from __future__ import annotations

from typing import Optional

from database.supabase._http import _patch
from database.supabase.pericias import upsert_pericia
from database.fases import update_fase_for_numero

from rota.modelo import get_rota_detalhada


def confirmar_rota(rota_id: str) -> dict:
    """Confirma a rota: insere/atualiza pericias e move fase para 'pericia'.

    Para cada parada:
      1. UPSERT em pericias(processo_id, data_pericia, hora_pericia)
      2. status_parada = 'confirmada'
      3. update_fase_for_numero (deriva fase=pericia automaticamente)

    Ao final:
      - rota.status = 'confirmada'

    Args:
        rota_id: ID da rota a confirmar.

    Returns:
        dict com {'status': 'confirmada', 'paradas_confirmadas': N, 'erros': []}

    Raises:
        ValueError: se rota não existe ou está vazia (sem paradas).
    """
    rota = get_rota_detalhada(rota_id)
    if not rota:
        raise ValueError(f"Rota {rota_id} não encontrada")

    paradas = rota.get("paradas") or []
    if not paradas:
        raise ValueError(f"Rota {rota_id} não tem paradas — adicione antes de confirmar")

    data_rota = rota["data"]  # ex: "2026-05-03"
    erros: list[dict] = []
    confirmadas = 0

    for parada in paradas:
        processo_id = parada["processo_id"]
        hora_inicio = parada.get("hora_inicio") or rota.get("hora_inicio") or "09:00"
        numero_processo = (parada.get("processo") or {}).get("numero_processo")

        try:
            # 1. UPSERT pericia
            upsert_pericia(processo_id, {
                "data_pericia": data_rota,
                "hora_pericia": hora_inicio,
            })

            # 2. status_parada = 'confirmada'
            _patch(
                f"rota_paradas?id=eq.{parada['id']}",
                {"status_parada": "confirmada"},
            )

            # 3. dispara derivação de fase (se temos número do processo)
            if numero_processo:
                update_fase_for_numero(numero_processo)

            confirmadas += 1
        except Exception as e:
            erros.append({"parada_id": parada["id"], "processo_id": processo_id, "erro": str(e)})

    # Atualiza status da rota se ao menos uma parada foi confirmada
    if confirmadas > 0:
        _patch(f"rotas?id=eq.{rota_id}", {"status": "confirmada"})

    return {
        "status": "confirmada" if confirmadas > 0 else "erro",
        "paradas_confirmadas": confirmadas,
        "paradas_total": len(paradas),
        "erros": erros,
    }
