#!/usr/bin/env python3
"""Gera respostas sugeridas para esclarecimentos usando RAG + Claude Sonnet."""
import os, sys, json, logging
from pathlib import Path


try:
    from config import ANTHROPIC_API_KEY, MODEL_SONNET, get_logger
    log = get_logger("gerar_respostas")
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
    log = logging.getLogger("smartflow.gerar_respostas")

_PROMPT_RESPOSTA = """Você é assistente de um perito judicial trabalhista.

O perito elaborou um laudo pericial e as partes fizeram perguntas de esclarecimento.
Com base no RESUMO DO LAUDO e nos TRECHOS RELEVANTES abaixo, sugira uma resposta técnica
para a pergunta de esclarecimento.

A resposta deve:
- Ser técnica e fundamentada no laudo
- Referenciar trechos específicos do laudo quando possível
- Ser objetiva e direta (2-4 parágrafos)
- Manter tom formal de perito judicial

RESUMO DO LAUDO:
{resumo}

TRECHOS RELEVANTES DO LAUDO:
{chunks}

PERGUNTA ({parte}):
{pergunta}

RESPOSTA SUGERIDA:"""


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
            module="gerar_respostas", model=MODEL_SONNET, provider="anthropic",
            tokens_input=response.usage.input_tokens,
            tokens_output=response.usage.output_tokens,
            duration_ms=_dur,
        )
    except Exception:
        pass

    return response.content[0].text


def gerar_resposta(pergunta: str, parte: str, resumo: dict,
                   chunks_relevantes: list[str] = None) -> str:
    resumo_str = json.dumps(resumo, ensure_ascii=False, indent=2)
    chunks_str = "\n---\n".join(chunks_relevantes or ["(sem trechos específicos)"])
    prompt = _PROMPT_RESPOSTA.format(
        resumo=resumo_str, chunks=chunks_str, parte=parte, pergunta=pergunta,
    )
    return _call_sonnet(prompt)


def processar_esclarecimentos(processo_id: str, perguntas: list[dict],
                               resumo: dict, chunks_fn=None) -> list[dict]:
    from database import supabase_client as sb

    # Se não foi passada função de chunks, usar busca RAG automaticamente
    if chunks_fn is None:
        try:
            from indexar_laudo import buscar_chunks_laudo
            chunks_fn = lambda q: buscar_chunks_laudo(q, processo_id, top_k=5)
            log.info("Usando RAG chunks para esclarecimentos (processo %s)", processo_id[:8])
        except Exception as e:
            log.warning("RAG não disponível, sem chunks: %s", e)
            chunks_fn = lambda q: []

    resultados = []
    for p in perguntas:
        chunks = chunks_fn(p["pergunta"])
        resposta = gerar_resposta(
            pergunta=p["pergunta"], parte=p["parte"],
            resumo=resumo, chunks_relevantes=chunks,
        )
        sb.inserir_esclarecimento(
            processo_id=processo_id, parte=p["parte"], pergunta=p["pergunta"],
        )
        escs = sb.get_esclarecimentos(processo_id)
        if escs:
            sb.atualizar_resposta(escs[-1]["id"], resposta_sugerida=resposta)
        resultados.append({
            "pergunta": p["pergunta"], "parte": p["parte"], "resposta_sugerida": resposta,
        })
    return resultados
