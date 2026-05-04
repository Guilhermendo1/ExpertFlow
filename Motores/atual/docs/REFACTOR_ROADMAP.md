# SmartFlow — Refactor Roadmap (Fase 3 da auditoria 2026-04-08)

Plano formal para as 3 refatorações estruturais deferidas da auditoria de infraestrutura.
Cada item deve ser tratado como um sprint dedicado, com branch própria e validação manual/automática completa.

**Pré-requisito sugerido**: implementar suite mínima de testes (item #7 da auditoria, rejeitado) antes de começar os items #2 e #12. Sem testes, cada refactor é um salto de fé.

## Status atual (2026-04-08, sessão de refactor)

| Item | Status | Notas |
|---|---|---|
| #3 pyproject.toml | ✅ **COMPLETO** | 85 → 0 sys.path, 36 módulos importam de qualquer CWD |
| #12 splitar supabase_client | ✅ **COMPLETO** | 1.326 → 23 linhas (stub), 17 módulos por domínio |
| #2 refatorar extract_final | ⏸ Pendente | Habilitado pelos #3 e #12 concluídos |

---

## ✅ Item #3 — `pyproject.toml` + `pip install -e .` (CONCLUÍDO)

Executado em 2026-04-08. Resultado:

- **`pyproject.toml`** criado em `Motores/atual/`
- **`setup.py`** shim criado (compat com pip < 22)
- **`__init__.py`** adicionado em `checklist/` e `laudo/`
- **`pip install -e .`** funcional após upgrade pip 21 → 26
- **85 → 0 `sys.path.insert`** (100% redução)
- **36/36 módulos** importam de qualquer CWD
- **0 regressão**: DB acessível, derive_fase funcional, todos os imports OK

Arquivos modificados (~30): bench scripts, CLIs, supabase_client, fases, extract_final, gerar_pre_laudo_v7, writeback_checklist, esclarecimentos, learning_loop, base_matcher, extract_llm, router, pipeline, capa_extractor, trt/*, etc.

---

## ✅ Item #12 — Splitar `supabase_client.py` (CONCLUÍDO)

Executado em 2026-04-08 na mesma sessão do #3. Resultado:

- **`database/supabase/`** subpacote criado com 17 módulos por domínio
- **`supabase_client.py`** agora é stub de 23 linhas (`from database.supabase import *`)
- **1.326 linhas → 17 arquivos** de 14-238 linhas cada
- **42 símbolos** re-exportados via `__init__.py` com `__all__`
- **Compat 100%**: `from database.supabase_client import X` ainda funciona para todos os 42 símbolos (legacy **is** new — mesmo objeto)
- **Zero regressão**: 31/31 módulos importam OK, DB acessível (859 processos)

### Módulos criados

| Arquivo | Linhas | Conteúdo |
|---|---:|---|
| `_http.py` | 125 | `_request`, `_get`, `_post`, `_patch`, `_upsert`, `_delete`, `_insert_batch`, config |
| `processos.py` | 238 | `get_processo`, `get_processo_id`, `upsert_processo`, `get_all_processos` |
| `busca_semantica.py` | 153 | `buscar_conhecimento`, `buscar_processos_similares` + fallback |
| `storage.py` | 126 | `storage_upload`, `storage_download`, `storage_list`, `storage_get_url` |
| `empresas.py` | 89 | `upsert_empresa`, `upsert_processo_empresas`, `upsert_reclamadas` (dep) |
| `advogados.py` | 77 | `upsert_advogado`, `vincular_advogado_processo` |
| `peritos.py` | 75 | `get_perito`, `get_or_create_perito`, `upsert_processo_peritos` |
| `corrections.py` | 68 | Aprendizado contínuo (6 funções) |
| `laudos.py` | 51 | `registrar_laudo`, `atualizar_laudo` |
| `honorarios.py` | 50 | `get_honorario`, `upsert_honorario`, `registrar_pagamento` |
| `pericias.py` | 48 | `upsert_pericia`, `upsert_acompanhantes` |
| `assistentes.py` | 41 | `upsert_assistente_tecnico`, `vincular_assistente_processo` |
| `agentes.py` | 39 | `upsert_agentes` |
| `trt_profile.py` | 37 | `get_trt_profile`, `upsert_trt_profile` |
| `epis.py` | 35 | `upsert_epis` |
| `esclarecimentos.py` | 34 | `get_esclarecimentos`, `inserir_esclarecimento`, `atualizar_resposta` |
| `reclamantes.py` | 23 | `upsert_reclamante`, `vincular_reclamante_processo` |
| `quesitos.py` | 14 | `upsert_quesitos` |
| `__init__.py` | 157 | Re-exports + `__all__` |

**Nenhum arquivo > 240 linhas** (o maior é `processos.py` pelo `get_processo` com JOINs embutidos).

---

## 🔧 Item #3 — `pyproject.toml` + `pip install -e .` (PLANO ORIGINAL)

### Objetivo
Eliminar os **85 `sys.path.insert`** espalhados em 30+ arquivos, usando pacote Python instalável localmente (editable install).

### Estado atual
```python
# Padrão repetido em quase todo arquivo
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "database"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# ... mais 3-7 inserções dependendo do arquivo
from supabase_client import _get
from fases import derive_fase
```

**Problemas**:
- Frágil: quebra quando arquivo é movido
- Dificulta testes (imports dependem de ordem específica)
- `extract_llm.py` tem 7 inserções sequenciais
- Causa `ImportError` silenciosos em cenários onde o CWD é diferente

### Estado desejado
```toml
# pyproject.toml (novo)
[project]
name = "smartflow"
version = "0.1.0"
requires-python = ">=3.9"
dependencies = [
    "pdfplumber",
    "pypdfium2",
    "python-dotenv",
    "anthropic",
    "python-docx",
    "openpyxl",
    "sentence-transformers",
    "numpy",
    "psycopg2-binary",
    "python-dateutil",
    "certifi",
]

[tool.setuptools.packages.find]
where = ["."]
include = ["database*", "extrator*", "honorarios*", "laudo*", "esclarecimentos*", "checklist*"]
```

```python
# Qualquer arquivo (depois)
from smartflow.database.supabase_client import _get
from smartflow.database.fases import derive_fase
# OU mantendo nomes atuais via namespace packages:
from database.supabase_client import _get
from database.fases import derive_fase
```

### Plano de execução

1. **Criar `pyproject.toml`** na raiz `Motores/atual/` listando todos os módulos top-level
2. **Adicionar `__init__.py`** em cada pasta que ainda não tem (database já tem)
3. **Rodar `pip install -e .`** (requer venv ou --break-system-packages)
4. **Remover `sys.path.insert`** gradualmente, arquivo por arquivo:
   - Começar pelos leaf (bench scripts, CLIs)
   - Depois os módulos importáveis
   - Por último, os "hubs" (extract_final.py, supabase_client.py)
5. **Testar cada módulo** após remoção — import simples, depois execução real
6. **Validar que CLIs funcionam** com CWD diferentes:
   ```bash
   cd /tmp && python -m extrator.extract_final --file 1000023
   cd /tmp && python -m honorarios.pipeline_honorarios --list-aguardando
   ```

### Riscos
- **Alto**: imports circulares latentes podem aparecer quando ordem muda
- **Médio**: scripts de terceiros (hooks, crons) podem quebrar se dependem do CWD atual
- **Baixo**: necessidade de `pip install -e .` em cada ambiente (dev, CI, prod)

### Critério de sucesso
- `grep -rc "sys.path.insert" --include="*.py" | awk -F: '{sum+=$2} END {print sum}'` retorna `0`
- Todos os bench/CLI scripts funcionam com `cd /tmp && python -m ...`
- Zero regressão nos 14 arquivos testados no sanity check atual

### Rollback
Simples: reverter o pyproject.toml e restaurar os `sys.path.insert`. Branch dedicada permite revert limpo.

### Estimativa
**4-6 horas** (mudança mecânica repetitiva + testes manuais)

---

## 🔧 Item #12 — Splitar `supabase_client.py` (1.326 linhas)

### Objetivo
Dividir o mega-arquivo em módulos por domínio, reduzindo cada arquivo a ~200-400 linhas.

### Estado atual
`database/supabase_client.py` tem 1.326 linhas misturando:
- HTTP helpers (`_get`, `_post`, `_patch`)
- CRUD de `processos`, `empresas`, `peritos`, `quesitos`, `agentes`, `epis`
- CRUD de `honorarios`, `laudos`, `esclarecimentos`
- CRUD de `advogados`, `assistentes_tecnicos`, `reclamantes`
- Busca semântica (embeddings, pgvector)
- Funções utilitárias (`get_processo_id`, `normalize_name`, etc.)

### Estado desejado
```
database/
├── supabase/
│   ├── __init__.py          # Re-exporta tudo (mantém compat)
│   ├── _http.py             # _get, _post, _patch, _put, _delete, _upsert
│   ├── processos.py         # get_processo, upsert_processo, get_all_processos
│   ├── empresas.py          # upsert_empresa, upsert_processo_empresas
│   ├── peritos.py           # get_or_create_perito, upsert_processo_peritos
│   ├── honorarios.py        # upsert_honorario, registrar_pagamento
│   ├── laudos.py            # registrar_laudo
│   ├── quesitos.py          # upsert_quesitos
│   ├── esclarecimentos.py   # get_esclarecimentos, inserir_esclarecimento
│   ├── epis.py              # upsert_epis
│   ├── agentes.py           # upsert_agentes
│   ├── advogados.py         # upsert_advogado, vincular_advogado_processo
│   ├── assistentes.py       # upsert_assistente_tecnico
│   ├── reclamantes.py       # upsert_reclamante
│   └── semantico.py         # busca_semantica, buscar_conhecimento
└── supabase_client.py       # Deprecated, só re-exporta de supabase/ (compat)
```

### Plano de execução

1. **Criar pasta `database/supabase/`** com `__init__.py` vazio
2. **Mover funções por domínio** em ordem (começar pelas mais isoladas):
   - `_http.py` (sem dependências internas)
   - `processos.py` (depende de `_http`)
   - `empresas.py`, `peritos.py`, `reclamantes.py` (depende de `_http`)
   - `quesitos.py`, `agentes.py`, `epis.py`
   - `honorarios.py`, `laudos.py` (depende de `processos`)
   - `esclarecimentos.py`
   - `advogados.py`, `assistentes.py`
   - `semantico.py` (depende de sentence-transformers)
3. **`database/supabase/__init__.py`** re-exporta tudo para manter `from supabase_client import X` funcionando:
   ```python
   from ._http import _get, _post, _patch, _put, _delete, _upsert
   from .processos import get_processo, upsert_processo, get_all_processos, get_processo_id
   from .honorarios import upsert_honorario, registrar_pagamento
   # ... etc
   ```
4. **Renomear `supabase_client.py`** para ser um alias:
   ```python
   # database/supabase_client.py
   """DEPRECATED: Use database.supabase.* instead. Mantido por compat."""
   from database.supabase import *  # noqa: F401, F403
   ```
5. **Atualizar imports gradualmente** (opcional):
   ```python
   # Antes
   from supabase_client import _get, upsert_processo

   # Depois (novo padrão)
   from database.supabase.processos import upsert_processo
   from database.supabase._http import _get
   ```
6. **Testar cada módulo** com smoke test (importar + chamar função simples)

### Riscos
- **Alto**: ordem de imports entre submódulos — circular imports
- **Médio**: funções que dependem de variáveis globais (`SUPABASE_URL`, `SSL_CTX`) precisam de `from ._config import *`
- **Baixo**: caller code só precisa funcionar se `supabase_client.py` re-exporta corretamente

### Critério de sucesso
- Nenhum arquivo em `database/supabase/` > 400 linhas
- Todos os testes/imports existentes continuam funcionando
- `from supabase_client import X` ainda funciona para qualquer X que existia antes

### Rollback
Deletar pasta `database/supabase/` e restaurar `supabase_client.py` original. Branch dedicada.

### Estimativa
**6-8 horas** (refatoração cuidadosa + teste de cada submódulo)

---

## 🔧 Item #2 — Refatorar `extract_final.py` (4.519 linhas)

### Objetivo
Dividir o mega-pipeline em módulos temáticos, reduzindo o arquivo principal a ~500-800 linhas (apenas a orquestração).

### Estado atual
`extrator/extract_final.py` tem **4.519 linhas** com:
- ~22 funções `extract_*` (cover, peticao, ata, ppp, reclamante, empresa, cnpj, emails, quesitos, etc.)
- Pipeline principal (`main()`, `process_file()`)
- Multiprocessing orchestration
- Merge/deduplication logic
- Validation (`validate_result`)
- Helper functions (normalization, text cleanup)
- Base matcher integration
- EPI vision integration
- Honorarios integration (recentemente refatorada)

### Estado desejado
```
extrator/
├── extract_final.py           ~500 linhas — orquestração + main()
├── extractors/
│   ├── __init__.py
│   ├── capa.py                extract_cover, extract_cover_peritos
│   ├── peticao.py             extract cargos, datas, endereço
│   ├── ata.py                 extract_ata, extract_intimacao, extract_despacho
│   ├── ppp.py                 extract_ppp_data, extract_cnae_code
│   ├── empresa.py             extract_cnpj, extract_ramo_atividade
│   ├── contatos.py            extract_emails, extract_telefones, extract_email_reclamante
│   ├── pessoas.py             extract_advogados, extract_assistentes_tecnicos, extract_peritos_nomeados
│   ├── quesitos.py            extract_quesitos + wrapper para quesitos_v2
│   └── agentes.py             extract_agents (insalubridade/periculosidade)
├── validators.py              validate_result + checks específicos
├── pipeline.py                orchestrate (process_file, merge, deduplicate)
└── io_utils.py                read_txt, normalize_pdf, etc.
```

### Plano de execução

1. **Criar estrutura** de pastas (`extractors/`) com `__init__.py`
2. **Identificar boundaries limpos** — funções que não compartilham estado interno
3. **Mover um extrator por vez**:
   - `capa.py` — 2-3 funções, poucas dependências
   - `ata.py` — médio
   - `ppp.py` — depende de OCR possível
   - ...
4. **Para cada mover**:
   - Copiar função para novo arquivo
   - Testar import
   - Substituir call em `extract_final.py` por import
   - Remover função do original
   - Rodar 1 processo teste
5. **Extrair `pipeline.py`** com orquestração (Pool, main loop)
6. **Extrair `validators.py`** com `validate_result`
7. **`extract_final.py` final** deve ter apenas:
   ```python
   import argparse
   from .pipeline import run_extraction
   from .extractors import (capa, ata, ppp, empresa, ...)

   def main():
       args = _parse_args()
       run_extraction(args)
   ```

### Riscos
- **CRÍTICO**: funções interdependentes (ex: `extract_empresas` usa output de `extract_cover`) — pode quebrar dados
- **Alto**: globals compartilhados (`_PERITO_GLOBAL`, `_INCREMENTAL_GLOBAL`) precisam virar parameters ou state object
- **Alto**: multiprocessing com funções importadas exige `if __name__ == '__main__'` correto
- **Médio**: base_matcher e outros hooks externos podem depender de paths relativos

### Critério de sucesso
- `extract_final.py` < 800 linhas
- Rodar `python extract_final.py --file 1000023-34` produz **exatamente** o mesmo JSON que hoje (diff zero)
- Testar com 9 processos de referência (os com sentença) e comparar byte-a-byte
- Multiprocessing continua funcionando (Pool workers)

### Rollback
Reverter branch inteira. Este é o refactor mais arriscado — vale fazer em worktree isolada:
```bash
git worktree add ../smartflow-refactor-extract refactor/extract-split
```

### Estimativa
**12-16 horas** (é o maior refactor, precisa de muita validação)

### Validação sugerida antes de merge
1. Rodar extrator nos 9 PDFs com sentença (já temos os outputs esperados)
2. Comparar results.json gerado — deve ser byte-a-byte igual
3. Rodar selfhealing e verificar 0 divergências novas
4. Rodar o backfill de fases e verificar 0 mudanças

---

## 📋 Ordem de execução recomendada

1. **Primeiro**: #3 (pyproject.toml) — **baixo risco**, habilita os próximos
2. **Segundo**: #12 (splitar supabase_client) — **médio risco**, isolado em `database/`
3. **Terceiro**: #2 (refatorar extract_final) — **alto risco**, fazer por último com #3 e #12 já estáveis

**Tempo total estimado**: 22-30 horas de trabalho dedicado.

## 🧪 Pré-requisito: testes mínimos

Recomenda-se FORTEMENTE criar estes testes **antes** de começar:

```
tests/
├── test_fases.py              derive_fase (já temos 14 casos)
├── test_extrair_sentenca.py   extrair_sentenca (9 PDFs de referência)
├── test_supabase_helpers.py   _get, _patch com mocks
└── test_e2e_extractor.py      rodar 1 PDF e comparar output JSON
```

Com esses 4 arquivos de teste, os refactors ficam muito mais seguros — qualquer regressão é detectada na hora.

---

## Histórico

- **2026-04-08** — Roadmap criado após auditoria de 17 findings (Fase 1 e 2 executadas, Fase 3 deferida)
