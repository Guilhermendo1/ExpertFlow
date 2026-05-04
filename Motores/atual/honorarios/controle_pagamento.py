#!/usr/bin/env python3
"""Controle de pagamento de honorários e arquivamento automático.

Este módulo é uma fachada fina que orquestra:
  - extrair_dados_sentenca (honorarios.extrair_sentenca)
  - upsert_honorario (supabase_client)
  - update_fase_for_numero (database.fases)

Para CONFIRMAR pagamento, use diretamente:
  - honorarios.pipeline_honorarios.confirmar_pagamento_completo() — CLI
  - supabase_client.registrar_pagamento(processo_id, data) — API

A função `confirmar_pagamento` foi removida (era só um alias de `registrar_pagamento`).
"""
# Pacote `smartflow` instalado em editable mode (pip install -e .)
from honorarios.extrair_sentenca import extrair_dados_sentenca


def processar_sentenca(numero_processo: str, texto_sentenca: str, data_sentenca: str = None) -> dict:
    """Extrai dados de uma sentença já isolada e persiste em `honorarios`.

    Fluxo:
      1. Extrai valor/pagador/resultado via regex + LLM fallback
      2. Upsert em honorarios (status='aguardando')
      3. Re-deriva processos.fase (vai para 'pagamento' automaticamente)

    Uso típico: quando o perito já tem o texto isolado da sentença,
    sem precisar rodar o pipeline completo do extrator.
    """
    from database import supabase_client as sb
    from database.fases import update_fase_for_numero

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
        status="aguardando",
    )

    # Re-deriva fase: upsert_honorario populou o valor → fase='pagamento'
    try:
        update_fase_for_numero(numero_processo)
    except Exception as _fase_err:
        import logging
        logging.getLogger("smartflow.controle_pagamento").warning(
            "Falha ao re-derivar fase após upsert_honorario: %s", _fase_err
        )

    return dados
