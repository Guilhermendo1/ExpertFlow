#!/usr/bin/env python3
"""
SmartFlow — Usage Logger para tracking de tokens e custos.

Registra cada chamada LLM em `usage_logs` e cada execução de pipeline
em `pipeline_runs`. Nunca quebra o pipeline — tudo em try/except.

Uso:
    from database.usage_logger import log_usage, start_pipeline_run, finish_pipeline_run
"""

import sys
import logging
from pathlib import Path
from datetime import datetime


try:
    from config import get_logger
    log = get_logger("usage_logger")
except ImportError:
    log = logging.getLogger("smartflow.usage_logger")

from database.supabase_client import _post, _patch, _get

# ============================================================
# PRICING (USD per 1M tokens)
# ============================================================

_PRICING = {
    "claude-haiku-4-5-20251001":  {"input": 0.80, "output": 4.00},
    "claude-sonnet-4-20250514":   {"input": 3.00, "output": 15.00},
    "claude-opus-4-20250514":     {"input": 15.00, "output": 75.00},
    "gemini-2.0-flash":           {"input": 0.10, "output": 0.40},
}


def _calc_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    """Calcula custo em USD baseado no modelo e tokens."""
    pricing = _PRICING.get(model, {"input": 1.0, "output": 5.0})
    cost = (tokens_in / 1_000_000 * pricing["input"] +
            tokens_out / 1_000_000 * pricing["output"])
    return round(cost, 6)


# ============================================================
# LOG USAGE (cada chamada LLM)
# ============================================================

def log_usage(
    module: str,
    model: str,
    provider: str = "anthropic",
    tokens_input: int = 0,
    tokens_output: int = 0,
    numero_processo: str = None,
    processo_id: str = None,
    perito_nome: str = None,
    campo: str = None,
    pipeline_run_id: str = None,
    duration_ms: int = None,
    success: bool = True,
    error_message: str = None,
):
    """Registra uso de LLM na tabela usage_logs. Nunca levanta exceção."""
    try:
        cost = _calc_cost(model, tokens_input, tokens_output)
        record = {
            "module": module,
            "model": model,
            "provider": provider,
            "tokens_input": tokens_input,
            "tokens_output": tokens_output,
            "cost_usd": cost,
            "success": success,
        }
        if numero_processo:
            record["numero_processo"] = numero_processo
        if processo_id:
            record["processo_id"] = processo_id
        if perito_nome:
            record["perito_nome"] = perito_nome
        if campo:
            record["campo"] = campo
        if pipeline_run_id:
            record["pipeline_run_id"] = pipeline_run_id
        if duration_ms is not None:
            record["duration_ms"] = duration_ms
        if error_message:
            record["error_message"] = error_message

        _post("usage_logs", [record])
        log.debug("Usage logged: %s %s %din+%dout=$%.4f",
                   module, model, tokens_input, tokens_output, cost)
    except Exception as e:
        log.debug("Falha ao logar uso (não-crítico): %s", e)


# ============================================================
# PIPELINE RUNS
# ============================================================

def start_pipeline_run(
    pipeline_type: str = "extraction",
    perito_nome: str = None,
    files: list = None,
    triggered_by: str = "cli",
    cli_args: str = None,
) -> str:
    """Inicia um pipeline run. Retorna run_id ou None."""
    try:
        record = {
            "pipeline_type": pipeline_type,
            "status": "running",
            "files_total": len(files) if files else 0,
            "file_list": files[:50] if files else [],  # limitar para não estourar
            "triggered_by": triggered_by,
        }
        if perito_nome:
            record["perito_nome"] = perito_nome
        if cli_args:
            record["cli_args"] = cli_args

        result = _post("pipeline_runs", [record])
        if result and len(result) > 0:
            run_id = result[0].get("id")
            log.info("Pipeline run iniciado: %s (tipo=%s, files=%d)",
                     run_id[:8] if run_id else "?", pipeline_type, len(files) if files else 0)
            return run_id
    except Exception as e:
        log.debug("Falha ao iniciar pipeline run: %s", e)
    return None


def finish_pipeline_run(
    run_id: str,
    status: str = "completed",
    files_processed: int = 0,
    files_failed: int = 0,
    errors: list = None,
):
    """Finaliza um pipeline run. Nunca levanta exceção."""
    if not run_id:
        return
    try:
        # Buscar totais de tokens/custo dos usage_logs deste run
        usage = _get(f"usage_logs?pipeline_run_id=eq.{run_id}&select=tokens_input,tokens_output,cost_usd")
        total_tokens = sum(u.get("tokens_input", 0) + u.get("tokens_output", 0) for u in (usage or []))
        total_cost = sum(u.get("cost_usd", 0) for u in (usage or []))

        update = {
            "status": status,
            "files_processed": files_processed,
            "files_failed": files_failed,
            "finished_at": datetime.utcnow().isoformat(),
            "total_tokens_used": total_tokens,
            "total_cost_usd": round(total_cost, 6),
        }
        if errors:
            update["errors"] = errors[:20]  # limitar

        _patch(f"pipeline_runs?id=eq.{run_id}", update)
        log.info("Pipeline run %s finalizado: %s (%d processados, %d tokens, $%.4f)",
                 run_id[:8], status, files_processed, total_tokens, total_cost)
    except Exception as e:
        log.debug("Falha ao finalizar pipeline run: %s", e)
