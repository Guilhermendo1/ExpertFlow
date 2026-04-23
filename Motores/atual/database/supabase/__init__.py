"""SmartFlow — Cliente Supabase dividido por domínio.

Refatorado em 2026-04-08 do monolítico `supabase_client.py` (1.326 linhas).
O arquivo original continua funcionando via re-export.

Imports diretos preferidos em código novo:
    from database.supabase.processos import upsert_processo
    from database.supabase.honorarios import upsert_honorario

Imports legados (ainda funcionam):
    from database.supabase_client import upsert_processo, upsert_honorario

Estrutura:
    _http.py           HTTP helpers + config (base, zero dependências internas)
    processos.py       CRUD de processos
    empresas.py        CRUD de empresas + vínculos
    peritos.py         CRUD de peritos + vínculos
    pericias.py        CRUD de perícias e acompanhantes
    quesitos.py        CRUD de quesitos
    epis.py            CRUD de EPIs
    agentes.py         CRUD de agentes (insalubridade/periculosidade)
    laudos.py          CRUD de laudos
    honorarios.py      CRUD de honorários + registrar_pagamento
    reclamantes.py     CRUD de reclamantes
    advogados.py       CRUD de advogados + vínculos
    assistentes.py     CRUD de assistentes técnicos + vínculos
    busca_semantica.py Busca vetorial (pgvector + embeddings)
    storage.py         Supabase Storage (upload/download)
    esclarecimentos.py CRUD de esclarecimentos
    trt_profile.py     Perfis de extração por TRT
    corrections.py     Aprendizado contínuo (correções + examples)
"""

# HTTP helpers (low-level) + config
from ._http import (
    _request, _get, _post, _patch, _upsert, _delete, _insert_batch,
    log, SUPABASE_URL, SUPABASE_KEY, HTTP_TIMEOUT, HTTP_MAX_RETRIES, _SSL_CTX,
)

# Processos
from .processos import (
    get_processo, get_processo_id, upsert_processo, get_all_processos,
)

# Empresas
from .empresas import (
    upsert_empresa, upsert_processo_empresas, upsert_reclamadas,
)

# Peritos
from .peritos import (
    get_perito, get_or_create_perito, upsert_processo_peritos,
)

# Perícias + acompanhantes
from .pericias import (
    upsert_pericia, upsert_acompanhantes,
)

# Quesitos
from .quesitos import upsert_quesitos

# EPIs
from .epis import upsert_epis

# Agentes
from .agentes import upsert_agentes

# Laudos
from .laudos import registrar_laudo, atualizar_laudo

# Honorários
from .honorarios import (
    get_honorario, upsert_honorario, registrar_pagamento,
)

# Reclamantes
from .reclamantes import (
    upsert_reclamante, vincular_reclamante_processo,
)

# Advogados
from .advogados import (
    upsert_advogado, vincular_advogado_processo,
)

# Assistentes técnicos
from .assistentes import (
    upsert_assistente_tecnico, vincular_assistente_processo,
)

# Busca semântica
from .busca_semantica import (
    buscar_conhecimento, buscar_processos_similares,
)

# Storage
from .storage import (
    storage_upload, storage_download, storage_list, storage_get_url,
)

# Esclarecimentos
from .esclarecimentos import (
    get_esclarecimentos, inserir_esclarecimento, atualizar_resposta,
)

# TRT profiles
from .trt_profile import (
    get_trt_profile, upsert_trt_profile,
)

# Correções / aprendizado contínuo
from .corrections import (
    save_extraction_correction, get_corrections, mark_correction_applied,
    get_examples_for_campo, mark_as_example, get_all_corrections_for_processo,
)

__all__ = [
    # HTTP
    "_request", "_get", "_post", "_patch", "_upsert", "_delete", "_insert_batch",
    "log", "SUPABASE_URL", "SUPABASE_KEY", "HTTP_TIMEOUT", "HTTP_MAX_RETRIES", "_SSL_CTX",
    # Processos
    "get_processo", "get_processo_id", "upsert_processo", "get_all_processos",
    # Empresas
    "upsert_empresa", "upsert_processo_empresas", "upsert_reclamadas",
    # Peritos
    "get_perito", "get_or_create_perito", "upsert_processo_peritos",
    # Perícias
    "upsert_pericia", "upsert_acompanhantes",
    # Quesitos
    "upsert_quesitos",
    # EPIs
    "upsert_epis",
    # Agentes
    "upsert_agentes",
    # Laudos
    "registrar_laudo", "atualizar_laudo",
    # Honorários
    "get_honorario", "upsert_honorario", "registrar_pagamento",
    # Reclamantes
    "upsert_reclamante", "vincular_reclamante_processo",
    # Advogados
    "upsert_advogado", "vincular_advogado_processo",
    # Assistentes
    "upsert_assistente_tecnico", "vincular_assistente_processo",
    # Busca
    "buscar_conhecimento", "buscar_processos_similares",
    # Storage
    "storage_upload", "storage_download", "storage_list", "storage_get_url",
    # Esclarecimentos
    "get_esclarecimentos", "inserir_esclarecimento", "atualizar_resposta",
    # TRT
    "get_trt_profile", "upsert_trt_profile",
    # Corrections
    "save_extraction_correction", "get_corrections", "mark_correction_applied",
    "get_examples_for_campo", "mark_as_example", "get_all_corrections_for_processo",
]
