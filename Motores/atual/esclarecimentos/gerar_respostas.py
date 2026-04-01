#!/usr/bin/env python3
"""Gera respostas sugeridas para esclarecimentos usando RAG + Claude Sonnet."""
import os, sys, json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "database"))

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
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=MODEL_SONNET,
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}],
    )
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
    import supabase_client as sb
    resultados = []
    for p in perguntas:
        chunks = chunks_fn(p["pergunta"]) if chunks_fn else []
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
