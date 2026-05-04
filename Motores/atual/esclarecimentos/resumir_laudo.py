#!/usr/bin/env python3
"""Gera resumo estruturado do laudo pericial via Claude Sonnet."""
import os, sys, json, logging
from pathlib import Path


try:
    from config import ANTHROPIC_API_KEY, MODEL_SONNET, get_logger
    log = get_logger("resumir_laudo")
except ImportError:
    _BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
    _env_path = _BASE_DIR / ".env"
    _env_vars = {}
    if _env_path.exists():
        for line in _env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                _env_vars[k.strip()] = v.strip()
    ANTHROPIC_API_KEY = _env_vars.get("ANTHROPIC_API_KEY", os.environ.get("ANTHROPIC_API_KEY", ""))
    MODEL_SONNET = "claude-sonnet-4-20250514"
    log = logging.getLogger("smartflow.resumir_laudo")

RESUMO_SCHEMA = {
    "conclusao": "string",
    "agentes_encontrados": "list",
    "epis_avaliados": "string",
    "enquadramento_normativo": "list",
    "fundamentacao": "string",
    "grau": "string",
    "periculosidade": "bool",
}

_PROMPT_RESUMO = """Você é um assistente técnico de um perito judicial trabalhista.
Analise o laudo pericial abaixo e gere um resumo estruturado em JSON com os seguintes campos:

- conclusao: conclusão principal do laudo (1-2 frases)
- agentes_encontrados: lista de agentes insalubres ou periculosos identificados
- epis_avaliados: resumo da análise de EPIs fornecidos pela empresa
- enquadramento_normativo: lista de NRs e legislação citadas
- fundamentacao: fundamentação técnica resumida (2-3 frases)
- grau: grau de insalubridade ("minimo", "medio", "maximo") ou null se não aplicável
- periculosidade: true/false se periculosidade foi identificada

Retorne APENAS o JSON, sem markdown, sem explicação.

LAUDO:
{texto_laudo}"""


def _call_sonnet(prompt: str) -> str:
    import anthropic
    import time as _time
    try:
        from utils_llm import call_with_retry
    except ImportError:
        from utils_llm import call_with_retry

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    def _do():
        response = client.messages.create(
            model=MODEL_SONNET,
            max_tokens=2000,
            messages=[{"role": "user", "content": prompt}],
        )
        return response

    _t0 = _time.time()
    response = call_with_retry(_do, max_retries=3, base_delay=1.0)
    _dur = int((_time.time() - _t0) * 1000)

    # Log usage
    try:
        from database.usage_logger import log_usage
        log_usage(
            module="resumir_laudo", model=MODEL_SONNET, provider="anthropic",
            tokens_input=response.usage.input_tokens,
            tokens_output=response.usage.output_tokens,
            duration_ms=_dur,
        )
    except Exception:
        pass

    return response.content[0].text


def gerar_resumo_estruturado(texto_laudo: str) -> dict:
    texto_truncado = texto_laudo[:80000]
    prompt = _PROMPT_RESUMO.format(texto_laudo=texto_truncado)
    resposta = _call_sonnet(prompt)
    resposta = resposta.strip()
    if resposta.startswith("```"):
        resposta = resposta.split("\n", 1)[1]
        resposta = resposta.rsplit("```", 1)[0]
    try:
        resumo = json.loads(resposta)
    except json.JSONDecodeError:
        resumo = {k: None for k in RESUMO_SCHEMA}
        resumo["conclusao"] = resposta[:500]
    return resumo
