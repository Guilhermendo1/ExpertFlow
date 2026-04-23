#!/usr/bin/env python3
"""
SmartFlow — MCP Server para Supabase.

Dá acesso direto ao Supabase sem precisar do Chrome:
  - Executar SQL arbitrário (DDL + DML)
  - Listar tabelas, colunas, indexes
  - CRUD em qualquer tabela via REST
  - Gerenciar storage buckets
  - Ver configurações do projeto

Registro no Claude Code:
  claude mcp add supabase-smartflow -- python3 /caminho/para/server.py
"""

import os
import json
import urllib.request
import urllib.parse
import ssl
from mcp.server.fastmcp import FastMCP

# ============================================================
# CONFIG
# ============================================================

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_ENV_PATH = os.path.join(_BASE_DIR, "..", "..", "..", ".env")

# Load .env
if os.path.exists(_ENV_PATH):
    with open(_ENV_PATH) as f:
        for line in f:
            if "=" in line and not line.startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
MGMT_TOKEN = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
PROJECT_ID = "hytlrvanfjdwkrbmhrdl"

try:
    import certifi
    _SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL = ssl.create_default_context()

# ============================================================
# HTTP HELPERS
# ============================================================

def _rest_request(path, method="GET", data=None):
    """Request ao Supabase REST API."""
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    headers = {
        "apikey": SERVICE_KEY,
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, context=_SSL, timeout=15) as resp:
        text = resp.read().decode()
        return json.loads(text) if text.strip() else []


def _mgmt_query(sql):
    """Executa SQL via Supabase Management API."""
    url = f"https://api.supabase.com/v1/projects/{PROJECT_ID}/database/query"
    headers = {
        "Authorization": f"Bearer {MGMT_TOKEN}",
        "Content-Type": "application/json",
        "User-Agent": "SmartFlow/1.0",
    }
    body = json.dumps({"query": sql}).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, context=_SSL, timeout=30) as resp:
        text = resp.read().decode()
        return json.loads(text) if text.strip() else []


# ============================================================
# MCP SERVER
# ============================================================

mcp = FastMCP("supabase_smartflow")


# ── SQL ────────────────────────────────────────────────────────

@mcp.tool(
    name="supabase_sql",
    annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}
)
async def supabase_sql(query: str) -> str:
    """Executa SQL arbitrário no Supabase (SELECT, INSERT, CREATE TABLE, ALTER, etc.).

    Args:
        query: SQL statement(s) para executar. Pode ser DDL ou DML.

    Returns:
        Resultado da query em JSON.
    """
    try:
        result = _mgmt_query(query)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO SQL: {e}"


# ── TABELAS ────────────────────────────────────────────────────

@mcp.tool(
    name="supabase_tables",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_tables() -> str:
    """Lista todas as tabelas do schema public com contagem de registros.

    Returns:
        Lista de tabelas com nome e contagem estimada de registros.
    """
    sql = """
    SELECT
        t.tablename as table_name,
        pg_stat_get_live_tuples(c.oid) as row_count
    FROM pg_tables t
    JOIN pg_class c ON c.relname = t.tablename
    WHERE t.schemaname = 'public'
    ORDER BY t.tablename;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_columns",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_columns(table_name: str) -> str:
    """Lista todas as colunas de uma tabela com tipo, nullable e default.

    Args:
        table_name: Nome da tabela (ex: 'processos', 'usage_logs').
    """
    sql = f"""
    SELECT column_name, data_type, is_nullable, column_default, character_maximum_length
    FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = '{table_name}'
    ORDER BY ordinal_position;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_indexes",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_indexes(table_name: str) -> str:
    """Lista indexes de uma tabela.

    Args:
        table_name: Nome da tabela.
    """
    sql = f"""
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = '{table_name}'
    ORDER BY indexname;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


# ── CRUD REST ──────────────────────────────────────────────────

@mcp.tool(
    name="supabase_select",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_select(table: str, select: str = "*", filters: str = "", limit: int = 50) -> str:
    """Busca registros via REST API (PostgREST).

    Args:
        table: Nome da tabela.
        select: Colunas (ex: 'id,nome,email' ou '*').
        filters: Filtros PostgREST (ex: 'status=eq.ativo&nome=ilike.*silva*').
        limit: Máximo de registros.
    """
    try:
        path = f"{table}?select={select}&limit={limit}"
        if filters:
            path += f"&{filters}"
        result = _rest_request(path)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_insert",
    annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}
)
async def supabase_insert(table: str, records: str) -> str:
    """Insere registros via REST API.

    Args:
        table: Nome da tabela.
        records: JSON array de registros (ex: '[{"nome": "João", "email": "j@t.com"}]').
    """
    try:
        data = json.loads(records)
        if not isinstance(data, list):
            data = [data]
        result = _rest_request(table, method="POST", data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_update",
    annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_update(table: str, filters: str, data: str) -> str:
    """Atualiza registros via REST API.

    Args:
        table: Nome da tabela.
        filters: Filtros PostgREST para selecionar registros (ex: 'id=eq.abc-123').
        data: JSON com campos a atualizar (ex: '{"status": "ativo"}').
    """
    try:
        update_data = json.loads(data)
        path = f"{table}?{filters}"
        result = _rest_request(path, method="PATCH", data=update_data)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_delete",
    annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True}
)
async def supabase_delete(table: str, filters: str) -> str:
    """Deleta registros via REST API. REQUER filtros para evitar delete total.

    Args:
        table: Nome da tabela.
        filters: Filtros PostgREST (OBRIGATÓRIO, ex: 'id=eq.abc-123').
    """
    if not filters:
        return "ERRO: Filtros obrigatórios para DELETE. Use 'id=eq.XXX' ou similar."
    try:
        result = _rest_request(f"{table}?{filters}", method="DELETE")
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


# ── RPC ────────────────────────────────────────────────────────

@mcp.tool(
    name="supabase_rpc",
    annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}
)
async def supabase_rpc(function_name: str, params: str = "{}") -> str:
    """Chama uma RPC function do Supabase.

    Args:
        function_name: Nome da função (ex: 'match_documents').
        params: JSON com parâmetros (ex: '{"match_count": 5}').
    """
    try:
        data = json.loads(params)
        result = _rest_request(f"rpc/{function_name}", method="POST", data=data)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


# ── STORAGE ────────────────────────────────────────────────────

@mcp.tool(
    name="supabase_storage_list",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_storage_list(bucket: str = "", path: str = "") -> str:
    """Lista buckets ou arquivos de um bucket.

    Args:
        bucket: Nome do bucket (vazio = listar todos os buckets).
        path: Caminho dentro do bucket (ex: 'laudos/2025').
    """
    try:
        if not bucket:
            url = f"{SUPABASE_URL}/storage/v1/bucket"
            req = urllib.request.Request(url, headers={
                "apikey": SERVICE_KEY,
                "Authorization": f"Bearer {SERVICE_KEY}",
            })
            with urllib.request.urlopen(req, context=_SSL, timeout=10) as resp:
                return json.dumps(json.loads(resp.read().decode()), indent=2)
        else:
            url = f"{SUPABASE_URL}/storage/v1/object/list/{bucket}"
            body = json.dumps({"prefix": path, "limit": 100}).encode()
            req = urllib.request.Request(url, data=body, headers={
                "apikey": SERVICE_KEY,
                "Authorization": f"Bearer {SERVICE_KEY}",
                "Content-Type": "application/json",
            }, method="POST")
            with urllib.request.urlopen(req, context=_SSL, timeout=10) as resp:
                return json.dumps(json.loads(resp.read().decode()), indent=2)
    except Exception as e:
        return f"ERRO: {e}"


# ── CONFIG & STATS ─────────────────────────────────────────────

@mcp.tool(
    name="supabase_stats",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_stats() -> str:
    """Retorna estatísticas do banco: tamanho, tabelas, conexões ativas."""
    sql = """
    SELECT
        pg_database_size(current_database()) as db_size_bytes,
        pg_size_pretty(pg_database_size(current_database())) as db_size,
        (SELECT count(*) FROM pg_stat_activity WHERE state = 'active') as active_connections,
        (SELECT count(*) FROM pg_tables WHERE schemaname = 'public') as table_count,
        (SELECT count(*) FROM pg_proc WHERE pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = 'public')) as function_count;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_rls_status",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_rls_status() -> str:
    """Mostra status de RLS (Row Level Security) em todas as tabelas."""
    sql = """
    SELECT
        t.tablename,
        c.relrowsecurity as rls_enabled,
        count(p.polname) as policy_count
    FROM pg_tables t
    JOIN pg_class c ON c.relname = t.tablename
    LEFT JOIN pg_policy p ON p.polrelid = c.oid
    WHERE t.schemaname = 'public'
    GROUP BY t.tablename, c.relrowsecurity
    ORDER BY t.tablename;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


@mcp.tool(
    name="supabase_functions",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
)
async def supabase_functions() -> str:
    """Lista RPC functions disponíveis no schema public."""
    sql = """
    SELECT
        p.proname as function_name,
        pg_get_function_arguments(p.oid) as arguments,
        pg_get_function_result(p.oid) as return_type
    FROM pg_proc p
    JOIN pg_namespace n ON p.pronamespace = n.oid
    WHERE n.nspname = 'public'
    ORDER BY p.proname;
    """
    try:
        result = _mgmt_query(sql)
        return json.dumps(result, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"ERRO: {e}"


# ============================================================
# ENTRYPOINT
# ============================================================

if __name__ == "__main__":
    mcp.run(transport="stdio")
