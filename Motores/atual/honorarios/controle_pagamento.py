#!/usr/bin/env python3
"""Controle de pagamento de honorários e arquivamento automático."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "database"))
from honorarios.extrair_sentenca import extrair_dados_sentenca


def _get_supabase():
    import supabase_client as sb
    return sb


def processar_sentenca(numero_processo: str, texto_sentenca: str, data_sentenca: str = None) -> dict:
    sb = _get_supabase()
    dados = extrair_dados_sentenca(texto_sentenca, data_sentenca)
    procs = sb._get(f"processos?numero_processo=eq.{numero_processo}&select=id")
    if not procs:
        raise ValueError(f"Processo {numero_processo} não encontrado no Supabase")
    processo_id = procs[0]["id"]
    sb.upsert_honorario(
        processo_id=processo_id,
        valor_arbitrado=dados["valor_arbitrado"],
        pagador=dados["pagador"],
        data_sentenca=dados["data_sentenca"],
        resultado_pericia=dados["resultado_pericia"],
        data_previsao_pagamento=dados["data_previsao_pagamento"],
        status="aguardando_pagamento",
    )
    sb._patch(f"processos?id=eq.{processo_id}", {"status": "Sentença"})
    return dados


def confirmar_pagamento(processo_id: str, data_pagamento: str) -> bool:
    sb = _get_supabase()
    return sb.registrar_pagamento(processo_id, data_pagamento)
