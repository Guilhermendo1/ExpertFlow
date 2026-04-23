"""SmartFlow — supabase_client.py (stub de compatibilidade).

DEPRECATED em favor de `database.supabase.*`. Mantido por compat.

O código real foi movido para o subpacote `database/supabase/` em 2026-04-08,
dividido por domínio (1.326 linhas → 17 arquivos de ~30-200 linhas cada).

Código novo deve importar direto do subpacote:

    from database.supabase.processos import upsert_processo
    from database.supabase.honorarios import upsert_honorario
    from database.supabase._http import _get, _patch

Código legado continua funcionando via re-export:

    from database.supabase_client import upsert_processo, upsert_honorario
"""
# Re-exporta tudo do subpacote para preservar compatibilidade
from database.supabase import *  # noqa: F401, F403
from database.supabase import (  # noqa: F401 — explícito para linters
    _request, _get, _post, _patch, _upsert, _delete, _insert_batch,
    log, SUPABASE_URL, SUPABASE_KEY, HTTP_TIMEOUT, HTTP_MAX_RETRIES, _SSL_CTX,
)
