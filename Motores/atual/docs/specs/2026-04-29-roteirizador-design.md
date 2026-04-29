# Roteirizador — Design Spec

- **Data:** 2026-04-29
- **Status:** Draft (aguarda revisão do perito antes do plano de implementação)
- **Owner:** Guilherme Nunes
- **Brainstorm:** Conversa de 2026-04-29 (Stitch + ExpertFlow atual)

---

## 1. Sumário

O Roteirizador é a tela do ExpertFlow onde o perito **monta a rota de perícias de um dia**: seleciona N processos da fila de Agendamento, define data/ordem/horários, salva a rota (que insere registros em `pericias` e dispara a transição automática `agendamento → pericia`) e dispara os e-mails de notificação às partes — individualmente ou em massa.

Esta spec consolida decisões tomadas no brainstorm e propõe um upgrade incremental sobre o que já existe: mantém o **modo Painel** atual (lista plana com data/hora inline) como entry rápido e cria um **modo Rota** rico (drag, timeline, auto-empilhamento, envio em massa) + **Rotas Salvas** (histórico).

## 2. Contexto

### 2.1 O que já existe no ExpertFlow (URL: `/roterizador`)

- Menu lateral com item **Roteirizador**
- Modo **Painel** — stats cards (Aguardando agendamento / Com data definida / Prazo urgente ≤7 dias), lista de processos em fase `agendamento` com campos `Data` + `Horário` + botão `+ Rota` inline
- Modo **Rota** — duas colunas: "Rota do dia" (esquerda) com botão **Abrir no Google Maps**; "Endereço de Partida" + lista de perícias do dia (direita)
- Endereço de partida persistido em **localStorage** (não cross-device)
- Card de processo individual em fase `agendamento` tem seção **E-mail de Agendamento** com textarea de destinatários e botão "Enviar E-mail de Agendamento" funcional (envio direto)

### 2.2 Estado relevante do backend (SmartFlow)

- Máquina de fases em `Motores/atual/database/fases.py` — quando `pericias.data_pericia` é setada, fase deriva automaticamente para `pericia` ([fases.py:179-181](../../database/fases.py))
- Tabelas Supabase relevantes: `processos`, `pericias`, `peritos`, `advogados`, `assistentes`
- Nenhuma tabela/módulo de rota existe hoje
- Nenhum sistema de SMTP/Gmail novo precisa ser construído — envio per-process já funciona

## 3. Decisões consolidadas

| # | Decisão |
|---|---|
| 1 | Rota = 1 dia (`UNIQUE(perito_id, data)`) |
| 2 | Ordenação: agrupar por cidade automaticamente; dentro de cada cidade, perito arrasta. Sem geocoding. |
| 3 | Horários: auto-empilhar (`start_time + N×(duracao_padrao + buffer_padrao)`); perito pode editar slot individual |
| 4 | Sem geocoding. Mantém botão **Abrir no Google Maps** com URL de waypoints (endereços brutos) |
| 5 | Sem cálculo de km/custo automático no MVP. Substituir por contador honesto: "**N cidades · X paradas · término ~HH:MM**" |
| 6 | Tipos de perícia suportados: **Insalubridade** e **Periculosidade** apenas |
| 7 | `endereco_partida` migra de localStorage → coluna em `peritos` (cross-device) |
| 8 | Botão **Salvar Rota** = confirmar (insere `pericias` rows, dispara fase=pericia, status='confirmada'). Botão paralelo **Salvar Rascunho** = persiste a rota com `status='draft'` sem inserir `pericias`. |
| 9 | Adicionar parada nova vai pro **fim** da lista (perito arrasta se quiser reordenar) |
| 10 | E-mail mantém envio per-process (já funciona) **+** adiciona "Envio em Massa" dentro do Roteirizador |
| 11 | Badge "Prazo: < 7 dias" usa **`processos.data_limite`** (campo explícito a ser adicionado) |
| 12 | Estrutura: **híbrida** — Painel (mantém) + Rota (upgrade rico) + Rotas Salvas (nova) |

## 4. Modelo de Dados

### 4.1 Tabelas novas

```sql
-- Rota = um dia de perícias planejadas pelo perito
CREATE TABLE rotas (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    perito_id UUID NOT NULL REFERENCES peritos(id) ON DELETE CASCADE,
    data DATE NOT NULL,
    hora_inicio TIME NOT NULL DEFAULT '09:00',
    duracao_padrao_min INT NOT NULL DEFAULT 60,
    buffer_padrao_min INT NOT NULL DEFAULT 30,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'confirmada', 'concluida', 'cancelada')),
    observacoes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX idx_rotas_perito_data ON rotas(perito_id, data);
CREATE INDEX idx_rotas_perito_status ON rotas(perito_id, status);

-- Parada = um processo dentro de uma rota
CREATE TABLE rota_paradas (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    rota_id UUID NOT NULL REFERENCES rotas(id) ON DELETE CASCADE,
    processo_id UUID NOT NULL REFERENCES processos(id),
    ordem INT NOT NULL,
    hora_inicio TIME,
    hora_fim TIME,
    status_parada TEXT NOT NULL DEFAULT 'rascunho'
        CHECK (status_parada IN ('rascunho', 'email_enviado', 'confirmada', 'realizada', 'remarcada', 'cancelada')),
    observacoes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX idx_paradas_rota_processo ON rota_paradas(rota_id, processo_id);
CREATE INDEX idx_paradas_processo ON rota_paradas(processo_id);
CREATE INDEX idx_paradas_rota_ordem ON rota_paradas(rota_id, ordem);
```

### 4.2 Mudanças em tabelas existentes

```sql
-- Endereço de partida do perito (migrar de localStorage)
ALTER TABLE peritos ADD COLUMN IF NOT EXISTS endereco_partida TEXT;

-- Data limite explícita por processo (dispara badge URGENTE)
ALTER TABLE processos ADD COLUMN IF NOT EXISTS data_limite DATE;
COMMENT ON COLUMN processos.data_limite IS
    'Data limite definida pelo perito ou juiz. Usada para calcular urgência no Roteirizador (≤7 dias = urgente).';
CREATE INDEX IF NOT EXISTS idx_processos_data_limite ON processos(data_limite) WHERE data_limite IS NOT NULL;
```

### 4.3 Migration

Arquivo: `Motores/atual/database/migrations/2026-04-29-roteirizador.sql` — combina todos os DDLs acima em um único script idempotente.

## 5. Backend (Python)

Módulo novo em `Motores/atual/rota/`:

```
rota/
├── __init__.py           # exports públicos
├── modelo.py             # CRUD rotas + paradas (camada Supabase)
├── elegibilidade.py      # lista processos com fase='agendamento', filtros
├── ordenacao.py          # agrupa por cidade + auto-empilha horários
├── confirmacao.py        # confirma rota → insere pericias → fase auto-deriva
├── email_lote.py         # envio em massa (loop sobre paradas, reusa email per-process)
└── cli.py                # CLI mínima pra debug e backfill
```

### 5.1 API pública (rascunho)

```python
# modelo.py
def criar_rota(perito_id: str, data: date, **defaults) -> str  # retorna rota_id
def adicionar_parada(rota_id: str, processo_id: str, ordem: Optional[int] = None) -> str
def remover_parada(parada_id: str) -> bool
def reordenar_paradas(rota_id: str, paradas_ordenadas: list[str]) -> bool
def listar_rotas(perito_id: str, status: Optional[str] = None) -> list[dict]
def get_rota_detalhada(rota_id: str) -> dict  # rota + paradas + processos

# elegibilidade.py
def listar_elegiveis(perito_id: str, filtros: dict) -> list[dict]
    # filtros: cidade, vara, urgencia ('todos'|'urgente'|'proximo'), tipo

# ordenacao.py
def agrupar_por_cidade(paradas: list[dict]) -> list[dict]
def auto_empilhar_horarios(paradas: list[dict], hora_inicio: time, duracao_min: int, buffer_min: int) -> list[dict]

# confirmacao.py
def confirmar_rota(rota_id: str) -> dict
    # para cada parada: UPSERT em pericias(processo_id, data_pericia, hora_inicio)
    #   - chave de conflito: (processo_id) — uma perícia ativa por processo
    #   - se já existe e a data/hora mudou, UPDATE; senão no-op
    # update status_parada='confirmada' (e-mail vira passo separado em email_lote)
    # update status='confirmada' na rota
    # fase=pericia deriva sozinha em fases.py após o INSERT/UPDATE em pericias

# email_lote.py
def enviar_em_lote(rota_id: str, parada_ids: list[str], destinatarios_por_parada: dict[str, list[str]]) -> dict
```

### 5.2 Princípios

- Idempotente: confirmar rota duas vezes não duplica `pericias` (UPSERT por `(processo_id, data_pericia)`)
- Não toca `fases` diretamente — deixa derivação automática rodar
- Falhas parciais no envio em massa não revertem a rota (rota já foi confirmada e perícia agendada; e-mail é ortogonal)

## 6. Frontend (Next.js — expertflow-tau)

### 6.1 Tela "Painel" (manter atual com 2 ajustes)

Mantém estrutura atual. Mudanças mínimas:

- Coluna **Data limite** nova ao lado do prazo (lê `processos.data_limite`)
- Botão `+ Rota` muda comportamento: ao clicar, **vai pro modo Rota** com aquele processo já adicionado (em vez de só marcar visualmente)

### 6.2 Tela "Rota" (upgrade rico)

Layout (referência: mockup Stitch — Step 2):

```
┌──────────────────────────────────────────────────────────┐
│ Roteirizador                       [Painel] [Rota] [Rotas Salvas]│
├──────────────────────────────────────────────────────────┤
│ [Endereço Partida] [Data] [Saída 09:00] [Duração 1h] [Buffer 30min]
├──────────────────────────────────────────────────────────┤
│ Início: <endereço partida> · 3 paradas · Término ~12:30  │
│                                                            │
│ [⋮] [09:30] ┌─ Proc 1 — Empresa A — São Paulo            │
│             │  [Insalubridade] [URGENTE: 5 dias]          │
│             │                                             │
│ [⋮] [11:00] ┌─ Proc 2 — Empresa B — Barueri              │
│             │  [Periculosidade] [Prazo: 12 dias]          │
│             │                                             │
│ [⋮] [12:30] ┌─ Proc 3 — Empresa C — Alphaville           │
│             │  [Periculosidade] [Prazo: 20 dias]          │
│                                                            │
│ [Abrir no Google Maps]                                    │
│                                                            │
│ ─── Perícias Disponíveis (N) ───────────────────────────  │
│ [filtro: cidade] [filtro: vara] [só urgentes]            │
│ Proc X — Empresa Y — Lapa SP — [+ Adicionar à Rota]      │
│ Proc Z — Empresa W — Osasco — [+ Adicionar à Rota]       │
│                                                            │
│         [Limpar Rota]  [Salvar Rascunho]  [Salvar Rota →] │
└──────────────────────────────────────────────────────────┘
```

**Componentes:**
- **Header bar**: 5 campos editáveis inline (Endereço Partida / Data / Saída / Duração / Buffer)
- **Resumo**: "N cidades · M paradas · término ~HH:MM" (sem km, sem custo)
- **Lista de paradas**: cards verticais com drag handle, chip de horário editável, badges de tipo/urgência. Reordenar recalcula horários (auto-empilhamento)
- **Botão "Abrir no Google Maps"**: monta URL `https://www.google.com/maps/dir/?api=1&origin={partida}&waypoints={end1}|{end2}|...` com endereços brutos
- **Seção "Perícias Disponíveis"** logo abaixo: pool filtrável; clique em `+ Adicionar à Rota` empurra pro fim da lista
- **3 botões no rodapé**:
  - **Limpar Rota** — remove todas as paradas (status volta a draft, paradas deletadas)
  - **Salvar Rascunho** — persiste a rota atual com `status='draft'`, sem inserir `pericias`
  - **Salvar Rota →** — confirma: insere `pericias`, fase auto-deriva, status='confirmada', avança pra tela de envio em massa

**Salvar Rota dispara modal** "Confirmar agendamento de N perícias?" com lista resumida e dois botões: "Voltar" / "Confirmar e ir para envio".

### 6.3 Tela "Envio em Massa" (acessada após Salvar Rota)

```
┌──────────────────────────────────────────────────────────┐
│ Rota 03/05/2026 — 3 perícias agendadas                   │
├──────────────────────────────────────────────────────────┤
│ ☑ Proc 1 — Empresa A                                     │
│   Destinatários: [adv-autor@ex.com, adv-reu@ex.com, RH@a.com]│
│   [Editar destinatários] [Pré-visualizar e-mail]         │
│                                                            │
│ ☑ Proc 2 — Empresa B                                     │
│   Destinatários: [...]                                    │
│   [...]                                                    │
│                                                            │
│ ☐ Proc 3 — Empresa C                                     │
│   ⚠ Sem destinatários cadastrados — preencher antes      │
│                                                            │
│         [Pular este passo]  [Enviar e-mails selecionados] │
└──────────────────────────────────────────────────────────┘
```

- Pré-popula destinatários a partir de `advogados` + `assistentes` ligados ao processo
- Cada linha tem checkbox (default ligado se tem destinatários)
- Botão "Enviar e-mails selecionados" dispara loop sequencial (mesmo backend do per-process)
- Pula com sucesso parcial (relatório no fim: "3 enviados, 0 falharam, 1 pulado")

### 6.4 Tela "Rotas Salvas" (nova)

Listagem simples:

```
Rotas Salvas
─────────────────────────────────────────────────
03/05/2026 — Confirmada — 3 paradas — São Paulo, Barueri, Alphaville
26/04/2026 — Concluída — 5 paradas — Itapevi, Cajamar, Osasco
12/04/2026 — Cancelada — 2 paradas — Embu das Artes, Cotia
```

Comportamento ao clicar:

| Status da rota | Ação ao abrir |
|---|---|
| `draft` | Reabre em modo edição (continua de onde parou) |
| `confirmada` | Modo edição com aviso "Esta rota já agendou perícias — alterações vão atualizar `pericias`" |
| `concluida` / `cancelada` | Somente leitura (histórico) |

Útil pra:
- Conferir o que foi feito
- Reabrir uma rota draft
- Ver histórico pra cobrança/contagem de visitas

## 7. Fluxo end-to-end

```
Perito acumula 5+ processos em fase 'agendamento'
         │
         ▼
Abre Roteirizador → modo Painel (visão geral)
         │
         ▼
Clica + Rota num processo → vai pro modo Rota com ele já adicionado
         │
         ▼
Define data/hora-início/duração/buffer no header
         │
         ▼
Adiciona mais processos via "Perícias Disponíveis"
         │
         ▼
Sistema agrupa por cidade automaticamente + empilha horários
         │
         ▼
Perito arrasta paradas / edita slots individuais se quiser
         │
         ▼
[Opcional] Abre no Google Maps pra conferir trajeto externo
         │
         ▼
Clica "Salvar Rota" → modal de confirmação
         │
         ▼
Backend: INSERT em pericias por parada + update status rota='confirmada'
         │  (fase de cada processo deriva automaticamente para 'pericia')
         ▼
Tela Envio em Massa abre
         │
         ▼
Perito revisa destinatários, marca o que quer enviar, clica "Enviar"
         │
         ▼
Backend dispara N e-mails sequencialmente (reusa fluxo per-process)
         │
         ▼
Relatório: "X enviados, Y falharam, Z pulados"
```

## 8. Out of scope (MVP)

- Geocoding (Google Maps Distance Matrix API) — uso futuro se vira gargalo
- Cálculo automático de km, tempo de deslocamento, custo de combustível
- Mapa visual interativo dentro do Roteirizador (vai pro Google Maps externo)
- Rotas multi-dia (cada dia é uma rota independente)
- Filtro por bairro (precisa parsing de endereço — fora do MVP)
- Suporte a perícia Ergonômica
- Notificação automática ao advogado quando data muda (precisa fluxo de remarcação)
- Confirmação de presença / agenda pública compartilhada
- Sincronização com Google Calendar / iCal

## 9. Pendências e premissas

### 9.1 Premissas a confirmar

- Premissa: campo `processos.data_limite` é definido manualmente pelo perito (ou via extrator quando capturável da ATA/petição). Se for sempre derivado de outro campo (ex: data_audiencia + 30 dias), simplifica.
- Premissa: o destinatário de e-mail "advogado_autor / advogado_reu / RH" é obtido juntando `advogados.email` + `assistentes.email`. Confirmar que esse mapeamento existe na UI atual.
- Premissa: quando perito clica "Salvar Rascunho", a rota fica acessível em "Rotas Salvas" como `status='draft'` e pode ser reaberta sem perder dados.

### 9.2 Riscos

- **Conflito de horário**: se o perito edita um slot manualmente que sobrepõe outro, sistema deve avisar (badge vermelho na parada conflitante) mas não bloquear.
- **Confirmar rota duas vezes**: idempotência via UPSERT em `pericias(processo_id, data_pericia)`. Se data mudou, comportamento esperado é UPDATE não INSERT — definir.
- **Adicionar parada depois de confirmar**: nova parada começa em `status_parada='rascunho'`. Confirmar essa parada individual insere `pericias` daquele processo. Não mexe nas outras já confirmadas.

## 10. Próximos passos

1. **Revisar esta spec** (perito) — apontar pontos faltando, conflitantes, ou que precisam priorizar/despriorizar
2. **Plano de implementação** — quebra em fases (migration → backend → frontend Painel → frontend Rota → Envio Massa → Rotas Salvas), com testes
3. Implementação fase por fase, com verificação visual em cada fase
