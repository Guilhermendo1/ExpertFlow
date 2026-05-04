#!/usr/bin/env python3
"""
ExpertFlow Chat — API de Chat RAG para Peritos.

Assistente AI que responde dúvidas técnicas usando APENAS a base de
conhecimento interna do ExpertFlow (NRs, laudos, CAs, jurisprudência).

Isolamento: dados compartilhados (NRs, CAs) visíveis a todos;
processos e laudos restritos ao perito dono.

Uso standalone:
  python3 chat_api.py --test "O que é insalubridade grau máximo?"
  python3 chat_api.py --test "Quais EPIs para ruído?" --perito "Guilherme"
  python3 chat_api.py --test "Qual o pedido deste processo?" --processo 1001424-29.2025.5.02.0511
"""

import sys
import json
import time
import logging
from pathlib import Path

# Setup paths
_BASE = Path(__file__).resolve().parent.parent

try:
    from config import ANTHROPIC_API_KEY, MODEL_SONNET, get_logger
    log = get_logger("chat")
except ImportError:
    ANTHROPIC_API_KEY = ""
    MODEL_SONNET = "claude-sonnet-4-20250514"
    log = logging.getLogger("smartflow.chat")

from chat.prompts import build_system_prompt


# ============================================================
# RAG CONTEXT RETRIEVAL
# ============================================================

def _search_knowledge(query: str, top_k: int = 5) -> list[dict]:
    """Busca na base de conhecimento compartilhada (NRs, guias, templates)."""
    try:
        from database.supabase_client import buscar_conhecimento
        results = buscar_conhecimento(query, top_k=top_k, threshold=0.25)
        return results or []
    except Exception as e:
        log.warning("Erro ao buscar conhecimento: %s", e)
        return []


def _search_processo_chunks(query: str, processo_id: str, top_k: int = 5) -> list[dict]:
    """Busca chunks do processo/laudo específico (restrito ao perito)."""
    try:
        from indexar_laudo import buscar_chunks_laudo
        chunks = buscar_chunks_laudo(query, processo_id, top_k=top_k)
        return [{"conteudo": c, "tipo": "laudo_chunk"} for c in chunks]
    except Exception as e:
        log.warning("Erro ao buscar chunks do processo: %s", e)
        return []


def _get_processo_data(numero_processo: str, perito_nome: str = None) -> dict:
    """Carrega dados do processo (com verificação de acesso do perito)."""
    try:
        from database.supabase_client import get_processo
        processo = get_processo(numero_processo)
        if not processo:
            return {}

        # Verificação de acesso: se perito especificado, checar se é dele
        if perito_nome:
            perito_resp = processo.get("perito_responsavel", "")
            peritos_list = processo.get("peritos_no_processo", "")
            if perito_nome.lower() not in (perito_resp or "").lower() and \
               perito_nome.lower() not in (peritos_list or "").lower():
                log.warning("Perito %s sem acesso ao processo %s", perito_nome, numero_processo)
                return {}

        return processo
    except Exception as e:
        log.warning("Erro ao buscar processo: %s", e)
        return {}


def _format_knowledge_docs(docs: list[dict]) -> str:
    """Formata documentos da base de conhecimento para o contexto."""
    if not docs:
        return "(nenhum documento relevante encontrado)"
    parts = []
    for i, doc in enumerate(docs, 1):
        titulo = doc.get("titulo", "Documento")
        tipo = doc.get("tipo", "geral")
        conteudo = doc.get("conteudo", "")[:2000]
        sim = doc.get("similarity", 0)
        parts.append(f"[Doc {i}] {titulo} (tipo: {tipo}, relevância: {sim:.0%})\n{conteudo}")
    return "\n\n---\n\n".join(parts)


def _format_processo_data(processo: dict) -> str:
    """Formata dados do processo para o contexto."""
    if not processo:
        return ""
    fields = [
        ("Número", processo.get("numero_processo")),
        ("Reclamante", processo.get("reclamante_nome")),
        ("Reclamada", processo.get("reclamada_nome")),
        ("Cargo", processo.get("cargo")),
        ("Admissão", processo.get("data_admissao")),
        ("Demissão", processo.get("data_demissao")),
        ("Insalubridade", processo.get("insalubridade")),
        ("Periculosidade", processo.get("periculosidade")),
        ("Pedido", processo.get("pedido_ata")),
        ("Vara", processo.get("vara")),
        ("Cidade", processo.get("cidade")),
        ("Status", processo.get("status")),
    ]
    return "\n".join(f"- {k}: {v}" for k, v in fields if v)


def _format_laudo_chunks(chunks: list[dict]) -> str:
    """Formata chunks de laudo para o contexto."""
    if not chunks:
        return ""
    return "\n\n---\n\n".join(
        c.get("conteudo", "")[:1500] for c in chunks
    )


# ============================================================
# CHAT HANDLER
# ============================================================

def build_rag_context(query: str, perito_nome: str = None,
                      numero_processo: str = None) -> dict:
    """Constrói o contexto RAG completo para uma query.

    Returns:
        dict com knowledge_docs, processo_data, laudo_chunks formatados
    """
    # 1. Busca na base compartilhada (NRs, guias, templates)
    knowledge = _search_knowledge(query, top_k=5)
    knowledge_str = _format_knowledge_docs(knowledge)

    # 2. Se tem processo vinculado, buscar dados + chunks
    processo_str = ""
    laudo_str = ""
    processo_numero = ""
    processo_id = None

    if numero_processo:
        processo = _get_processo_data(numero_processo, perito_nome)
        if processo:
            processo_str = _format_processo_data(processo)
            processo_numero = processo.get("numero_processo", numero_processo)
            processo_id = processo.get("id")

            if processo_id:
                chunks = _search_processo_chunks(query, processo_id, top_k=3)
                laudo_str = _format_laudo_chunks(chunks)

    return {
        "knowledge_docs": knowledge_str,
        "processo_data": processo_str,
        "laudo_chunks": laudo_str,
        "processo_numero": processo_numero,
        "sources_count": len(knowledge),
    }


def chat_handler(query: str, perito_nome: str = None,
                 session_messages: list = None,
                 numero_processo: str = None,
                 stream: bool = False):
    """Handler principal do chat.

    Args:
        query: pergunta do perito
        perito_nome: nome do perito (para isolamento)
        session_messages: histórico da sessão atual [{role, content}, ...]
        numero_processo: processo vinculado (opcional)
        stream: se True, retorna generator para streaming

    Returns:
        Se stream=False: dict {response, sources_count, tokens_in, tokens_out, cost_usd}
        Se stream=True: generator que yield chunks de texto
    """
    import anthropic

    t0 = time.time()

    # Build RAG context
    ctx = build_rag_context(query, perito_nome, numero_processo)

    # Build system prompt
    system = build_system_prompt(
        knowledge_docs=ctx["knowledge_docs"],
        processo_data=ctx["processo_data"],
        laudo_chunks=ctx["laudo_chunks"],
        processo_numero=ctx["processo_numero"],
    )

    # Build messages (session history + current query)
    messages = []
    if session_messages:
        # Limitar histórico a últimas 10 mensagens para controlar tokens
        for msg in session_messages[-10:]:
            messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": query})

    # Call Claude Sonnet
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    if stream:
        return _stream_response(client, system, messages, perito_nome, ctx, t0)
    else:
        return _sync_response(client, system, messages, perito_nome, ctx, t0)


def _sync_response(client, system, messages, perito_nome, ctx, t0):
    """Resposta síncrona (para teste/CLI)."""
    try:
        from utils_llm import call_with_retry

        def _call():
            return client.messages.create(
                model=MODEL_SONNET,
                max_tokens=4000,
                system=system,
                messages=messages,
            )

        response = call_with_retry(_call, max_retries=3, base_delay=1.0)
        text = response.content[0].text
        tok_in = response.usage.input_tokens
        tok_out = response.usage.output_tokens
        duration = int((time.time() - t0) * 1000)

        # Log usage
        try:
            from database.usage_logger import log_usage
            log_usage(
                module="chat_assistant", model=MODEL_SONNET, provider="anthropic",
                tokens_input=tok_in, tokens_output=tok_out,
                perito_nome=perito_nome, duration_ms=duration,
            )
        except Exception:
            pass

        # Calculate cost
        cost = (tok_in / 1_000_000 * 3.0) + (tok_out / 1_000_000 * 15.0)

        return {
            "response": text,
            "sources_count": ctx["sources_count"],
            "tokens_in": tok_in,
            "tokens_out": tok_out,
            "cost_usd": round(cost, 6),
            "duration_ms": duration,
        }
    except Exception as e:
        log.error("Erro no chat: %s", e)
        return {
            "response": f"Erro ao processar sua pergunta: {e}",
            "sources_count": 0,
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_usd": 0,
            "duration_ms": 0,
        }


def _stream_response(client, system, messages, perito_nome, ctx, t0):
    """Generator para streaming de resposta."""
    try:
        with client.messages.stream(
            model=MODEL_SONNET,
            max_tokens=4000,
            system=system,
            messages=messages,
        ) as stream:
            full_text = ""
            for text in stream.text_stream:
                full_text += text
                yield text

            # Após streaming completo, logar uso
            response = stream.get_final_message()
            tok_in = response.usage.input_tokens
            tok_out = response.usage.output_tokens
            duration = int((time.time() - t0) * 1000)

            try:
                from database.usage_logger import log_usage
                log_usage(
                    module="chat_assistant", model=MODEL_SONNET, provider="anthropic",
                    tokens_input=tok_in, tokens_output=tok_out,
                    perito_nome=perito_nome, duration_ms=duration,
                )
            except Exception:
                pass

    except Exception as e:
        log.error("Erro no streaming do chat: %s", e)
        yield f"\n\n**Erro**: {e}"


# ============================================================
# CLI PARA TESTE
# ============================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="ExpertFlow Chat — Teste standalone")
    parser.add_argument("--test", type=str, help="Pergunta para testar")
    parser.add_argument("--perito", type=str, default=None, help="Nome do perito")
    parser.add_argument("--processo", type=str, default=None, help="Número do processo")
    parser.add_argument("--stream", action="store_true", help="Usar streaming")
    args = parser.parse_args()

    if not args.test:
        parser.print_help()
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"ExpertFlow Chat — Teste")
    print(f"Pergunta: {args.test}")
    if args.perito:
        print(f"Perito: {args.perito}")
    if args.processo:
        print(f"Processo: {args.processo}")
    print(f"{'='*60}\n")

    if args.stream:
        print("Resposta (streaming):\n")
        for chunk in chat_handler(
            args.test, perito_nome=args.perito,
            numero_processo=args.processo, stream=True
        ):
            print(chunk, end="", flush=True)
        print("\n")
    else:
        result = chat_handler(
            args.test, perito_nome=args.perito,
            numero_processo=args.processo,
        )
        print(f"Resposta:\n{result['response']}\n")
        print(f"Fontes: {result['sources_count']} documentos")
        print(f"Tokens: {result['tokens_in']}in + {result['tokens_out']}out")
        print(f"Custo: ${result['cost_usd']:.4f}")
        print(f"Tempo: {result['duration_ms']}ms")
