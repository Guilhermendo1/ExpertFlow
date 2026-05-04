# Roteirizador — Design Spec

- **Data:** 2026-04-29
- **Status:** Draft (aguarda revisão do perito antes do plano de implementação)
- **Owner:** Guilherme Nunes
- **Brainstorm:** Conversa de 2026-04-29 (Stitch + ExpertFlow atual)

---

## 1. Sumário

O Roteirizador é a tela do ExpertFlow onde o perito **planeja a semana de perícias de uma vez**: pool de processos elegíveis agrupado por cidade (esquerda) + 5 slots da semana Seg-Sex (direita), drag-drop processo → dia. Cada dia é uma rota independente que insere `pericias` ao confirmar, dispara a transição automática `agendamento → pericia`, e abre o fluxo de envio de e-mails às partes.

O design reflete o modelo mental real do perito (**geography-first**: decide qual cidade visitar antes de qual dia) e descarta o wizard 3-tabs anterior em favor de uma tela única mais eficiente pra uso semanal recorrente. A versão híbrida atual do ExpertFlow (Painel + Rota) é substituída por essa tela única — Painel deixa de existir como modo separado.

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
| 8 | **Persistência otimista**: drop de processo no DaySlot cria rota auto com `status='draft'` (`criar_rota` + `adicionar_parada`). Não há botão "Salvar Rascunho" — toda rota nasce como draft. Botão **Confirmar Rota** dentro do `DayRotaCard` é o trigger explícito que insere `pericias` (via `confirmar_rota`), dispara fase=pericia, e seta `status='confirmada'`. |
| 9 | Adicionar parada nova vai pro **fim** da lista (perito arrasta se quiser reordenar) |
| 10 | E-mail mantém envio per-process (já funciona) **+** adiciona "Envio em Massa" dentro do Roteirizador |
| 11 | Badge "Prazo: < 7 dias" usa **`processos.data_limite`** (campo explícito a ser adicionado) |
| 12 | Estrutura: **Single-page geography-first** — tela "Planejar Semana" com City Pool (esquerda, accordion por cidade) + Week Slots Seg-Sex (direita, 5 dias). Drag-drop processo→dia. Tab "Rotas Salvas" paralela pra histórico. Sem wizard de 3 passos. |
| 13 | Semana = **Seg-Sex (5 dias úteis)**. Navegação ← → entre semanas. Datas fora desse range (sábado, próximo mês) usam Rotas Salvas + criação avulsa por data. |
| 14 | Drag-drop: arrasta `ProcessCard` da City Pool → `DaySlot` da semana. Auto: cria rota se DaySlot vazio (`criar_rota`) + adiciona parada (`adicionar_parada`) + auto-empilha horários. Reordenação interna via drag handle dentro de `ParadaList`. |
| 15 | Modelo mental do perito é **geography-first**: ele pensa por cidade antes de pensar por dia. Por isso o pool é agrupado por cidade (não por urgência, não por prazo, não plano). |
| 16 | **Week Panel é accordion** (1 dia expandido por vez). 5 dias colapsados mostram 1 linha cada (dia + count + status badge + sub-info "Saída · Término · Cidades"). Click expande aquele dia, auto-fecha os outros. Reduz poluição visual quando vários dias têm rota. |
| 17 | Modal "Envio em Massa" tem **2 ações** após confirmação: **Enviar agora** (envia + status='confirmada' + emails_pending=0) ou **Enviar depois** (status='confirmada' + emails_pending=N). Em ambos casos, `pericias` é UPSERT e fase deriva pra `pericia` na hora — só o envio de e-mail que pode ser adiado. |
| 18 | Dia com `status='confirmada'` mas `emails_pending > 0` mostra selo amarelo "Rota confirmada · X e-mails pendentes" + botão **"Enviar agora"** que reabre o modal só pra envio (sem opção de "Enviar depois"). |
| 19 | Mockup interativo de referência: [`Motores/atual/docs/mockups/2026-04-29-planejar-semana.html`](../mockups/2026-04-29-planejar-semana.html) — abrir no browser pra ver drag-drop, accordion, modal e tab Rotas Salvas funcionando. |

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

### 6.1 Tela "Planejar Semana" (principal)

Single-page com 2 painéis lado a lado + tab paralela "Rotas Salvas". Sem wizard de 3 passos. Modelo mental do perito é **geography-first**: ele decide qual cidade visitar antes de qual dia.

**Layout:**

```
┌──────────────────────────────────────────────────────────────────────┐
│ Roteirizador          [Planejar Semana] [Rotas Salvas]               │
├──────────────────────────────────────────────────────────────────────┤
│  ← Semana 14/04 – 18/04/2026 →                  [Hoje] [+ Avulsa]    │
├─────────────────────────────────┬────────────────────────────────────┤
│ Pool por cidade                  │ Sua semana                          │
│ [Tipo ▼] [Urgência ▼] [Vara ▼]   │                                    │
│                                  │ ┌─ Segunda 14/04 ──────────────┐  │
│ ▼ São Paulo (8)         [+ Rota] │ │ Saída 09:00 · Duração 1h     │  │
│   ☐ 1001245-88 V.Leopoldina 🔴3d │ │ ┌──────────────────────────┐ │  │
│   ☐ 1003421-11 Jaguaré      🔴5d │ │ │ ⋮ 09:00 Proc 1001245-88 │ │  │
│   ☐ 0000456-45 Pinheiros    🟢19d│ │ │   Logística TG · V.Leop. │ │  │
│   ...                            │ │ │   [Insalubridade] 🔴 3d  │ │  │
│                                  │ │ └──────────────────────────┘ │  │
│ ▶ Osasco (3)            [+ Rota] │ │ ┌──────────────────────────┐ │  │
│ ▶ Itapevi (4)           [+ Rota] │ │ │ ⋮ 10:30 Proc 1003421-11 │ │  │
│ ▶ Guarulhos (2)         [+ Rota] │ │ └──────────────────────────┘ │  │
│ ▶ Embu das Artes (1)    [+ Rota] │ │                              │  │
│                                  │ │ [Abrir no Google Maps]       │  │
│                                  │ │ [Confirmar Rota →]           │  │
│                                  │ └──────────────────────────────┘  │
│                                  │                                    │
│                                  │ ┌─ Terça 15/04 ────────────────┐  │
│                                  │ │  (vazio — solte cidade aqui) │  │
│                                  │ └──────────────────────────────┘  │
│                                  │                                    │
│                                  │ ┌─ Quarta 16/04 ───────────────┐  │
│                                  │ │ ... (mesmo formato)          │  │
│                                  │ └──────────────────────────────┘  │
│                                  │                                    │
│                                  │ Quinta + Sexta análogos            │
└─────────────────────────────────┴────────────────────────────────────┘
```

**Componentes principais:**

| Componente | Responsabilidade |
|---|---|
| `WeekSelector` | Botões `←` / "Semana atual" / `→`. Botão "Hoje" volta pra semana corrente. Botão "+ Avulsa" abre modal pra criar rota numa data fora da semana visível. |
| `CityPoolPanel` | Painel esquerda. Filtros no topo (Tipo / Urgência / Vara). Lista de cidades expansíveis. |
| `PoolFilters` | 3 dropdowns (auto-aplica on change, sem botão). |
| `CityAccordion` | Cabeçalho com nome da cidade + contagem total + botão `+ Rota` (cria rota no próximo dia disponível com TODOS os processos da cidade). Click no cabeçalho expande/colapsa. |
| `ProcessCard` (na pool) | Número CNJ + empresa + bairro/endereço + badges (Tipo, Urgência). **Draggable**. |
| `WeekSlotsPanel` | Painel direita. 5 cards verticais (Seg-Sex). |
| `DaySlot` | Estado vazio = dropzone "Solte cidade aqui". Estado preenchido = `DayRotaCard`. |
| `DayRotaCard` | Cabeçalho com data + RotaSettings (saída, duração, buffer) + lista de paradas + botões. |
| `RotaSettings` | 3 campos inline editáveis. Default vem de `peritos.endereco_partida` + 09:00/60min/30min. |
| `ParadaList` | Lista vertical de paradas com drag handle. Reordenar recalcula horários (auto-empilhamento). |
| `AbrirMapsButton` | Full-width, gradient laranja. Monta URL `https://www.google.com/maps/dir/?api=1&origin={partida}&waypoints={end1}|{end2}|...`. |
| `ConfirmarButton` | Dispara modal "Confirmar N perícias na Segunda 14/04?". Após OK chama `confirmar_rota`. |

**Drag-drop interactions:**

| Drag de | Drop em | Resultado |
|---|---|---|
| `ProcessCard` na pool | `DaySlot` vazio | `criar_rota(perito_id, data)` → DaySlot vira DayRotaCard → `adicionar_parada(rota_id, processo_id)` → ProcessCard some da pool |
| `ProcessCard` na pool | `DaySlot` com rota | `adicionar_parada(rota_id, processo_id)` apenas |
| Drag handle de parada | Outro lugar dentro do mesmo `DayRotaCard` | `reordenar_paradas(rota_id, [parada_ids])` + recalcula horários (auto-empilhar) |
| Botão `+ Rota` (cabeçalho cidade) | — | Cria rota no PRÓXIMO dia disponível da semana visível com TODOS os processos não-alocados daquela cidade |
| Botão `+ Avulsa` | — | Abre modal: pick data (qualquer) → cria DayRotaCard isolado, fora dos 5 slots da semana |

**Estado vazio:** "Nenhuma rota planejada ainda. Comece arrastando um processo da esquerda pra um dia, ou clique `+ Rota` no cabeçalho de uma cidade."

**Conflitos visuais:** se uma parada tem horário sobreposto (manual edit), banner amarelo no card "⚠️ horário sobrepõe parada anterior". Não bloqueia.

### 6.2 Tela "Envio em Massa" (após Confirmar uma rota)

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

### 6.3 Tela "Rotas Salvas" (tab paralela)

Tab dentro do Roteirizador (não rota separada). Listagem simples:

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
Abre Roteirizador → tela "Planejar Semana"
         │
         ▼
Vê pool agrupado por cidade (esquerda) e semana corrente vazia (direita)
         │
         ▼
Decide qual cidade visitar em qual dia (modelo mental geography-first)
         │
         ▼
Arrasta ProcessCard da cidade pra um DaySlot
   - Se DaySlot vazio: criar_rota(perito_id, data) + adicionar_parada
   - Se já tem rota: só adicionar_parada
   - Auto-empilha horários (start + N×(duracao+buffer))
         │
         ▼
Repete pra outros dias / outras cidades
         │
         ▼
[Opcional] Edita saída/duração/buffer de algum DayRotaCard
[Opcional] Reordena paradas dentro do dia (drag handle)
[Opcional] Abre Google Maps pra conferir trajeto externo
         │
         ▼
Clica "Confirmar Rota" no DayRotaCard → modal "Confirmar N perícias?"
         │
         ▼
Backend: confirmar_rota(rota_id)
   - UPSERT pericias(processo_id, data_pericia, hora_pericia)
   - status_parada='confirmada'
   - status (rota)='confirmada'
   - update_fase_for_numero → fase de cada processo deriva pra 'pericia'
         │
         ▼
Tela Envio em Massa abre (modal)
         │
         ▼
Perito revisa destinatários, marca, clica "Enviar"
         │
         ▼
Backend dispara N e-mails sequencialmente (reusa fluxo per-process)
         │
         ▼
Volta pra tela "Planejar Semana" com aquele dia marcado como confirmado
         │
         ▼
Repete confirmação pros outros dias da semana conforme planejar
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
