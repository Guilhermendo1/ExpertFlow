# SmartFlow — Arquitetura

Pipeline de automação de perícias trabalhistas TRT2/PJe.
Extrai dados de processos judiciais, gera checklists, pré-laudos, responde esclarecimentos e gerencia honorários — tudo integrado a Supabase PostgreSQL.

## Visão geral

```
┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│     PDF      │──▶│   extrator   │──▶│   Supabase   │
│ (Processos/) │   │  extract_    │   │   (processos,│
└──────────────┘   │  final.py)   │   │  pericias,   │
                   └──────────────┘   │  honorarios, │
                                      │  laudos...)  │
                                      └──────┬───────┘
                                             │
                   ┌─────────────────────────┼────────────────────┐
                   │                         │                    │
                   ▼                         ▼                    ▼
            ┌──────────────┐          ┌──────────────┐     ┌──────────────┐
            │  checklist   │          │    laudo     │     │esclarecimen- │
            │ (v2, CLI)    │          │ (pre_laudo   │     │ tos (LLM)    │
            └──────────────┘          │  v7, LLM)    │     └──────────────┘
                                      └──────────────┘
```

## Máquina de fases (8 estados)

O status do processo é controlado pela coluna `processos.fase`, derivada automaticamente via `database/fases.py:derive_fase()`.

```
  ┌─────────┐     ┌──────────────┐     ┌─────────┐
  │ entrada │────▶│ agendamento  │────▶│ pericia │
  └─────────┘     └──────────────┘     └────┬────┘
                                            │
                                   ┌────────▼────────┐
                                   │     laudo       │ (pay-per-use)
                                   └────────┬────────┘
                                            │
                                   ┌────────▼────────┐
                                   │ aguardando_     │
                                   │ decisao         │
                                   └────────┬────────┘
                                            │  ┌─────────────────┐
                                            ├─▶│ esclarecimentos │ (pay-per-use)
                                            │  └────────┬────────┘
                                            │           │
                                   ┌────────▼───────────▼┐
                                   │     pagamento       │
                                   └────────┬────────────┘
                                            │
                                   ┌────────▼────────┐
                                   │    arquivado    │
                                   └─────────────────┘
```

### Regras de transição (sem auto-advance)

| De → Para | Gatilho |
|---|---|
| `entrada` → `agendamento` | Extrator captura `reclamante_nome` + `cargo` OU `endereco_pericia` |
| `agendamento` → `pericia` | `pericias.data_pericia` setada (passada ou futura) |
| `pericia` → `laudo` | Hook em `gerar_pre_laudo_v7.py::main()` (pay-per-use) |
| `laudo` → `aguardando_decisao` | `registrar_laudo()` insere row em `laudos` com `status='gerado'` |
| `aguardando_decisao` → `esclarecimentos` | Hook em `pipeline_esclarecimentos.py::executar_esclarecimentos()` (pay-per-use) |
| `aguardando_decisao` → `pagamento` | `upsert_honorario()` grava `valor_arbitrado` (via extrator que detecta sentença) |
| `pagamento` → `arquivado` | `registrar_pagamento()` grava `data_pagamento` no honorário |

**Princípio**: nenhum avanço por heurística (ex: "perícia passada → aguardando_decisao"). Só por dado canônico ou ação explícita.

## Estrutura de pastas

```
Motores/atual/
├── config.py                          Configuração centralizada (.env, paths, logging, SSL)
├── docs/
│   └── ARQUITETURA.md                 Este arquivo
├── database/
│   ├── supabase_client.py             CRUD canônico (REST PostgREST)
│   ├── fases.py                       derive_fase + backfill + CLI
│   ├── usage_logger.py                Log de tokens LLM/custo
│   ├── archive/                       Scripts obsoletos (não deletar)
│   └── migrations/                    Schema + DDL cronológica
├── extrator/
│   ├── extract_final.py               Pipeline principal (4.5k linhas — refactor pendente)
│   ├── create_supabase.py             Grava results.json no Supabase + hook update_fase
│   ├── selfhealing.py                 Compara extração vs Supabase + compare_honorarios
│   └── learning_loop.py               Auto-aprendizado a partir de correções
├── honorarios/
│   ├── extrair_sentenca.py            Extrator de honorários (sumário PJe + LLM + fallback global)
│   ├── llm_sentenca.py                LLM fallback Haiku
│   ├── controle_pagamento.py          Fachada (upsert + fase)
│   ├── pipeline_honorarios.py         CLI batch (listar/confirmar/relatório)
│   ├── batch_extract_honorarios.py    Batch idempotente para popular honorarios
│   ├── bench_full_processos.py        Benchmark em todos os PDFs
│   └── bench_llm_fallback.py          Benchmark cobertura LLM
├── checklist/
│   ├── gerar_checklist_v2.py          Gera DOCX do checklist
│   └── writeback_checklist.py         Parseia checklist preenchido → Supabase
├── laudo/
│   ├── gerar_pre_laudo_v7.py          Motor de pré-laudo (15 fases, pay-per-use)
│   ├── template_builder.py            Gera templates a partir de laudo modelo
│   └── archive/                       Versões antigas (v6)
└── esclarecimentos/
    ├── pipeline_esclarecimentos.py    CLI do módulo pay-per-use
    ├── resumir_laudo.py               Resumo estruturado via Sonnet
    └── gerar_respostas.py             RAG + geração de respostas
```

## Tabelas principais

| Tabela | Papel | Quem escreve |
|---|---|---|
| `processos` | Fonte canônica de processo + `fase` | extrator → create_supabase |
| `pericias` | Dados da perícia (data, local, acompanhantes) | checklist writeback + extrator |
| `honorarios` | Valor arbitrado, pagador, data_sentença, data_pagamento | extrator (via upsert_honorario) + pipeline_honorarios (confirmar_pagamento) |
| `laudos` | Arquivo gerado, status, tipo | gerar_pre_laudo_v7 (registrar_laudo) |
| `esclarecimentos` | Perguntas + respostas geradas | pipeline_esclarecimentos |
| `empresas` + `processo_empresas` | Catálogo + vínculo N:N | extrator |
| `advogados` + `processo_advogados` | Catálogo + vínculo + parte | extrator |
| `assistentes_tecnicos` + `processo_assistentes` | Catálogo + vínculo | extrator |
| `quesitos` | Perguntas pré-perícia por parte | extrator |
| `agentes` | Insalubridade/periculosidade detectados | extrator |
| `catalogo_epis` + `processo_epis` | EPIs extraídos via Vision | extrator (extract_epi_vision) |

## Fluxo end-to-end (caso comum)

```
1. PDF depositado em Processos/
2. python3 extrator/extract_final.py --file NNN
   ├── read_txt / extract_text
   ├── extract_cover / extract_ata / extract_peticao / ...
   ├── extract_quesitos (v2 com classifier)
   ├── extrair_sentenca_do_processo (se houver)
   └── salva results.json

3. create_supabase.main() (chamado automaticamente)
   ├── upsert_processo
   ├── upsert_empresas / peritos / quesitos / agentes / advogados
   ├── IF sentenca_encontrada: upsert_honorario
   └── update_fase_for_numero → deriva fase (pericia/pagamento/...)

4. Perito revisa (48h) e opcionalmente:
   ├── gera checklist → writeback → permanece em 'pericia'
   ├── gera pré-laudo v7 → fase='laudo' → laudos insert → fase='aguardando_decisao'
   └── responde esclarecimentos → fase='esclarecimentos'

5. Sentença chega → extrator detecta → fase='pagamento'
6. Perito confirma pagamento → fase='arquivado'
```

## Convenções de código

- **Fonte de verdade = tabelas satélites**: `pericias`, `honorarios`, `laudos`. Não usar colunas legadas.
- **Fases via `update_fase_for_numero()`**, nunca UPDATE direto (exceto para marcar sticky como `laudo` e `esclarecimentos`).
- **Logs via `config.get_logger(name)`** → cria `smartflow.{name}` hierárquico.
- **Erros em LLM/API são recuperáveis**: loggar com `log.warning` e continuar.
- **Erros em DDL/DB são fatais**: levantar exceção.

## Comandos úteis

```bash
# Extrair 1 processo (por substring)
cd Motores/atual/extrator && python3 extract_final.py --file 1000023-34

# Extrair todos novos (incremental)
python3 extract_final.py --incremental

# Ver distribuição de fases
python3 database/fases.py stats

# Recalcular fases (backfill)
python3 database/fases.py backfill

# Calcular fase de 1 processo sem gravar
python3 database/fases.py derive 1000023-34.2024.5.02.0089

# Listar honorários aguardando pagamento
python3 honorarios/pipeline_honorarios.py --list-aguardando

# Relatório de honorários
python3 honorarios/pipeline_honorarios.py --relatorio --csv relatorio.csv

# Confirmar pagamento em batch (CSV)
python3 honorarios/pipeline_honorarios.py --confirmar-batch pagamentos.csv

# Selfhealing (auto-mode filtra processos < 48h)
python3 extrator/selfhealing.py --auto
```

## Variáveis de ambiente

Em `.env` na raiz do projeto (lido por `config.py`):

| Var | Obrigatória | Descrição |
|---|---|---|
| `SUPABASE_URL` | ✅ | `https://<projeto>.supabase.co` |
| `SUPABASE_SERVICE_KEY` | ✅ | service_role key (JWT) |
| `ANTHROPIC_API_KEY` | ✅ | para LLM fallback e pré-laudo |
| `GEMINI_API_KEY` | - | opcional (extract_llm) |
| `SMARTFLOW_PROCESSOS_DIR` | - | override de `<root>/Processos` |
| `MODEL_HAIKU` | - | default: `claude-haiku-4-5-20251001` |
| `MODEL_SONNET` | - | default: `claude-sonnet-4-20250514` |
| `LOG_LEVEL` | - | default: `INFO` |

## Dívida técnica conhecida (2026-04-08)

| Item | Severidade | Roadmap |
|---|---|---|
| `extract_final.py` tem 4.519 linhas | 🟡 Major | Refatorar em módulos (`extractors/*`) |
| 85 `sys.path.insert` espalhados | 🟡 Major | `pyproject.toml` + `pip install -e .` |
| `supabase_client.py` tem 1.326 linhas | 🟢 Minor | Dividir em `supabase/{processos,empresas,...}.py` |
| Sem suite de testes automatizada | 🟢 Minor | `pytest` + cobertura em `fases`, `extrair_sentenca` |

## Histórico recente

- **2026-04-08** — Máquina de 8 fases, honorários com sumário PJe (100% cobertura), pay-per-use hooks, CHECK constraints, deprecação de `processos.status`
- **2026-04-03** — Quesitos v2 classifier per-bloco, 37/37 testes
- **2026-03-23** — Migração Excel → Supabase, RAG + LLM
