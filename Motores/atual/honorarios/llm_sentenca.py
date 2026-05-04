#!/usr/bin/env python3
"""LLM fallback para extração de dados de sentença quando regex falha.

Usa Haiku (rápido, barato) com prompt específico para honorários periciais.
Custo típico: ~$0.002 por chamada (1.5k in + 50 out).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

# Pacote `smartflow` instalado em editable mode (pip install -e .)
_BASE = Path(__file__).resolve().parent.parent

try:
    from config import ANTHROPIC_API_KEY, MODEL_HAIKU, get_logger
    log = get_logger("honorarios_llm")
except ImportError:
    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
    MODEL_HAIKU = "claude-haiku-4-5-20251001"
    log = logging.getLogger("smartflow.honorarios_llm")


_PROMPT = """Você é um assistente especializado em processos trabalhistas brasileiros.

Extraia APENAS os dados abaixo do texto da sentença fornecida. Se algum dado não estiver presente, use null.

Dados a extrair:
1. **valor_arbitrado**: valor em reais dos HONORÁRIOS PERICIAIS (do perito). Retorne apenas o número (ex: 806.00, 3000.00). Ignore honorários advocatícios, custas processuais e outros valores.
2. **pagador**: quem arca com o pagamento dos honorários periciais. Use EXATAMENTE uma das opções:
   - "uniao" (quando a União paga via RPV, art. 790-B CLT, justiça gratuita sem crédito)
   - "reclamada" (quando a empresa é condenada)
   - "reclamante" (quando o autor é condenado ao pagamento)
3. **resultado_pericia**: resultado quanto aos pedidos de insalubridade/periculosidade. Use EXATAMENTE uma das opções:
   - "deferido" (pedido procedente — reconhecido adicional de insalubridade OU periculosidade)
   - "indeferido" (pedidos improcedentes quanto à perícia)
   - "parcial" (um agente deferido e outro indeferido, ou parcialmente procedente)
   - "acordo" (processo extinto por ACORDO entre as partes, cumprimento de acordo, conciliação homologada, ou extinção sem julgamento de mérito por acordo)

Regras CRÍTICAS:
- Analise APENAS o DISPOSITIVO da sentença (parte após "Ante o exposto", "Posto isso", "III - DISPOSITIVO")
- Ignore o relatório, fundamentação, e citações de jurisprudência
- Se a sentença diz "julgo parcialmente procedente" sem detalhar insalubridade/periculosidade, considere "parcial"
- Para honorários, se a sentença diz "honorários periciais a cargo da reclamada" sem valor, retorne pagador="reclamada" e valor=null
- Se for sentença de ACORDO/EXTINÇÃO ("declaro extinta", "cumprimento integral do acordo", "homologação de acordo"): resultado_pericia="acordo", pagador="reclamada" (padrão em acordos), e valor=null se não explícito. Se houver menção a "libere-se à perita o depósito" mas sem valor, mantenha valor=null.
- Retorne APENAS JSON válido, sem explicações

Texto da sentença:
{sentenca}

JSON:"""


def extrair_via_llm(texto_sentenca: str) -> dict | None:
    """Chama Haiku para extrair valor/pagador/resultado da sentença.

    Returns:
        dict com valor_arbitrado/pagador/resultado_pericia, ou None se falhar
    """
    if not ANTHROPIC_API_KEY:
        log.debug("ANTHROPIC_API_KEY não configurada — LLM fallback desabilitado")
        return None

    if not texto_sentenca or len(texto_sentenca) < 50:
        return None

    # Limita tamanho do texto (Haiku context + custo)
    if len(texto_sentenca) > 8000:
        # Prioriza fim do texto (onde fica o dispositivo)
        texto_sentenca = "[...texto anterior omitido...]\n\n" + texto_sentenca[-8000:]

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

        prompt = _PROMPT.format(sentenca=texto_sentenca)

        resp = client.messages.create(
            model=MODEL_HAIKU,
            max_tokens=200,
            messages=[{"role": "user", "content": prompt}],
        )

        text = resp.content[0].text.strip()
        # Limpar markdown se presente
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        # Pegar só o JSON
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end < 0:
            return None
        data = json.loads(text[start:end + 1])

        # Validar campos
        result: dict = {}
        valor = data.get("valor_arbitrado")
        if valor is not None:
            try:
                result["valor_arbitrado"] = float(valor)
            except (ValueError, TypeError):
                pass

        pagador = data.get("pagador")
        if pagador in ("uniao", "reclamada", "reclamante"):
            result["pagador"] = pagador

        resultado = data.get("resultado_pericia")
        if resultado in ("deferido", "indeferido", "parcial", "acordo"):
            result["resultado_pericia"] = resultado

        # Log usage (não-fatal se usage_logger indisponível)
        try:
            from database.usage_logger import log_usage
            log_usage(
                module="honorarios_llm",
                model=MODEL_HAIKU,
                provider="anthropic",
                tokens_input=resp.usage.input_tokens,
                tokens_output=resp.usage.output_tokens,
                campo="sentenca",
                success=True,
            )
        except Exception as _usage_err:
            log.debug("usage_logger indisponível: %s", _usage_err)

        return result if result else None

    except Exception as e:
        log.warning("LLM fallback falhou: %s", e)
        return None
