# Roteirizador — Handoff Frontend

> **Pra quem:** Dev que vai implementar o frontend Next.js no repo separado `expertflow-tau`.
> **Backend:** Já está pronto neste repo (`Guilhermendo1/ExpertFlow`, branch `feat/roteirizador-backend`). Você não vai mexer nele — só **consumir** via Supabase.
> **Tempo de leitura:** ~5 min. Plano detalhado depois (~10h de implementação).

---

## TL;DR

O **Roteirizador** é uma feature do ExpertFlow onde o perito monta a rota de perícias da semana. Ele arrasta processos do "Pool por cidade" (esquerda) pros 5 dias da semana (direita, accordion 1 dia expandido por vez). Cada dia confirma vira N perícias agendadas no Supabase + dispara mudança de fase do processo + (opcional) envia e-mails.

**O que você vai construir:** O frontend dessa tela em Next.js, no repo `expertflow-tau`. Backend já existe, schema Supabase já aplicado.

**Onde está a verdade:**
- **O QUÊ construir:** [`Motores/atual/docs/specs/2026-04-29-roteirizador-design.md`](specs/2026-04-29-roteirizador-design.md) — spec canonical com 19 decisões consolidadas.
- **COMO construir:** [`Motores/atual/docs/plans/2026-04-29-roteirizador-frontend.md`](plans/2026-04-29-roteirizador-frontend.md) — plano com 16 tasks bite-sized, código TypeScript completo, testes.
- **Como deve PARECER:** [`Motores/atual/docs/mockups/2026-04-29-planejar-semana.html`](mockups/2026-04-29-planejar-semana.html) — **abre no Chrome, é totalmente interativo** (drag-drop, modal, accordion, tab Rotas Salvas funcionando).

---

## Arquitetura em 1 minuto

```
┌─ Roteirizador (1 página, 2 tabs) ─────────────────────────────┐
│                                                                │
│ [Planejar Semana] [Rotas Salvas]                               │
│                                                                │
│ ← Semana 14/04 – 18/04/2026 →            [Hoje] [+ Avulsa]    │
│                                                                │
│ ┌─ Pool 40% ────────┬─ Sua semana 60% ──────────────────────┐ │
│ │ [Tipo][Urg][Vara] │ ▼ Segunda · 14/04   2 paradas  [draft]│ │
│ │                   │   ↳ Settings + paradas + Confirmar    │ │
│ │ ▼ São Paulo (8)   │ ▶ Terça · 15/04     livre   [+ Add]   │ │
│ │   ⋮ Proc 1 [drag] │ ▶ Quarta · 16/04    3 paradas [draft] │ │
│ │   ⋮ Proc 2 [drag] │ ▶ Quinta · 17/04    livre             │ │
│ │ ▶ Osasco (3)      │ ▶ Sexta · 18/04     livre             │ │
│ │ ▶ Itapevi (4)     │                                        │ │
│ │ ▶ Guarulhos (2)   │                                        │ │
│ └───────────────────┴────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────────────┘
```

**Geography-first:** o pool é agrupado por **cidade**, não por urgência. O perito decide cidade primeiro, depois dia.

**Drag-drop:** processo da pool → dia. Cria rota auto se dia vazio + adiciona parada + auto-empilha horários (saída + N×(duração+buffer)).

**Accordion na direita:** 1 dia expandido por vez. Reduz poluição visual quando vários dias estão preenchidos.

**Confirmar Rota:** abre modal com lista de perícias + e-mails. **2 ações:** "Enviar agora" ou "Enviar depois" (e-mails ficam pendentes, dia mostra selo amber + botão "Enviar agora" reaparece).

**Sem geocoding:** botão "Abrir no Google Maps" monta URL com waypoints — Google calcula tudo.

---

## Pré-requisitos antes da primeira task

### 1. Aplicar no Supabase (admin)

Duas coisas estão **pendentes** e bloqueiam o frontend rodar com auth real:

**(a) RPC `confirmar_rota`** — transforma rota em perícias agendadas + dispara fase. Não é só DDL — é uma stored function que substitui a lógica que existiria no client. SQL pronto no §"Pre-requisito" do plano frontend.

**(b) RLS policies** em `rotas` e `rota_paradas` — frontend usa anon key que respeita RLS. Sem policies, dev não vai conseguir ler nem escrever. SQL pronto no plano também.

Aplicar via **Supabase Dashboard SQL Editor** (mesmo fluxo da migration original, que já foi aplicada e está em produção).

### 2. Validar no repo expertflow-tau

Antes da Task 1, conferir:
- Next.js (App Router ou Pages Router — paths mudam)
- TypeScript habilitado
- Tailwind configurado (com tokens "Justice Core": primary `#E8612D`, surfaces tonais)
- Supabase client em `lib/supabaseClient.ts` (ou similar)
- Auth via Supabase Auth (`auth.uid()` = perito_id)

Se algo difere, ajustar paths/comandos sem alterar arquitetura.

### 3. Instalar dependências

```bash
pnpm add @dnd-kit/core @dnd-kit/sortable swr react-hot-toast date-fns
pnpm add -D @testing-library/react @testing-library/jest-dom vitest @vitest/ui jsdom
```

---

## O que o backend entrega (escopo do dev = consumir, não modificar)

**Tabelas no Supabase** (já aplicadas):
- `rotas` — uma rota por perito por dia (`UNIQUE(perito_id, data)`)
- `rota_paradas` — paradas dentro da rota (M2M com processos)
- `peritos.endereco_partida` (TEXT) — endereço de saída padrão
- `processos.data_limite` (DATE) — dispara badge URGENTE quando ≤7 dias

**RPC** (pendente — pre-req):
- `confirmar_rota(p_rota_id UUID)` — UPSERT em `pericias` + status='confirmada' + fase auto-deriva pra `pericia`

**Vínculo perito↔processo:** via M2M `processo_peritos(processo_id, perito_id)`. **NÃO** use `processos.perito_responsavel` (TEXT/nome). PostgREST embed example:
```ts
.select('id,...,processo_peritos!inner(perito_id)').eq('processo_peritos.perito_id', peritoId)
```

---

## Como começar (passo a passo)

1. **Clonar expertflow-tau** localmente (você já deve ter)
2. **Aplicar pre-reqs (a) e (b)** no Supabase via SQL Editor (SQL completo no plano)
3. **Abrir o mockup HTML** no Chrome — *teste o drag-drop, accordion, modal Envio em Massa, tab Rotas Salvas* — é a referência visual canônica
4. **Ler o plano frontend** (`plans/2026-04-29-roteirizador-frontend.md`) — 16 tasks com código TS pronto
5. **Executar task by task** — recomendo abrir uma sessão com Claude Code dentro do `expertflow-tau` e usar `superpowers:subagent-driven-development` skill (ela despacha um subagente fresco por task com 2-stage review)
6. **Cada task termina com commit** — branches sugerida: `feat/roteirizador-frontend`

---

## Decisões importantes (para você não precisar reabrir tudo)

| # | Decisão | Por quê |
|---|---|---|
| 1 | Rota = 1 dia | Modelo mental simples · UNIQUE constraint |
| 2 | Accordion 1-por-vez na semana | Evita poluição visual com 5 dias preenchidos |
| 3 | Drag-drop com @dnd-kit | Acessível, React 18 strict mode, modern |
| 4 | Sem geocoding | Botão Maps externo resolve sem custo de API |
| 5 | "Enviar agora" vs "Enviar depois" | Confirma a rota é separado de enviar e-mail (pode adiar) |
| 6 | E-mails pendentes mostram selo amber | Visual claro pro perito não esquecer |
| 7 | SWR pra server state | Cache + revalidação simples |
| 8 | Geography-first (pool por cidade) | Modelo mental real do perito (semanal · 6-10 paradas) |

---

## Out of scope desta entrega (deixar pro futuro)

- "Avulsa" — criar rota fora dos 5 dias visíveis (botão existe, comportamento é TODO)
- Duplicar rota via RPC — atualmente prompt + alert mock
- Auth integration real — `peritoId` vem de env var no MVP, em prod usa `supabase.auth.getUser()`
- E-mail real — modal só simula (toast); endpoint pra disparar e-mails fica em iteração futura
- Reordenar paradas dentro de um dia via drag — drag handle existe, lógica não
- Mobile breakpoints
- E2E Playwright

Cada um vira plano incremental quando virar prioridade.

---

## Pontos de contato

- **Spec/plano:** Guilherme (perito + criador do produto)
- **Backend Python:** Guilherme (módulo `Motores/atual/rota/` 28 testes verdes neste repo)
- **Supabase admin:** Guilherme (aplicar RPC + RLS antes do frontend rodar)

Dúvida sobre arquitetura? Volta na spec primeiro. Se a spec não responde, me chama.

Boa! 🚀
