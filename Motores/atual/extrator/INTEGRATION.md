# SmartFlow Extrator — Guia de Integração

**Versão:** 4.6 (atualizada 2026-04-29)
**Status:** Produção, 168 processos validados, 66 testes automatizados
**Audiência:** Desenvolvedores integrando o extrator em outros sistemas, agentes AI auxiliando integração.

> Este documento é auto-contido. Foi escrito para que outro agente (Claude/Gemini/etc.) consiga entender o sistema e auxiliar na integração sem precisar de contexto adicional.

> ℹ️ **Existe um módulo complementar pago:** `relatorio_epi`. Para gerar relatório pericial de EPIs (DOCX + JSON com persistência Supabase + Storage), ver [`relatorio_epi/INTEGRATION.md`](./relatorio_epi/INTEGRATION.md).

---

## Sumário

1. [O que é o extrator](#1-o-que-é-o-extrator)
2. [Quick start (5 minutos)](#2-quick-start-5-minutos)
3. [Arquitetura modular](#3-arquitetura-modular)
4. [Schema de dados — input e output](#4-schema-de-dados--input-e-output)
5. [API Python (uso programático)](#5-api-python-uso-programático)
6. [CLI (uso operacional)](#6-cli-uso-operacional)
7. [Validação e qualidade](#7-validação-e-qualidade)
8. [Edge cases e limitações](#8-edge-cases-e-limitações)
9. [Como integrar (cenários)](#9-como-integrar-cenários)
10. [Operação e monitoramento](#10-operação-e-monitoramento)
11. [Como adicionar novo TRT/Vara](#11-como-adicionar-novo-trtvara)
12. [Pitfalls — o que NÃO mudar](#12-pitfalls--o-que-não-mudar)

---

## 1. O que é o extrator

### Função

Sistema Python que recebe **PDFs de processos judiciais trabalhistas** (TRT2, TRT15) e extrai **56 campos estruturados** prontos para alimentar geração de checklist, laudo pericial, controle de honorários e dashboard.

### Pipeline geral

```
PDF (50-100MB)
   │
   ▼ pdftotext -layout
TXT (1KB-25MB)
   │
   ▼ extract_final.process_file()
JSON (56 campos)
   │
   ▼ create_supabase.py
Supabase PostgreSQL
   │
   ▼
[checklist] [laudo] [esclarecimentos] [honorários] [chat]
```

### O que ele faz

- **Lê** PDFs do PJe (qualquer tamanho)
- **Segmenta** o texto em capa / petição / ata / intimação / contestação / despacho / PPP
- **Extrai 56 campos** via regex + heurísticas + LLM fallback (4% dos casos)
- **Valida** semanticamente (9 tipos de alerta automático)
- **Detecta** contratos vigentes vs demissão real
- **Suporta** varas 4.0 (telepresenciais), CTPS Digital, TRCT eSocial
- **Aprende** com correções do usuário (learning_loop)

### O que ele NÃO faz

- ❌ Não gera laudo (isso é módulo `laudo/`)
- ❌ Não preenche checklist (é módulo `checklist/`)
- ❌ Não substitui o perito — entrega dados; perito decide
- ❌ Não consulta a Receita Federal (CNPJs corrompidos por OCR ficam vazios)
- ❌ Não faz OCR de PDFs imagem (depende de `pdftotext`; se OCR já foi feito no PJe, funciona)

---

## 2. Quick start (5 minutos)

### 2.1 Pré-requisitos

```bash
# Sistema
brew install poppler   # fornece pdftotext (macOS)
# ou: apt install poppler-utils (Linux)

# Python 3.9+
python3 --version

# Variáveis de ambiente (.env na raiz Motores/atual)
SUPABASE_URL=https://xxx.supabase.co
SUPABASE_SERVICE_KEY=eyJ...
ANTHROPIC_API_KEY=sk-ant-...   # opcional, só se usar LLM fallback
```

### 2.2 Instalar

```bash
cd Motores/atual
pip install -e .                # instala como pacote 'smartflow'
```

### 2.3 Extrair 1 processo (CLI)

```bash
cd Motores/atual/extrator

# Coloque o PDF em Dados/pdf_novos/
cp /caminho/do/Processo_1234567-89.2024.5.02.0001.pdf Dados/pdf_novos/

# Converte PDF→TXT
pdftotext -layout "Dados/pdf_novos/Processo_1234567-89.2024.5.02.0001.pdf" \
                  "Dados/txt/Processo_1234567-89.2024.5.02.0001.txt"

# Extrai 1 processo
cd ..
PYTHONPATH=. python3 -m extrator.extract_final --file 1234567-89
```

### 2.4 Extrair 1 processo (Python)

```python
import sys
sys.path.insert(0, '/path/to/Motores/atual')
import os
os.chdir('/path/to/Motores/atual/extrator')   # process_file usa Dados/ relativo

from extrator.extract_final import process_file

result = process_file(
    'Processo_1234567-89.2024.5.02.0001',     # sem .txt
    perito_name='Anna Paula Marsiglia'         # opcional
)

print(result['Reclamante'])      # 'JOÃO DA SILVA'
print(result['Cargo'])           # 'Auxiliar de Limpeza'
print(result['Insalubridade'])   # 'Biológico'
print(result['campos_faltando']) # ['CNPJ Reclamada']
print(result.get('alertas_validacao', []))  # alertas se houver
```

### 2.5 Ver qualidade do batch

```bash
cd Motores/atual
PYTHONPATH=. python3 -m extrator.scripts.quality_report
```

---

## 3. Arquitetura modular

### 3.1 Estrutura de pastas

```
Motores/atual/extrator/
├── extract_final.py          # Orquestrador principal (1100 linhas)
├── extractors/               # Módulos temáticos (cada campo tem seu próprio)
│   ├── _helpers.py           # Utils compartilhados (datas, clean, normalize)
│   ├── _pje_segments.py      # Leitura TXT + parse SUMÁRIO + split por documento
│   ├── _validation.py        # CNPJ checksum, deduplicação, 9 alertas
│   ├── capa.py               # Reclamante, Reclamada, Vara, TRT, Data Autuação
│   ├── ata.py                # Pedido, Endereço, Data Audiência, Juiz
│   ├── empresa.py            # CNPJ matching com nome da reclamada
│   ├── emprego.py            # CTPS Digital, TRCT, Admissão, Demissão, Cargo
│   ├── agentes.py            # NR-15/16: Insalubridade, Periculosidade
│   ├── pessoas.py            # Advogados, Assistentes Técnicos, Peritos
│   ├── contatos.py           # Emails, Telefones
│   ├── cidade.py             # Cidade da perícia
│   ├── quesitos_wrapper.py   # Bridge para quesitos_v2/
│   └── vara_4_0.py           # Núcleos virtuais (AJUDE 4.0, etc.)
├── quesitos_v2/              # Módulo isolado de extração de quesitos
├── tests/
│   ├── test_tier1_regression.py    # 34 testes unitários (regex)
│   └── test_golden_anchors.py      # 5 testes E2E (hash de fingerprint)
├── scripts/
│   ├── quality_report.py     # Relatório por TRT/Vara
│   └── bench_extrator.py     # Benchmark de performance
├── trt/
│   ├── pattern_matrix.json   # Patterns aprendidos por TRT
│   └── trt2.py, trt15.py     # Profiles específicos
├── learning_loop.py          # Auto-aprendizado: correções → patterns
├── vara_monitor.py           # Detecta varas problemáticas em produção
└── Dados/
    ├── pdf/                  # PDFs originais (gitignored)
    ├── txt/                  # TXTs extraídos (gitignored)
    └── json/results.json     # Output consolidado (gitignored)
```

### 3.2 Fluxo de chamadas (process_file)

```
process_file(base_name, perito_name)
  │
  ├─ read_full(base_name)              # _pje_segments
  ├─ parse_sumario(text)               # _pje_segments
  ├─ split_by_documents(text, ids)     # _pje_segments
  │     → {capa, peticao, ata, contestacao, ppp, intimacao, despacho}
  │
  ├─ extract_cover(capa)               # capa.py
  ├─ extract_ata(ata)                  # ata.py
  ├─ extract_intimacao(intimacao)      # ata.py
  ├─ extract_despacho(despacho)        # ata.py
  ├─ extract_cnpj(peticao, full, ...)  # empresa.py
  ├─ extract_agents(peticao, ppp, ...) # agentes.py (NR-15/16)
  ├─ extract_ctps(full_text)           # emprego.py
  ├─ extract_employment(full_text)     # emprego.py
  ├─ extract_advogados(...)            # pessoas.py
  ├─ extract_assistentes_tecnicos(...) # pessoas.py
  ├─ extract_quesitos(...)             # quesitos_wrapper.py
  ├─ extract_emails(...)               # contatos.py
  ├─ extract_cidade(...)               # cidade.py
  │
  ├─ merge_vara_4_0_into_result(...)   # vara_4_0.py (override para varas virtuais)
  ├─ validate_result(result)           # _validation.py (9 alertas)
  │
  └─ return dict de 56 campos
```

### 3.3 Tabela de responsabilidades

| Módulo | Linhas | Responsabilidade | Pode mexer? |
|---|---|---|---|
| `extract_final.py` | 1100 | Orquestrador, fluxo `process_file` | Com cuidado |
| `extractors/_pje_segments.py` | 285 | Leitura + segmentação PJe | Risco alto |
| `extractors/_validation.py` | 250 | Validação CNPJ + 9 alertas | Adicionar é OK |
| `extractors/capa.py` | ~250 | Identificação básica do processo | Sim |
| `extractors/ata.py` | ~600 | ATAs, despachos, intimações | Sim |
| `extractors/emprego.py` | ~500 | CTPS, TRCT, datas trabalhistas | Sim |
| `extractors/agentes.py` | ~400 | NR-15/16, normalização agentes | Sim |
| `extractors/empresa.py` | ~250 | CNPJ matching | Sim |
| `extractors/quesitos_wrapper.py` | ~200 | Bridge quesitos_v2 | Pouco |
| `quesitos_v2/` | ~1500 | Extração de quesitos (subsystema) | Cuidado |
| `learning_loop.py` | 730 | Auto-aprendizado | Pouco |
| `vara_monitor.py` | ~600 | Vigilância de varas | Pouco |

---

## 4. Schema de dados — input e output

### 4.1 Input

**Arquivo TXT** convertido de PDF via `pdftotext -layout`. O extrator espera **layout preservado** (tabelas, colunas) para regex funcionar.

Localização padrão: `extrator/Dados/txt/Processo_<NUMERO_CNJ>.txt`

Tamanhos típicos:
- Pequeno: 100KB-500KB (processos enxutos)
- Médio: 1-3MB (a maioria)
- Grande: 5-25MB (com muitos anexos / laudos anteriores / TRCT)

### 4.2 Output (56 campos)

Tipo: `dict[str, str | bool | list | dict]` retornado por `process_file()`.

#### Identificação (8 campos)

| Campo | Tipo | Exemplo | Notas |
|---|---|---|---|
| `Arquivo` | str | `Processo_1234567-89.2024.5.02.0001` | Sem extensão |
| `Número do Processo` | str | `1234567-89.2024.5.02.0001` | Formato CNJ |
| `Região TRT` | str | `TRT2`, `TRT15` | |
| `Vara` | str | `89ª Vara do Trabalho de São Paulo` | OCR às vezes corrompe |
| `Perito Responsável` | str | `Anna Paula Marsiglia` | Vazio se multi-perito não resolvido |
| `Reclamante` | str | `JOÃO DA SILVA SANTOS` | Sempre maiúsculas |
| `Reclamada` | str | `EMPRESA XYZ LTDA` | Principal |
| `Demais Reclamadas` | str | `EMPRESA A` ou `A \| B` | Separadas por ` \| ` |

#### Empresa (4 campos)

| Campo | Tipo | Exemplo | Notas |
|---|---|---|---|
| `CNPJ Reclamada` | str | `12.345.678/0001-90` | Formatado, validado checksum |
| `CNPJ Demais Reclamadas` | str | `... \| ...` | |
| `Ramo de Atividade` | str | `Indústria têxtil` | |
| `CNAE` | str | `4774-1/00` | |

#### Contrato (8 campos)

| Campo | Tipo | Exemplo | Notas |
|---|---|---|---|
| `Cargo` | str | `Auxiliar de Limpeza` | |
| `Cargo 2`, `Cargo 3` | str | | Mudanças de cargo |
| `Data Mudança Cargo 2/3` | str | `15/03/2022` | DD/MM/YYYY |
| `Data de Admissão` | str | `01/02/2020` | |
| `Data de Demissão` | str | `30/06/2024` ou `''` | Vazio se vigente |
| **`Contrato Vigente`** | bool | `True` | Se demissão vazia |

#### Pedido pericial (3 campos)

| Campo | Tipo | Exemplo | Notas |
|---|---|---|---|
| `Pedido (Ata de Audiência)` | str | `Insalubridade e Periculosidade` | Da ATA, source-of-truth |
| `Insalubridade` | str | `Ruído \| Calor \| Químico` | Agentes NR-15 |
| `Periculosidade` | str | `Inflamáveis \| Energia Elétrica` | Agentes NR-16 |

#### Datas processuais (5 campos)

| Campo | Tipo | Exemplo | Notas |
|---|---|---|---|
| `Data de Autuação` | str | `15/01/2024` | |
| `Data Autuação (-5 anos)` | str | `15/01/2019` | Marco prescricional |
| `Data da Audiência de Instrução` | str | `07/06/2024` | |
| `Data Limite Entrega Laudo` | str | `17/05/2024` | |
| `Data Limite Impugnação` | str | `30/06/2024` | |

#### Local (2 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Endereço para Perícia` | str | `Rua Marcos Lopes, 233, Vila Nova Conceição` |
| `Cidade` | str | `São Paulo` |

#### Quesitos (4 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Quesitos Reclamante` | str | `1) Pergunta...\n2) ...` |
| `Quesitos Reclamada` | str | (idem) |
| `Quesitos Juízo` | str | (idem) |
| `Quesitos` | str | Texto unificado (legacy) |

#### Honorários e Sentença (6 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Sentença Encontrada` | bool | `True`/`False` |
| `Data da Sentença` | str | `04/07/2024` |
| `Honorários` | str | `R$ 3.500,00` |
| `Pagador Honorários` | str | `Reclamada` ou `União` |
| `Resultado Perícia` | str | `Procedente`/`Improcedente`/`Parcial` |
| `Data Previsão Pagamento` | str | `04/01/2025` |

#### Pessoas (3 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Advogados` | list | `[{nome, oab, parte}, ...]` |
| `Assistentes Técnicos` | list | `[{nome, parte}, ...]` |
| `Juiz` | str | `Daniela Mori` |

#### Contatos (3 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Emails` | str | `joao@x.com; maria@y.com` (legacy: separadas por `; `) |
| `Email Reclamante` | str | Único, dedicado |
| `Telefones` | dict | `{reclamante: '11999...', advogado: ...}` |

#### Outros (3 campos)

| Campo | Tipo | Exemplo |
|---|---|---|
| `Valor da Causa` | str | `R$ 322.490,65` |
| `EPIs Fornecidos` | list | `[{ca: '12345', tipo: 'protetor auricular'}, ...]` |
| `multi_perito` | bool | Há múltiplos peritos no processo? |

#### Metadata (8 campos — operacionais)

| Campo | Tipo | Significado |
|---|---|---|
| `campos_faltando` | list | Lista dos campos críticos vazios |
| `campos_recuperados_llm` | list | Quais campos vieram do LLM fallback |
| `alertas_validacao` | list | Alertas de qualidade (vazio = ok) |
| `peritos_no_processo` | list | Lista de todos os peritos detectados |
| `perito_tipo` | str | `INSALUBRIDADE`/`PERICULOSIDADE`/`DOENÇA` |
| `_contexto` | dict | `{trt, vara, juiz}` para learning |
| `campo_origem` | dict | `{campo: 'extraction'/'llm'/'base_matcher'}` |
| `doc_ids_processados` | list | Hashes dos documentos consumidos |

---

## 5. API Python (uso programático)

### 5.1 API principal

```python
from extrator.extract_final import process_file, process_file_incremental

# Extração completa (full)
result: dict = process_file(
    base_name='Processo_1234567-89.2024.5.02.0001',  # sem .txt
    perito_name='Anna Paula Marsiglia'                # opcional
)

# Extração incremental (só docs novos vs Supabase)
result_or_none = process_file_incremental(
    base_name='Processo_1234567-89.2024.5.02.0001',
    perito_name='Anna Paula Marsiglia'
)
# result_or_none é None se nada novo desde última extração
```

### 5.2 Wrapper safe (para batch / multiprocessing)

```python
from extrator.extract_final import _safe_process

# Garante que falhas viram dict {_erro: True} em vez de exception
result = _safe_process('Processo_X')
if result.get('_erro'):
    print(f"Falhou: {result['_erro_tipo']} - {result['_erro_msg']}")
```

### 5.3 Extractors individuais (uso fino)

```python
from extrator.extractors.capa import extract_cover
from extrator.extractors.ata import extract_ata
from extrator.extractors.emprego import extract_employment, extract_ctps
from extrator.extractors.agentes import extract_agents
from extrator.extractors.empresa import extract_cnpj

# Use quando você precisa só de uma parte
text = open('Processo_X.txt').read()
cover = extract_cover(text[:50000])
print(cover['reclamante'], cover['reclamada'])

emp = extract_employment(text, reclamada_name=cover['reclamada'])
print(emp['data_admissao'], emp['data_demissao'])

agents = extract_agents(peticao_text=text[:80000], ppp_text='', buscar_insal=True, buscar_peric=True)
print(agents['insalubridade'])
```

### 5.4 Validação isolada

```python
from extrator.extractors._validation import validate_result, validate_cnpj_checksum

# Validar dict já extraído
alertas = validate_result(result)
if alertas:
    print(f"{len(alertas)} alertas:", alertas)

# Validar CNPJ
ok = validate_cnpj_checksum('12.345.678/0001-95')  # bool
```

### 5.5 Segmentação PJe

```python
from extrator.extractors._pje_segments import (
    read_full,            # tuple(text, mode)
    parse_sumario,        # dict{doc_id: tipo}
    split_by_documents,   # dict{tipo: texto}
    cat_tipo,             # str → tipo (peticao/ata/...)
)

text, mode = read_full('Processo_X')          # mode='full' ou 'legacy'
id_map = parse_sumario(text)
segments = split_by_documents(text, id_map)
# segments tem chaves: capa, peticao, ata, intimacao, ppp, contestacao, despacho
```

---

## 6. CLI (uso operacional)

### 6.1 Extração

```bash
# Da raiz Motores/atual/

# Processar todos os TXTs novos (incremental)
PYTHONPATH=. python3 -m extrator.extract_final

# Reprocessar TUDO (overwrite results.json)
PYTHONPATH=. python3 -m extrator.extract_final --all

# Processar 1 arquivo específico
PYTHONPATH=. python3 -m extrator.extract_final --file 1000023-34

# Filtrar por perito
PYTHONPATH=. python3 -m extrator.extract_final --all --perito "Anna Paula"
```

### 6.2 Pipeline completo (PDF → Supabase)

```bash
# Da raiz do workspace do perito (onde existe Dados/ e Base_Pericias.xlsx)
bash Motores/atual/extrator/run_pipeline.sh Dados/pdf_novos/

# Faz: pdftotext → extract_final → create_supabase
```

### 6.3 Quality report

```bash
# Visão geral
PYTHONPATH=. python3 -m extrator.scripts.quality_report

# Filtrar por TRT ou vara
PYTHONPATH=. python3 -m extrator.scripts.quality_report --trt TRT15
PYTHONPATH=. python3 -m extrator.scripts.quality_report --vara "AJUDE"

# Output markdown (para colar em PR/issue)
PYTHONPATH=. python3 -m extrator.scripts.quality_report --md > report.md
```

### 6.4 Benchmark

```bash
# Mede tempo médio de processamento
PYTHONPATH=. python3 -m extrator.scripts.bench_extrator

# Salva baseline (após otimização)
PYTHONPATH=. python3 -m extrator.scripts.bench_extrator --save
```

### 6.5 Auto-aprendizado

```bash
# Detecta correções do usuário no Supabase e gera patterns aprendidos
# Dry-run (só lista, não aplica)
PYTHONPATH=. python3 extrator/learning_loop.py --dry-run

# Aplicar
PYTHONPATH=. python3 extrator/learning_loop.py --trt TRT2

# Patterns ficam salvos em extrator/trt/pattern_matrix.json
```

### 6.6 Vara monitor

```bash
# Lista varas em produção com taxa de erro
PYTHONPATH=. python3 -m extrator.vara_monitor --report

# Só varas que precisam de extractor especializado
PYTHONPATH=. python3 -m extrator.vara_monitor --candidates

# Gera skeleton de novo extractor
PYTHONPATH=. python3 -m extrator.vara_monitor --skeleton "89ª Vara"
```

---

## 7. Validação e qualidade

### 7.1 Alertas automáticos (em cada extração)

`validate_result()` verifica 9 condições e popula `result['alertas_validacao']`:

| # | Verificação | Exemplo de alerta |
|---|---|---|
| 1 | CNPJ checksum inválido | `CNPJ inválido: 00.000.000/0001-00` |
| 2 | Admissão > Demissão | `Admissão (15/03/2024) posterior à demissão (10/12/2023)` |
| 3 | Cargo = Reclamante | `Cargo parece ser nome do reclamante: 'João Silva'` |
| 4 | Número CNJ incompleto | `Número incompleto: 1000023` |
| 5 | Autuação no futuro | `Data de autuação no futuro: 15/01/2030` |
| 6 | Vara com OCR suspeito | `Vara com OCR suspeito: '89ª Vara do ej Trabalho'` |
| 7 | Cargo muito longo / genérico | `Cargo genérico: 'reclamante'` |
| 8 | Pedido vs agentes incoerente | `Pedido inclui Insalubridade mas agentes não foram detectados` |
| 9 | Endereço muito curto | `Endereço para perícia muito curto: 'Rua A'` |

### 7.2 Suite de testes (39 tests)

```bash
cd Motores/atual
python3 -m unittest discover -s extrator/tests
# Ran 39 tests in 4.2s — OK
```

**Tipos:**

- **34 unit** (`test_tier1_regression.py`) — patterns isolados, sintéticos, <200ms
- **5 E2E golden** (`test_golden_anchors.py`) — `process_file` integrado em 5 processos âncora, hash-comparado

### 7.3 Pre-commit hook (instalado por escolha)

```bash
# Ativa hook que roda testes antes de cada commit
git config core.hooksPath .githooks

# Bypass pontual (só se REALMENTE necessário)
git commit --no-verify
```

### 7.4 Atualizar golden após mudança intencional

```bash
cd Motores/atual
PYTHONPATH=. python3 -m extrator.tests.test_golden_anchors --update
```

### 7.5 Quality report (visibilidade do batch)

Output exemplo:

```
Quality Report — 168 processos

Resumo
  Contratos vigentes: 30
  Bugs reais de Data Demissão: 0
  Alertas: 7

Cobertura por TRT
  TRT2     167 processos  avg vazios: 0.5
  TRT15      1 processos  avg vazios: 3.0

Top 15 varas...
Top 20 processos com mais campos faltando...
Anomalias detectadas...
```

---

## 8. Edge cases e limitações

### 8.1 OCR corrompido (CNPJ)

**Sintoma:** CNPJ com 11-13 dígitos em vez de 14.
**Causa:** OCR cortou dígitos do PDF.
**Atual:** Extrator não tenta reconstruir; `CNPJ Reclamada` fica vazio.
**Workaround:** Re-OCR com Tesseract melhor, ou consulta à Receita Federal pelo nome (não implementado).

### 8.2 Varas 4.0 (telepresenciais)

**Comportamento:** Núcleos virtuais (`AJUDE 4.0`, `1º Núcleo de Justiça 4.0`) têm formato diferente: ATA não tem `Pedido:` explícito; pedido vem em headers `DO ADICIONAL DE INSALUBRIDADE` na petição.
**Solução:** `vara_4_0.py` detecta e faz upgrade do pedido. Endereço vira `Perícia telepresencial: <link Meet>`.

### 8.3 Contratos vigentes

**Comportamento:** `Data de Demissão = ''` + `Contrato Vigente = True` significa contrato em curso (não bug).
**Detecção:** CTPS Digital com linha `DD/MM/YYYY - Aberto` OU patterns "ainda trabalha", "atualmente exerce", "contrato vigente", "requer rescisão indireta" (pendente de decisão judicial).

### 8.4 TXTs muito grandes (>10MB)

**Tempo médio:** 1-7s. P95: 7s para TXT de 21MB.
**Memória:** Carrega TXT inteiro; ~200MB pico para TXT de 25MB.
**Performance crítica?** O batch usa `multiprocessing.Pool` com 6 workers — 168 processos em ~30s.

### 8.5 Multi-perito

**Comportamento:** Quando há vários peritos nomeados, `peritos_no_processo` lista todos. `Perito Responsável` é o que bate com `--perito`.
**Filtro de tipo:** Se `perito_tipo` indica "DOENÇA", o extractor pula campos de insalubridade/periculosidade (perito de outra área extrai).

### 8.6 LLM fallback

**Quando dispara:** apenas para campos específicos (`Insalubridade`, `Cargo`, `Data de Admissão`) e quando estão vazios após regex.
**Custo:** ~$0.005/processo afetado. **Apenas 4% dos processos disparam.**
**Modelo:** Claude Haiku (configurável em `config.py`).
**Disable:** Não setar `ANTHROPIC_API_KEY`.

### 8.7 Performance de I/O

- **CTPS Digital** pode estar em char >1M (anexo nas últimas páginas). Extractor tem fallback com `DATA DE ADMISSÃO` / `DATA DO DESLIGAMENTO` em texto completo.
- **TRCT eSocial** idem.

---

## 9. Como integrar (cenários)

### 9.1 Cenário A: API REST (FastAPI/Flask)

```python
# api.py
from fastapi import FastAPI, UploadFile
import subprocess, tempfile
from pathlib import Path
import sys
sys.path.insert(0, '/path/to/Motores/atual')
from extrator.extract_final import process_file

app = FastAPI()

@app.post('/extract')
async def extract(pdf: UploadFile):
    # Salvar PDF temp
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as f:
        f.write(await pdf.read())
        pdf_path = Path(f.name)

    # Converter para TXT (em pasta esperada)
    base_name = pdf.filename.replace('.pdf', '')
    txt_path = Path('/path/to/Motores/atual/extrator/Dados/txt') / f'{base_name}.txt'
    subprocess.run(['pdftotext', '-layout', str(pdf_path), str(txt_path)], check=True)

    # Extrair (cwd precisa estar em extrator/)
    import os
    old_cwd = os.getcwd()
    os.chdir('/path/to/Motores/atual/extrator')
    try:
        result = process_file(base_name, perito_name='')
    finally:
        os.chdir(old_cwd)

    return result   # JSON automático
```

### 9.2 Cenário B: Worker em fila (RQ/Celery)

```python
# worker.py
from rq import Queue, Worker
from redis import Redis
import sys, os
sys.path.insert(0, '/path/to/Motores/atual')

def extract_task(base_name: str, perito: str = ''):
    os.chdir('/path/to/Motores/atual/extrator')
    from extrator.extract_final import _safe_process
    return _safe_process(base_name)

# Enfileirar
queue.enqueue(extract_task, 'Processo_X', perito='Anna Paula')
```

### 9.3 Cenário C: CLI subprocess (linguagem qualquer)

```bash
# Da raiz Motores/atual
PYTHONPATH=. python3 -m extrator.extract_final --file <NUMERO>
# Output: incrementa Dados/json/results.json
# Lê: cat Dados/json/results.json | jq '.[] | select(.Arquivo | contains("X"))'
```

### 9.4 Cenário D: Pipeline completo (PDF → DOCX laudo)

```python
import os, sys, subprocess
sys.path.insert(0, '/path/to/Motores/atual')

# 1. Converter PDF → TXT (pdftotext)
subprocess.run(['pdftotext', '-layout', 'in.pdf', 'extrator/Dados/txt/Processo_X.txt'])

# 2. Extrair (mesmo cwd)
os.chdir('/path/to/Motores/atual/extrator')
from extrator.extract_final import process_file
data = process_file('Processo_X')

# 3. Salvar no Supabase
from database.supabase_client import upsert_processo
upsert_processo(data)

# 4. (Após perícia/checklist preenchido)
# Gerar pré-laudo DOCX
from laudo.gerar_pre_laudo_v7 import main as gerar_laudo
sys.argv = ['gerar_pre_laudo', 'NUMERO_PROCESSO', '--perito', 'Anna Paula']
gerar_laudo()
# Output: Pre_Laudos/Pre-Laudo_<NUMERO>.docx
```

### 9.5 Pontos de atenção comuns

- **CWD obrigatório:** `process_file` lê `Dados/txt/{nome}.txt` relativo ao CWD. Sempre `os.chdir('Motores/atual/extrator')` antes.
- **PYTHONPATH:** `extrator` precisa estar importável. Use `pip install -e .` na raiz `Motores/atual` OU adicione ao `sys.path`.
- **Encoding:** TXTs sempre UTF-8. PDFs com caracteres especiais → garanta que `pdftotext` use `-enc UTF-8`.

---

## 10. Operação e monitoramento

### 10.1 Logs

Todos os módulos usam `logging.getLogger('smartflow.extractor')`. Configurar em `config.py`:

```python
import logging
log = logging.getLogger('smartflow.extractor')
log.setLevel(logging.INFO)
```

### 10.2 Telemetria (Supabase)

Tabela `usage_logs` registra cada chamada LLM:
- `module`: `extract_llm`, `epi_vision`, `honorarios_llm`, etc.
- `tokens_input`, `tokens_output`, `cost_usd`
- `numero_processo`, `campo`, `duration_ms`

Query exemplo:
```sql
SELECT module, AVG(cost_usd) as avg_cost, COUNT(*) as calls
FROM usage_logs
WHERE created_at > NOW() - INTERVAL '7 days'
GROUP BY module;
```

### 10.3 Custos atuais (referência 2026-04-25)

| Operação | Tempo médio | Custo médio |
|---|---|---|
| Extração regex pura (96% dos casos) | 0.8s | $0 |
| Extração + LLM fallback (4%) | 2.4s | $0.005 |
| Pipeline batch (168 processos, 6 workers) | ~30s | <$0.05 |
| Pré-laudo completo (DOCX) | 30-60s | $0.05-0.15 |

Custo amortizado por processo: **~$0.0003 (R$ 0.0015)**.
Para 1000 processos/mês: **~R$ 1.50/mês**.

### 10.4 Monitoramento de regressões

Ao fazer mudança no código:
```bash
# 1. Rodar suite
python3 -m unittest discover -s extrator/tests
# 39/39 OK?

# 2. Rodar quality report comparativo
# Salvar relatório antes:
PYTHONPATH=. python3 -m extrator.scripts.quality_report > before.txt

# Após mudança + batch:
PYTHONPATH=. python3 -m extrator.extract_final --all
PYTHONPATH=. python3 -m extrator.scripts.quality_report > after.txt
diff before.txt after.txt

# 3. Rodar bench (se tocou em hot path)
PYTHONPATH=. python3 -m extrator.scripts.bench_extrator
```

---

## 11. Como adicionar novo TRT/Vara

### 11.1 TRT novo (ex: TRT3)

1. **Adicionar processos** de teste em `Dados/txt/` (mínimo 5-10).
2. **Rodar batch:** `--all`
3. **Verificar quality report** filtrado: `--trt TRT3`
4. **Identificar gaps:** se vários processos têm o mesmo campo vazio, é candidato a regex específico.
5. **Adicionar pattern** no extractor temático correspondente:
    - Datas → `extractors/emprego.py` ou `extractors/ata.py`
    - Reclamada → `extractors/capa.py`
    - Etc.
6. **Adicionar teste** em `tests/test_tier1_regression.py`
7. **Atualizar golden** se mudou comportamento de processos âncora:
   `python3 -m extrator.tests.test_golden_anchors --update`

### 11.2 Vara especializada (ex: nova vara virtual)

1. **Detecção:** `vara_monitor.py` revela varas com taxa de erro alta.
   ```bash
   PYTHONPATH=. python3 -m extrator.vara_monitor --candidates
   ```
2. **Skeleton:** auto-gera arquivo de extractor especializado.
   ```bash
   PYTHONPATH=. python3 -m extrator.vara_monitor --skeleton "Nome da Vara"
   # Cria extrator/extractors/vara_NOME.py
   ```
3. **Implementar `is_NOME(text)` e `extract_NOME(text)`** no skeleton.
4. **Registrar** em `extract_final.py` como override (ver `vara_4_0.py` como exemplo).

### 11.3 Auto-aprendizado de patterns

Quando o usuário corrige campos no Supabase:
- `extraction_corrections` registra a correção.
- `learning_loop.py` (manual ou cron) detecta divergências e gera patterns.
- Patterns ficam em `trt/pattern_matrix.json` e são consumidos automaticamente em runtime.

```bash
# Rodar 1x por semana via cron, por exemplo
0 2 * * 0 cd /path/Motores/atual && PYTHONPATH=. python3 extrator/learning_loop.py
```

---

## 12. Pitfalls — o que NÃO mudar

### 12.1 ❌ NÃO refatorar `process_file()` em sub-funções

A função tem 612 linhas mas é o **orquestrador**. Cada bloco depende dos anteriores (cover → ata → emprego → agentes → quesitos → cidade → validação). Quebrar em "etapas" tornou-se mais complexo (testado em sessão anterior).

### 12.2 ❌ NÃO mudar a janela de busca de "insalubridade" para algo menor

`extract_agents()` busca em `text + 8000 chars`. Se reduzir, perde casos onde "insalubridade" aparece em CCT no início do PPP e os agentes listados no laudo técnico estão a 100k chars de distância.

### 12.3 ❌ NÃO permitir LLM em campos onde regex funciona

Custo desnecessário. LLM só dispara em `_try_llm_fallback` para campos críticos vazios após regex.

### 12.4 ❌ NÃO sobrescrever `Pedido (Ata de Audiência)` com texto da petição

Para TRT2, a ATA é source-of-truth. A petição é o que a parte pediu, não o que foi deferido. Exceção: varas 4.0 onde ATA não tem `Pedido:` — aí o pedido inline é detectado via `_extract_pedido_inline()` em `vara_4_0.py`.

### 12.5 ❌ NÃO confiar em data extraída sem `validate_result()`

Sanitização de `dem < adm` está no orquestrador (`extract_final.py`). Se chamar `extract_employment()` direto, é responsável por essa checagem.

### 12.6 ❌ NÃO commitar `Dados/`, `bench_baseline.json`, `golden_*.json`

Tudo gitignored. Contém dados privados (nomes, CNPJs, processos reais).

### 12.7 ✅ FAZER ao adicionar pattern novo

```python
# 1. Adicionar pattern em extractors/X.py
# 2. Adicionar teste sintético em tests/test_tier1_regression.py
# 3. Rodar suite: python3 -m unittest ...
# 4. Rodar batch: --all
# 5. Verificar com quality_report que não regrediu
# 6. Atualizar golden se aplicável
```

---

## Referências

- **Memória do projeto:** `/Users/guilhermenunes/.claude/projects/.../memory/MEMORY.md` (regras de domínio TRT2, agentes, formatos)
- **Arquitetura geral:** `Motores/atual/docs/ARQUITETURA.md`
- **Roadmap refactor:** `Motores/atual/docs/REFACTOR_ROADMAP.md`
- **Skill domínio:** `/Users/guilhermenunes/.claude/skills/skills/anthropic-skills/judicial-pericias`

## Histórico de evolução

- **v1**: Excel + scripts ad-hoc
- **v2**: extract_final.py monolítico (4505 linhas)
- **v3**: Modularização inicial em `extractors/`
- **v4**: Supabase, RAG, LLM fallback, multi-perito
- **v4.5 (2026-04-25)**: Auditoria completa
  - extract_final: 4505 → 1100 linhas
  - 14 módulos temáticos
  - 39 testes (34 unit + 5 E2E)
  - Pre-commit hook
  - Quality report
  - Bench de performance
  - Golden anchors test
  - 9 alertas de validação
  - Auto-learning ativado (bug fix em `learning_loop`)
- **v4.6 (2026-04-29)**: Módulo `relatorio_epi` (apartado, pago sob demanda)
  - DOCX + JSON com 4 seções (estilo do checklist do perito)
  - Matriz Agente → EPI baseada em NR-15/16 (6 agentes principais)
  - Crawler demand-driven para enriquecer CAs (consultaca.com)
  - Detecção automática de CAs vencidos (validade legal)
  - Análise temporal de cobertura (períodos descobertos)
  - Persistência completa: tabela `relatorios_epi` + Storage bucket
  - 66 testes (39 extrator + 27 relatorio_epi)
  - Documentação completa em `relatorio_epi/INTEGRATION.md`

## Para o agente AI auxiliar

Quando ajudar a integrar este sistema em outro código:

1. **Sempre use `process_file()` ou `_safe_process()`** como entry point único.
2. **Garanta CWD em `extrator/`** antes de chamar.
3. **Trate o output como dict com 56 campos**, todos opcionais (podem vir vazios).
4. **Verifique `result.get('alertas_validacao', [])`** para mostrar avisos ao usuário.
5. **Verifique `result.get('_erro')`** se usar `_safe_process` — significa falha, não dados.
6. **Não tente recriar regex aqui** — eles foram calibrados em 168 processos reais. Reutilize as funções existentes.
7. **Para integrações com frontend**, o JSON retornado é serializável diretamente (todos os tipos são JSON-compatíveis).
8. **Para erros**, prefira mensagens claras baseadas em `_erro_msg` + lista de `campos_faltando`.

---

**Pergunta?** Documento mantido em `Motores/atual/extrator/INTEGRATION.md`. Última atualização: 2026-04-25.
