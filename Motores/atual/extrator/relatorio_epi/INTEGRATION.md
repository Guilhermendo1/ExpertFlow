# SmartFlow `relatorio_epi` — Guia de Integração

**Versão:** 1.1 (2026-04-29)
**Status:** Produção, modelo pago sob demanda
**Audiência:** Desenvolvedores integrando o módulo, agentes AI auxiliando integração.

> Documento auto-contido. Pode ser entregue a outro agente (Claude/Gemini/etc.) sem contexto adicional.

---

## Sumário

1. [O que é](#1-o-que-é)
2. [Quick start (5 min)](#2-quick-start-5-min)
3. [Arquitetura](#3-arquitetura)
4. [Schema de dados](#4-schema-de-dados)
5. [API Python](#5-api-python)
6. [CLI](#6-cli)
7. [Persistência (Supabase + Storage)](#7-persistência-supabase--storage)
8. [Matriz Agente → EPI](#8-matriz-agente--epi)
9. [Validação e qualidade](#9-validação-e-qualidade)
10. [Edge cases e limitações](#10-edge-cases-e-limitações)
11. [Como integrar (cenários)](#11-como-integrar-cenários)
12. [Operação e billing](#12-operação-e-billing)
13. [Como adicionar novo agente na matriz](#13-como-adicionar-novo-agente-na-matriz)
14. [Pitfalls — o que NÃO mudar](#14-pitfalls--o-que-não-mudar)

---

## 1. O que é

Módulo Python que gera **Relatórios Periciais de Equipamentos de Proteção Individual** (EPI) para processos trabalhistas.

Responde 3 perguntas centrais do perito:

1. **O empregado RECEBEU o EPI?** → tabela cronológica de entregas
2. **O EPI é o CORRETO para o agente declarado?** → matriz NR-15/16
3. **Houve GAP de entrega?** → análise temporal de cobertura vs período exposto

**Modelo:** apartado, **pago sob demanda**. Cada `gerar()` = 1 cobrança rastreável.

### Princípio de design

> **Sistema NÃO decide se há gap pericialmente relevante.** Apresenta os fatos calculados (datas, períodos, intervalos sem cobertura) e o perito CLASSIFICA tecnicamente cada caso.

### O que faz

- Lê dados do processo + entregas de EPI do Supabase
- Enriquece CAs novos via crawler (consultaca.com)
- Detecta CAs com validade legal vencida
- Calcula cobertura por agente (período total vs entregas)
- Gera DOCX no estilo do checklist do perito + JSON estruturado
- Persiste registro em `relatorios_epi` (audit + billing)
- Faz upload dos arquivos para Supabase Storage (best-effort)

### O que NÃO faz

- ❌ Não substitui a decisão pericial (sem checkboxes "ATENDE/NÃO ATENDE")
- ❌ Não toca em laudo final (módulo separado: `laudo/`)
- ❌ Não consulta Receita Federal por nome de fabricante
- ❌ Não OCR de fichas escaneadas (use `extract_epi_vision.py` antes)

---

## 2. Quick start (5 min)

### 2.1 Pré-requisitos

```bash
# Sistema (já configurado se rodou extrator)
brew install poppler   # macOS
# ou: apt install poppler-utils (Linux)

# Python 3.9+
cd Motores/atual && pip install -e .

# Variáveis de ambiente em .env (raiz Motores/atual)
SUPABASE_URL=https://xxx.supabase.co
SUPABASE_SERVICE_KEY=eyJ...
ANTHROPIC_API_KEY=sk-ant-...   # opcional (LLM fallback)
```

### 2.2 Aplicar migration (1 vez por ambiente)

```bash
# Conectar ao Supabase Dashboard → SQL Editor
# Copiar e executar:
cat database/migrations/2026-04-29-relatorios-epi.sql | pbcopy
```

### 2.3 Criar bucket de Storage (1 vez)

Via API (ou painel Supabase → Storage → New bucket):

```python
import os, json, urllib.request, ssl

url = f'{os.environ["SUPABASE_URL"]}/storage/v1/bucket'
key = os.environ['SUPABASE_SERVICE_KEY']
body = json.dumps({
    'id': 'relatorios-epi',
    'name': 'relatorios-epi',
    'public': False,
    'file_size_limit': 10485760,
    'allowed_mime_types': [
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/json',
    ],
}).encode('utf-8')
req = urllib.request.Request(url, data=body, method='POST', headers={
    'Authorization': f'Bearer {key}',
    'Content-Type': 'application/json',
    'apikey': key,
})
urllib.request.urlopen(req, context=ssl.create_default_context()).read()
```

### 2.4 Gerar primeiro relatório (CLI)

```bash
cd Motores/atual
PYTHONPATH=. python3 -m extrator.relatorio_epi 1001424-29.2025.5.02.0511

# Output esperado:
# → Enriquecendo 6 CA(s) via crawler...
# → Enriquecimento: 6/6 CA(s) atualizados
#
# ✓ Relatório gerado para 1001424-29.2025.5.02.0511
#   DOCX: .../Relatorio_EPI_....docx
#   JSON: .../Relatorio_EPI_....json
#   Supabase ID: aaca5e78-8771-...
#   Agentes analisados: 2
```

### 2.5 Gerar via Python

```python
import sys, os
sys.path.insert(0, '/path/to/Motores/atual')
os.chdir('/path/to/Motores/atual/extrator')

from extrator.relatorio_epi import gerar

result = gerar('1001424-29.2025.5.02.0511')

print(result['relatorio_id'])     # 'aaca5e78-...' (UUID Supabase)
print(result['docx_path'])         # Path do DOCX local
print(result['json_path'])         # Path do JSON local
print(result['relatorio'])         # dict completo
print(result['enriquecimento'])    # {ca: {success, erro}}
```

---

## 3. Arquitetura

### 3.1 Estrutura

```
Motores/atual/extrator/relatorio_epi/
├── __init__.py
├── __main__.py                    # entry point (python3 -m ...)
├── gerar_relatorio.py             # orquestrador (180 linhas)
├── correlacao_epi.py              # matriz Agente → EPI requerido
├── analise_temporal.py            # cálculo de gaps temporais
├── catalogo_consulta.py           # consulta epi_catalogo + status validade
├── output_docx.py                 # gerador DOCX (estilo checklist)
├── output_json.py                 # gerador JSON
├── supabase_persistence.py        # save/upload/list/get/update_status
└── data/
    └── epi_correlacao.json        # matriz NR-15/16 (6 agentes)
```

### 3.2 Fluxo `gerar()`

```
gerar(numero_processo)
  │
  ├─ 1. Carrega processo + entregas
  │     • Supabase (default) ou results.json local (fallback)
  │
  ├─ 2. ⚡ Gatilho automático (Nível 2)
  │     • Identifica CAs incompletos no epi_catalogo
  │     • Crawler busca consultaca.com
  │     • Atualiza catálogo (UPDATE/INSERT)
  │
  ├─ 3. Enriquece entregas com dados do catálogo
  │     • Validade legal do CA
  │     • Status: valido / vencido / desconhecido
  │     • Fabricante (quando disponível)
  │
  ├─ 4. Análise por agente (insalubridade + periculosidade)
  │     • Para cada agente declarado:
  │       - busca matriz Agente → EPI requerido
  │       - filtra entregas que atendem o requirement
  │       - calcula período coberto = entrega + validade × qtd
  │       - calcula intervalos descobertos (gap)
  │
  ├─ 5. Detecta CAs vencidos (validade legal < hoje)
  │
  ├─ 6. Coleta alertas
  │     • Sem CA, sem assinatura, cobertura crítica, CAs vencidos
  │
  ├─ 7. Gera DOCX (4 seções, estilo checklist)
  │     • Identificação (tabela compacta)
  │     • EPIs requeridos por agente (matriz NR)
  │     • EPIs entregues (cronológico + fabricante + validade CA)
  │     • Análise por agente (cobertura + gaps + observações)
  │
  ├─ 8. Gera JSON (snapshot estruturado)
  │
  └─ 9. Persiste no Supabase
        • INSERT em relatorios_epi
        • Upload DOCX para bucket relatorios-epi
        • Upload JSON para mesmo bucket
        • Retorna UUID para faturamento
```

### 3.3 Componentes-chave

| Módulo | Responsabilidade | Linhas |
|---|---|---|
| `gerar_relatorio.py` | Orquestra fluxo, integra todos os pedaços | 380 |
| `correlacao_epi.py` | Consulta matriz, normaliza nomes de agentes | 175 |
| `analise_temporal.py` | Períodos, intervalos, sobreposição | 240 |
| `catalogo_consulta.py` | Lê epi_catalogo, detecta vencidos | 175 |
| `supabase_persistence.py` | INSERT, upload Storage, list, update | 240 |
| `output_docx.py` | DOCX no estilo checklist (Segoe UI, paleta cinza) | 380 |
| `output_json.py` | Serializer JSON | 25 |

---

## 4. Schema de dados

### 4.1 Input

`gerar()` recebe número CNJ e busca:

**`processos`** (Supabase) — dados extraídos pelo módulo `extrator/`:
- `numero_processo`, `reclamante_nome`, `cargo`, `vara`, `regiao_trt`
- `data_admissao`, `data_demissao`, `contrato_vigente`
- `insalubridade`, `periculosidade` (string `"A | B | C"`)

**`epi_entregas`** (Supabase) — uma linha por entrega:
- `data_entrega` (DATE), `descricao`, `ca`, `quantidade`
- `funcionario`, `funcao`, `secao`, `assinatura`

### 4.2 Output JSON (estrutura completa)

```json
{
  "meta": {
    "gerado_em": "2026-04-29T15:12:09.123",
    "versao_matriz": "1.0",
    "relatorio_id": "aaca5e78-8771-4e6f-a471-6b538115ae51"
  },

  "processo": {
    "numero": "1001424-29.2025.5.02.0511",
    "reclamante": "JOÃO DA SILVA",
    "reclamada": "EMPRESA XYZ LTDA",
    "cargo": "Montador Industrial",
    "vara": "AJUDE 4.0",
    "trt": "TRT2",
    "juiz": "Maria Mori",
    "perito": "Anna Paula Marsiglia",
    "admissao": "2022-11-06",
    "demissao": "",
    "contrato_vigente": true,
    "insalubridade": ["Químico", "Biológico"],
    "periculosidade": []
  },

  "periodo_exposto": {
    "inicio": "2022-11-06",
    "fim": "2026-04-29",
    "dias": 1270
  },

  "entregas": [
    {
      "data_entrega": "2023-11-06",
      "descricao": "Protetor Auricular",
      "ca": "36817",
      "quantidade": 1,
      "assinatura": true,
      "funcionario": "JOÃO DA SILVA",
      "funcao": "Montador Industrial"
    }
  ],

  "enriched_cas": {
    "36817": {
      "ca": "36817",
      "descricao": "Protetor Auricular",
      "fabricante": null,
      "tipo": null,
      "validade": "2025-08-18",
      "validade_status": "vencido",
      "dias_para_vencer": -254,
      "enriquecido": true,
      "fonte": "consultaca"
    }
  },

  "cas_vencidos": [
    {
      "ca": "36817",
      "descricao": "Protetor Auricular",
      "validade": "2025-08-18",
      "dias_vencido": 254
    }
  ],

  "coberturas_por_agente": [
    {
      "agente": "Químico",
      "nr": "NR-15 Anexo 11 e 13",
      "tipo": "insalubridade",
      "periodo_exposto": {"inicio": "...", "fim": "...", "dias": 1270},
      "epis_requeridos": [
        {
          "tipo": "Luva resistente a químicos",
          "obrigatorio": true,
          "validade_default_dias": 30
        }
      ],
      "entregas_relevantes": [
        {
          "data_entrega": "2023-11-06",
          "descricao": "...",
          "ca": "...",
          "quantidade": 1,
          "validade_dias": 30,
          "cobre_ate": "2023-12-06"
        }
      ],
      "intervalos_descobertos": [
        {"inicio": "2022-11-06", "fim": "2023-11-05", "dias": 364},
        {"inicio": "2023-12-07", "fim": "2026-04-29", "dias": 875}
      ],
      "dias_cobertos": 30,
      "dias_descobertos": 1240,
      "pct_cobertura": 2.4,
      "observacoes": [
        "Sem registro de entrega de 'Máscara semifacial'..."
      ],
      "status_pericial": "VERIFICAR"
    }
  ],

  "agentes_nao_correlacionados": ["Óleos/Graxas"],

  "agentes_suportados_pela_matriz": [
    "ruido", "calor", "quimico", "biologico",
    "inflamaveis", "energia_eletrica"
  ],

  "alertas": [
    "3 entrega(s) sem número de CA: Avental, Calça, Camiseta",
    "Cobertura crítica para 'Químico': apenas 2.4% do período exposto",
    "⚠ CA 36817 VENCIDO há 254 dias (validade: 2025-08-18) — EPI legalmente irregular"
  ]
}
```

---

## 5. API Python

### 5.1 Função principal

```python
from extrator.relatorio_epi import gerar

result: dict = gerar(
    numero_processo='1001424-29.2025.5.02.0511',
    fonte='auto',                  # 'supabase' | 'local' | 'auto'
    output_dir=None,               # default: Dados/relatorios_epi/
    output_formats=['docx', 'json'],
    enriquecer=True,               # crawler para CAs novos
    persistir=True,                # INSERT + upload Storage
)

# Retorno:
result['relatorio']        # dict completo (estrutura acima)
result['docx_path']        # Path do DOCX local
result['json_path']        # Path do JSON local
result['relatorio_id']     # UUID em relatorios_epi (se persistir=True)
result['enriquecimento']   # {ca: {success: bool, erro: str|None}}
```

### 5.2 Operações sobre relatórios já gerados

```python
from extrator.relatorio_epi.supabase_persistence import (
    list_relatorios, get_relatorio, update_status,
)

# Listar (para dashboard)
relatorios = list_relatorios(
    numero_processo='1001424-29.2025.5.02.0511',  # opcional
    perito_id=None,
    status='gerado',                                # gerado|revisado|arquivado|cancelado
    limit=50,
)
# Retorna: [{id, numero_processo, perito_nome, agentes_analisados,
#            cas_vencidos, status, created_at}, ...]

# Buscar completo por UUID
relatorio = get_relatorio('aaca5e78-8771-4e6f-a471-6b538115ae51')

# Atualizar status (perito decide depois)
update_status(
    relatorio_id='aaca5e78-...',
    status='revisado',
    conclusao_pericial='Insalubridade caracterizada para Químico — gap de '
                        '364 dias antes da 1ª entrega de luvas...'
)
```

### 5.3 Componentes individuais (uso fino)

```python
# Consultar matriz
from extrator.relatorio_epi.correlacao_epi import (
    get_epi_requirements, list_supported_agents, list_uncovered_agents,
)
req = get_epi_requirements('Ruído')
# {'agente': 'Ruído', 'nr': 'NR-15 Anexo 1', 'epis_requeridos': [...]}

# Consultar catálogo de CAs
from extrator.relatorio_epi.catalogo_consulta import (
    consultar_ca, consultar_cas_em_lote,
)
info = consultar_ca('36817')
# {'ca':'36817', 'descricao':'Protetor', 'validade':date(2025,8,18),
#  'validade_status':'vencido', 'dias_para_vencer':-254, ...}

# Análise temporal
from extrator.relatorio_epi.analise_temporal import (
    analisar_cobertura_agente, calcular_periodo_exposto, Periodo,
)
periodo = calcular_periodo_exposto('2022-11-06', '2026-04-29')
cob = analisar_cobertura_agente('Ruído', entregas, periodo)
# CoberturaAgente(agente='Ruído', pct_cobertura=14.4, intervalos_descobertos=[...])
```

---

## 6. CLI

```bash
# Da raiz Motores/atual

# Gerar relatório (default: tudo ativado)
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO>

# Filtrar formatos
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --output docx
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --output json

# Modo offline (sem crawler, sem Supabase)
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --no-enrich --no-persist

# Forçar fonte
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --fonte local
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --fonte supabase

# Custom output dir
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --output-dir /tmp/relatorios/
```

---

## 7. Persistência (Supabase + Storage)

### 7.1 Tabela `relatorios_epi`

26 colunas com snapshot estruturado para queries.

**Schema completo em** `database/migrations/2026-04-29-relatorios-epi.sql`

Colunas-chave:

| Coluna | Tipo | Descrição |
|---|---|---|
| `id` | UUID | PK gerado pelo Postgres |
| `processo_id` | UUID FK | Vincula a `processos` |
| `numero_processo` | TEXT | Indexado |
| `perito_id`, `perito_nome` | UUID, TEXT | Para faturamento por perito |
| `periodo_inicio/fim/dias` | DATE/INT | Período exposto |
| `contrato_vigente` | BOOL | |
| `agentes_declarados` | JSONB | `{insalubridade: [...], periculosidade: [...]}` |
| `agentes_analisados` | JSONB | Lista de strings |
| `agentes_nao_correlacionados` | JSONB | Para alerta de expansão da matriz |
| `cobertura_por_agente` | JSONB GIN | Queryable por % cobertura |
| `total_entregas` | INT | |
| `total_cas` | INT | |
| `cas_vencidos` | JSONB | Lista de objetos com dias_vencido |
| `alertas` | JSONB | Lista de strings |
| `status` | TEXT (CHECK) | gerado/revisado/arquivado/cancelado |
| `conclusao_pericial` | TEXT | Preenchido pelo perito após análise |
| `docx_storage_path` | TEXT | Bucket relatorios-epi |
| `json_storage_path` | TEXT | Idem |
| `docx_local_path`, `json_local_path` | TEXT | Fallback |
| `versao_matriz` | TEXT | Para versionamento |
| `duration_ms` | INT | Auditoria/SLA |
| `cost_usd` | NUMERIC(10,4) | Para billing |
| `enriquecimento_cas_count` | INT | Quantos CAs enriquecidos via crawler |
| `enriquecimento_resultado` | JSONB | Detalhe por CA |
| `created_at`, `updated_at` | TIMESTAMPTZ | Auditoria + trigger automático |

### 7.2 Storage bucket

- **Nome:** `relatorios-epi`
- **Public:** false
- **File size limit:** 10 MB
- **MIME types permitidos:**
  - `application/vnd.openxmlformats-officedocument.wordprocessingml.document` (DOCX)
  - `application/json`

**Path:** `{numero_processo}/{relatorio_id}.{ext}`

Exemplo: `relatorios-epi/1001424-29.2025.5.02.0511/aaca5e78-8771-4e6f-a471-6b538115ae51.docx`

**Acesso:** apenas via `service_role` key. Para download via dashboard web, gerar URL assinada (TTL recomendado: 24h).

### 7.3 Queries úteis para dashboard

```sql
-- Faturamento últimos 30 dias
SELECT COUNT(*) AS total,
       COUNT(DISTINCT numero_processo) AS processos_unicos,
       SUM(cost_usd) AS custo_total
FROM relatorios_epi
WHERE created_at > NOW() - INTERVAL '30 days';

-- Relatórios com cobertura crítica (algum agente <50%)
SELECT id, numero_processo, perito_nome, status, created_at
FROM relatorios_epi
WHERE EXISTS (
  SELECT 1 FROM jsonb_each(cobertura_por_agente) c
  WHERE (c.value ->> 'pct')::numeric < 50
)
ORDER BY created_at DESC;

-- CAs vencidos detectados (alerta jurídico forte)
SELECT id, numero_processo,
       jsonb_array_length(cas_vencidos) AS qtd_cas_vencidos,
       cas_vencidos
FROM relatorios_epi
WHERE jsonb_array_length(cas_vencidos) > 0
ORDER BY created_at DESC;

-- Faturamento por perito (mês)
SELECT perito_nome,
       COUNT(*) AS relatorios,
       SUM(cost_usd) AS custo,
       AVG(duration_ms) AS tempo_medio_ms
FROM relatorios_epi
WHERE date_trunc('month', created_at) = date_trunc('month', NOW())
GROUP BY perito_nome
ORDER BY relatorios DESC;

-- Agentes mais frequentes (insights de produto)
SELECT jsonb_array_elements_text(agentes_analisados) AS agente,
       COUNT(*) AS aparicoes
FROM relatorios_epi
GROUP BY agente
ORDER BY aparicoes DESC;

-- Agentes sem matriz (priorizar expansão)
SELECT jsonb_array_elements_text(agentes_nao_correlacionados) AS agente,
       COUNT(*) AS pedidos_sem_matriz
FROM relatorios_epi
WHERE jsonb_array_length(agentes_nao_correlacionados) > 0
GROUP BY agente
ORDER BY pedidos_sem_matriz DESC;
```

---

## 8. Matriz Agente → EPI

### 8.1 Estado atual (v1.0)

**6 agentes cobertos**, fontes: NR-6, NR-15, NR-16, NR-32, Anvisa, fabricantes (3M, MSA, Honeywell):

| Agente | NR | EPIs requeridos | Validade default (dias) |
|---|---|---|---|
| **Ruído** | NR-15 An.1 | Protetor Auricular | 180 |
| **Calor** | NR-15 An.3 | Vestuário ventilado | 365 |
| **Químico** | NR-15 An.11/13 | Luva nitrílica + Máscara + Óculos | 30/30/365 |
| **Biológico** | NR-15 An.14 + NR-32 | Luva + Máscara + Avental | 1/1/180 |
| **Inflamáveis** | NR-16 An.2 | Vestuário antichama + Calçado antiestático | 365 |
| **Energia Elétrica** | NR-16 An.4 + NR-10 | Conjunto NR-10 + Capacete + Luva isol. | 365/1095/180 |

### 8.2 Agentes não cobertos

Frio, Umidade, Vibrações, Radiação, Solda, Óleos/Graxas, Poeira — quando aparecem em processo, são listados em `agentes_nao_correlacionados` e o perito avalia manualmente.

Para expandir, ver seção [Como adicionar novo agente](#13-como-adicionar-novo-agente-na-matriz).

### 8.3 Validades práticas — IMPORTANTE

**Validade prática** (no JSON da matriz) ≠ **Validade legal do CA** (no Supabase via crawler).

- **Validade legal**: data oficial em que o CA expira (Receita Federal). Após isso, EPI é legalmente irregular.
- **Validade prática**: tempo médio de uso real antes de degradar (consenso técnico/fabricante). Geralmente bem menor.

**Sistema usa AMBAS:**
- Cobertura temporal: usa validade prática (conservadora)
- Alerta de CA vencido: usa validade legal (Receita)

---

## 9. Validação e qualidade

### 9.1 Alertas automáticos

Coletados em `relatorio['alertas']`:

| # | Trigger |
|---|---|
| 1 | `n` entregas sem número de CA |
| 2 | `n` entregas sem assinatura do funcionário |
| 3 | Agentes não correlacionados na matriz (avaliação manual) |
| 4 | Cobertura crítica `<50%` para algum agente |
| 5 | **CA com validade legal VENCIDA** (alerta jurídico forte) |

### 9.2 Suite de testes

```bash
cd Motores/atual
python3 -m unittest discover -s extrator/tests
# Ran 66 tests in 4.5s — OK
```

**Testes do `relatorio_epi`** (em `test_relatorio_epi.py`):

- Normalização de nomes (Ruído/RUIDO/ruido)
- Matching descrição → palavras-chave
- Detecção de agentes não cobertos
- Cálculo de períodos cobertos vs descobertos
- Caso real (Processo 1001424-29 — gap de Ruído)
- Falha graceful do Supabase (sem tabela)
- Lista vazia quando query falha

---

## 10. Edge cases e limitações

### 10.1 CA não está no catálogo

**Comportamento:** `consultar_ca()` retorna None. Crawler é disparado automaticamente em `gerar()`. Se crawler falhar (offline/timeout), entrega aparece sem fabricante/validade na tabela do DOCX.

### 10.2 Agente sem matriz

**Comportamento:** entra em `agentes_nao_correlacionados`. Perito vê alerta no relatório e avalia manualmente. Para expandir, ver seção 13.

### 10.3 Múltiplos EPIs por agente

Para agentes que requerem múltiplos EPIs (ex: Químico = luva + máscara + óculos), cobertura é UNIÃO dos descobertos individuais. Se faltou luva (1 dos 3), agente conta como descoberto naquele período (conservador).

`observacoes` indica QUAL EPI faltou.

### 10.4 OCR de CA corrompido

**Sintoma:** CA com 11-13 dígitos no `epi_entregas` (em vez de 14).
**Causa:** OCR cortou dígitos.
**Atual:** crawler ignora (filtro `isdigit()`). CA aparece sem dados públicos.
**Workaround:** re-OCR do PDF com engine melhor.

### 10.5 Performance

| Cenário | Tempo médio |
|---|---|
| Relatório com CAs já enriquecidos | 1.3-1.5s |
| Relatório com 6 CAs novos (crawler) | 9-12s |
| Upload Storage | +0.3-0.6s por arquivo |
| Falha graceful (sem Supabase/Storage) | 1.0-1.2s |

### 10.6 Falhas e fallbacks

Sistema é **best-effort**:

| Falha | Comportamento |
|---|---|
| Supabase offline | Gera local, não persiste, retorna sem `relatorio_id` |
| Tabela não existe | Mensagem clara apontando migration. Local OK |
| Storage falha | DOCX/JSON ficam só no filesystem local |
| Crawler timeout | Continua com dados existentes do catálogo |
| CA inválido | Pulado, outros prosseguem |

**Geração local NUNCA é interrompida** por falha de persistência.

---

## 11. Como integrar (cenários)

### 11.1 Cenário A: API REST (FastAPI)

```python
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
import sys, os
sys.path.insert(0, '/path/to/Motores/atual')
os.chdir('/path/to/Motores/atual/extrator')

from extrator.relatorio_epi import gerar
from extrator.relatorio_epi.supabase_persistence import (
    list_relatorios, get_relatorio, update_status,
)

app = FastAPI()

@app.post('/relatorios-epi/{numero}')
def criar(numero: str):
    """Gera relatório (cobrança automática via relatorios_epi)."""
    try:
        result = gerar(numero)
    except Exception as e:
        raise HTTPException(500, str(e))
    return {
        'id': result['relatorio_id'],
        'docx_url': f'/relatorios-epi/{result["relatorio_id"]}/docx',
        'preview': result['relatorio'],
    }

@app.get('/relatorios-epi')
def listar(perito_id: str = None, status: str = None):
    return list_relatorios(perito_id=perito_id, status=status, limit=100)

@app.get('/relatorios-epi/{rel_id}')
def buscar(rel_id: str):
    r = get_relatorio(rel_id)
    if not r:
        raise HTTPException(404)
    return r

@app.get('/relatorios-epi/{rel_id}/docx')
def baixar_docx(rel_id: str):
    r = get_relatorio(rel_id)
    if not r:
        raise HTTPException(404)
    return FileResponse(r['docx_local_path'])

@app.patch('/relatorios-epi/{rel_id}')
def atualizar(rel_id: str, status: str, conclusao: str = None):
    update_status(rel_id, status, conclusao)
    return {'ok': True}
```

### 11.2 Cenário B: Worker em fila

```python
# worker.py — processa fila Redis com pedidos de relatório
from rq import Worker, Queue
from redis import Redis

def gerar_relatorio_task(numero_processo: str, perito_id: str = None):
    import sys, os
    sys.path.insert(0, '/path/to/Motores/atual')
    os.chdir('/path/to/Motores/atual/extrator')
    from extrator.relatorio_epi import gerar
    return gerar(numero_processo)

# Enfileirar (do API):
queue.enqueue(gerar_relatorio_task, '1001424-29.2025.5.02.0511',
              perito_id='abc-123')
```

### 11.3 Cenário C: Webhook após geração

```python
import requests
from extrator.relatorio_epi import gerar

result = gerar(numero)

# Notificar sistema externo (Slack, email, etc.)
requests.post('https://hooks.slack.com/...', json={
    'text': f'Relatório EPI gerado: {numero} (id={result["relatorio_id"]})',
    'attachments': [{
        'fields': [
            {'title': 'Agentes', 'value': len(result['relatorio']['coberturas_por_agente'])},
            {'title': 'CAs vencidos',
             'value': len(result['relatorio']['cas_vencidos']),
             'short': True},
        ]
    }]
})
```

### 11.4 Cenário D: Dashboard (lista + filtros)

```python
# Backend
from extrator.relatorio_epi.supabase_persistence import list_relatorios

@app.get('/dashboard/relatorios-epi')
def listar(start_date: str = None, only_critical: bool = False):
    rows = list_relatorios(limit=200)
    if only_critical:
        rows = [r for r in rows
                if r.get('cas_vencidos') and len(r['cas_vencidos']) > 0]
    return rows
```

```sql
-- Ou query direto no Supabase (mais flexível)
SELECT id, numero_processo, perito_nome, status, created_at,
       jsonb_array_length(cas_vencidos) AS cas_vencidos,
       agentes_analisados
FROM relatorios_epi
WHERE created_at > $1
ORDER BY created_at DESC
LIMIT 100;
```

---

## 12. Operação e billing

### 12.1 Custos atuais (referência 2026-04-29)

| Item | Custo unitário |
|---|---|
| Crawler (consultaca.com) | $0 (público) |
| Regex + análise temporal | $0 |
| Geração DOCX (python-docx) | $0 |
| Supabase Storage | $0.021/GB/mês |
| Supabase row | desprezível |
| **Total por relatório** | **~$0.0001 + storage** |

### 12.2 Métricas para precificação

```sql
-- Volume médio
SELECT COUNT(*) / DATE_PART('day', NOW() - MIN(created_at)) AS relatorios_por_dia,
       AVG(duration_ms) AS tempo_medio_ms,
       AVG(jsonb_array_length(coberturas_por_agente))
         AS agentes_medio_por_relatorio,
       AVG(total_entregas) AS entregas_medio_por_relatorio
FROM relatorios_epi;

-- Distribuição por perito
SELECT perito_nome, COUNT(*) AS volume,
       AVG(duration_ms) AS perf,
       SUM(cost_usd) AS custo_total
FROM relatorios_epi
GROUP BY perito_nome
ORDER BY volume DESC;
```

### 12.3 Recomendação de preço

Modelo apartado pago:
- **Custo operacional:** ~$0.001/relatório
- **Sugestão de preço:** R$ 5-15/relatório (margem alta cobre infraestrutura, suporte, evolução)
- **Modelo de assinatura mensal:** R$ 99/mês até 30 relatórios

Cada `gerar()` insere uma linha em `relatorios_epi` — fonte única de verdade para faturamento.

### 12.4 Workflow status

```
gerado (default)
   │
   ├─ → revisado (perito analisou + preencheu conclusao_pericial)
   │     │
   │     └─ → arquivado (oficial; entregue ao processo)
   │
   └─ → cancelado (descartado, não cobrar)
```

```python
update_status(relatorio_id, 'revisado',
              conclusao_pericial='Insalubridade caracterizada...')
update_status(relatorio_id, 'arquivado')
```

---

## 13. Como adicionar novo agente na matriz

Quando relatório lista agente em `agentes_nao_correlacionados`, é candidato a expansão.

### 13.1 Editar matriz

Arquivo: `extrator/relatorio_epi/data/epi_correlacao.json`

```json
{
  "frio": {
    "agente": "Frio",
    "tipo": "insalubridade",
    "nr": "NR-15 Anexo 9",
    "limite_tolerancia": "Câmaras frigoríficas e similares",
    "epis_requeridos": [
      {
        "tipo": "Vestuário térmico",
        "obrigatorio": true,
        "descricao": "Conjunto térmico para baixas temperaturas",
        "validade_pratica_dias": {"padrao": 365},
        "validade_default_dias": 365,
        "fonte_validade": "Recomendação fabricante (12 meses)",
        "palavras_chave_descricao": ["térmico", "japona", "luva térmica"]
      }
    ]
  }
}
```

### 13.2 Atualizar normalização (se necessário)

Em `correlacao_epi.py`, função `normalize_agent_name()`:

```python
if 'frio' in s or 'baixa temperatura' in s:
    return 'frio'
```

### 13.3 Adicionar teste

Em `tests/test_relatorio_epi.py`:

```python
def test_normaliza_frio(self):
    self.assertEqual(normalize_agent_name('Frio'), 'frio')
    self.assertEqual(normalize_agent_name('baixa temperatura'), 'frio')

def test_requirements_frio(self):
    req = get_epi_requirements('Frio')
    self.assertIsNotNone(req)
    self.assertEqual(req['nr'], 'NR-15 Anexo 9')
```

### 13.4 Validar

```bash
python3 -m unittest extrator.tests.test_relatorio_epi
PYTHONPATH=. python3 -m extrator.relatorio_epi.correlacao_epi  # smoke test
```

### 13.5 Versionar matriz

Se mudar significativamente, incremente versão em `_meta.versao` no JSON. Relatórios persistidos usam `versao_matriz` para rastreabilidade.

---

## 14. Pitfalls — o que NÃO mudar

### 14.1 ❌ NÃO adicionar checkboxes de status no DOCX

Versão anterior tinha "☐ ATENDE / ☐ NÃO ATENDE" — foi removido a pedido. Perito decide no laudo principal, não no relatório de EPI.

### 14.2 ❌ NÃO calcular cobertura como média dos EPIs

Para Químico (3 EPIs requeridos), cobertura é UNIÃO dos descobertos. Conservador: se faltou 1, agente conta como descoberto. Mudar para média dilui o alerta jurídico.

### 14.3 ❌ NÃO sobrescrever validade legal com prática (ou vice-versa)

São dimensões diferentes. Validade legal = compliance. Validade prática = uso real. Use ambas conforme contexto.

### 14.4 ❌ NÃO permitir upload Storage sem `apikey` header

Storage exige `Authorization: Bearer` E `apikey: <key>`. Sem o segundo, retorna `403 Invalid Compact JWS` disfarçado como 400. Verificar `_upload_via_urllib`.

### 14.5 ❌ NÃO desabilitar `enriquecer=True` por padrão

Sem enriquecimento, CAs ficam órfãos no catálogo. Crawler é demand-driven (só busca CAs faltantes). Custo zero, valor alto.

### 14.6 ❌ NÃO commitar arquivos gerados

`Dados/relatorios_epi/*.docx`, `*.json` contêm dados privados. Já estão gitignored.

### 14.7 ✅ FAZER ao mudar matriz

```bash
# 1. Editar epi_correlacao.json
# 2. Adicionar teste em test_relatorio_epi.py
# 3. Rodar suite
python3 -m unittest discover -s extrator/tests
# 4. Re-gerar relatório de processo afetado para validar
PYTHONPATH=. python3 -m extrator.relatorio_epi <NUMERO> --no-persist
# 5. Commitar matriz + teste juntos
```

---

## Referências

- **Schema SQL:** `database/migrations/2026-04-29-relatorios-epi.sql`
- **Matriz NR:** `extrator/relatorio_epi/data/epi_correlacao.json`
- **Testes:** `extrator/tests/test_relatorio_epi.py`
- **Arquitetura geral SmartFlow:** `Motores/atual/docs/ARQUITETURA.md`
- **Extrator (gera dados de input):** `extrator/INTEGRATION.md`

---

## Para o agente AI auxiliar

Quando ajudar a integrar:

1. **Sempre use `gerar()`** como entry point único.
2. **Garanta CWD em `extrator/`** antes de chamar (lê `Dados/` relativo).
3. **Trate o output como dict** — todos os campos opcionais (podem vir vazios em modo offline).
4. **Verifique `result.get('relatorio_id')`** para saber se persistência funcionou.
5. **Verifique `result['relatorio'].get('alertas')`** para mostrar avisos críticos ao usuário.
6. **Para CAs vencidos**, cheque `result['relatorio'].get('cas_vencidos')` — alerta jurídico forte.
7. **Para listagem (dashboard)**, use `list_relatorios()` — query otimizada com indexes.
8. **NÃO reimplemente** crawler, matriz, ou cálculo temporal — funções existentes são calibradas.
9. **Para faturamento**, use o UUID retornado: cada `gerar()` = 1 cobrança.
10. **Falhas são silenciosas por design** — geração local nunca interrompe. Cheque logs para diagnóstico.

---

**Última atualização:** 2026-04-29 | **Versão:** 1.1
