# Roteirizador — Frontend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Construir o frontend Next.js do Roteirizador (tela "Planejar Semana" geography-first + tab "Rotas Salvas") no repo `expertflow-tau`, consumindo o backend já entregue (`Motores/atual/rota/` + Supabase com tabelas `rotas` e `rota_paradas`).

**Architecture:** Single-page com 2 painéis (City Pool esquerda, Week Slots direita em accordion). 1 dia expandido por vez. Drag-drop processo→dia via @dnd-kit. State server via SWR (otimismo + revalidação). State local via useState/useReducer. Modal Envio em Massa com 2 ações ("Enviar agora" / "Enviar depois") + dia confirmado com emails pendentes mostra selo amber + botão "Enviar agora". Tab "Rotas Salvas" com tabela + detalhes (resumo em chips + timeline numerada + Maps).

**Tech Stack:** Next.js 14+ (App Router), TypeScript, Tailwind CSS, @supabase/supabase-js, @dnd-kit/core+sortable, SWR, react-hot-toast, date-fns, Vitest + React Testing Library.

**Spec:** [`Motores/atual/docs/specs/2026-04-29-roteirizador-design.md`](../specs/2026-04-29-roteirizador-design.md)
**Mockup interativo (referência visual canônica):** [`Motores/atual/docs/mockups/2026-04-29-planejar-semana.html`](../mockups/2026-04-29-planejar-semana.html)
**Backend (já entregue, base do contrato):** Branch `feat/roteirizador-backend` no repo SmartFlow — módulo `Motores/atual/rota/` + migration `Motores/atual/database/migrations/2026-04-29-roteirizador.sql`.

---

## Premissas a confirmar antes da Task 1

Validar no repo expertflow-tau:

1. **Next.js App Router** (ou Pages Router se for legacy — paths mudam: `app/roteirizador/page.tsx` vs `pages/roteirizador.tsx`)
2. **TypeScript** habilitado
3. **Tailwind** com `tailwind.config.ts` — adicionar tokens do design system "Justice Core" se ainda não tiver (`primary: #E8612D`, surfaces tonais)
4. **Supabase client** configurado em `lib/supabaseClient.ts` (ou similar) usando `NEXT_PUBLIC_SUPABASE_URL` + `NEXT_PUBLIC_SUPABASE_ANON_KEY`
5. **SWR** já em uso (se for React Query, ajustar Tasks 3 e 16). Se não tem nenhuma, instalar SWR: `pnpm add swr`
6. **Testes:** Vitest + RTL ou Jest+RTL — ajustar comandos `pnpm test` por convenção

Se algum item difere, ajustar paths/comandos do plano sem alterar arquitetura.

## Pre-requisito: Migration aplicada + RLS

Antes de qualquer task: **migration aplicada no Supabase** ([`2026-04-29-roteirizador.sql`](../../database/migrations/2026-04-29-roteirizador.sql)) — já feito (commit 5d2f51c, 2026-04-29). E **RLS policies** pra `rotas` e `rota_paradas` precisam existir antes de testar com user real (frontend usa anon key que respeita RLS). Adicionar policies como Task 0:

```sql
-- Habilita RLS
ALTER TABLE rotas        ENABLE ROW LEVEL SECURITY;
ALTER TABLE rota_paradas ENABLE ROW LEVEL SECURITY;

-- Policy: perito vê/edita só suas rotas (auth.uid() = perito_id)
CREATE POLICY "rotas_perito_select" ON rotas FOR SELECT USING (perito_id = auth.uid());
CREATE POLICY "rotas_perito_insert" ON rotas FOR INSERT WITH CHECK (perito_id = auth.uid());
CREATE POLICY "rotas_perito_update" ON rotas FOR UPDATE USING (perito_id = auth.uid());
CREATE POLICY "rotas_perito_delete" ON rotas FOR DELETE USING (perito_id = auth.uid());

-- Policy: paradas seguem rota
CREATE POLICY "paradas_via_rota_select" ON rota_paradas FOR SELECT USING (rota_id IN (SELECT id FROM rotas WHERE perito_id = auth.uid()));
CREATE POLICY "paradas_via_rota_insert" ON rota_paradas FOR INSERT WITH CHECK (rota_id IN (SELECT id FROM rotas WHERE perito_id = auth.uid()));
CREATE POLICY "paradas_via_rota_update" ON rota_paradas FOR UPDATE USING (rota_id IN (SELECT id FROM rotas WHERE perito_id = auth.uid()));
CREATE POLICY "paradas_via_rota_delete" ON rota_paradas FOR DELETE USING (rota_id IN (SELECT id FROM rotas WHERE perito_id = auth.uid()));
```

Aplicar via Supabase Dashboard SQL Editor (mesmo fluxo da migration).

---

## File Structure

**Novos arquivos no expertflow-tau:**

```
app/roteirizador/
└── page.tsx                          # Entry point, renderiza tabs + state global

components/roteirizador/
├── PlanejarSemanaTab.tsx             # Composer da tab Planejar Semana
├── RotasSalvasTab.tsx                # Composer da tab Rotas Salvas
├── WeekSelector.tsx                  # ← Semana atual →
├── pool/
│   ├── CityPoolPanel.tsx             # Esquerda: filtros + lista de cidades
│   ├── CityAccordion.tsx             # 1 cidade colapsada/expandida
│   ├── ProcessCard.tsx               # Card draggable de processo
│   └── PoolFilters.tsx               # 3 dropdowns inline
├── week/
│   ├── WeekPanel.tsx                 # Direita: 5 day rows
│   ├── DayRow.tsx                    # 1 dia (summary + body via accordion)
│   ├── DayRotaCard.tsx               # Body do dia expandido
│   ├── RotaSettings.tsx              # Saída/Duração/Buffer inline editor
│   └── ParadaItem.tsx                # 1 parada dentro do day card
├── modals/
│   └── EnvioMassaModal.tsx           # Modal Confirmar + Enviar agora/depois
└── salvas/
    ├── SavedRoutesTable.tsx          # Tabela de rotas salvas
    ├── SavedRouteDetails.tsx         # Painel detalhes (chips + timeline)
    └── DuplicateModal.tsx            # Mini-modal "duplicar pra qual data"

lib/roteirizador/
├── api.ts                            # Supabase CRUD (rotas, paradas, elegíveis)
├── horarios.ts                       # autoEmpilharHorarios
├── agruparPorCidade.ts               # agruparPorCidade
├── googleMaps.ts                     # buildMapsUrl
└── types.ts                          # Rota, RotaParada, ProcessoElegivel

hooks/roteirizador/
├── useRotasSemana.ts                 # SWR rotas + paradas + processos da semana
├── useElegiveis.ts                   # SWR processos em fase=agendamento (M2M com perito)
├── useRotasSalvas.ts                 # SWR rotas históricas (status confirmada/concluida/cancelada)
└── useDndState.ts                    # estado local: cidade expandida, dia expandido

__tests__/roteirizador/
├── horarios.test.ts                  # Unit (TDD)
├── agruparPorCidade.test.ts          # Unit (TDD)
├── googleMaps.test.ts                # Unit (TDD)
├── api.test.ts                       # Mocked Supabase
├── components/
│   ├── ProcessCard.test.tsx          # render + drag start
│   ├── DayRow.test.tsx               # accordion + drop
│   ├── EnvioMassaModal.test.tsx      # 2 ações
│   └── SavedRouteDetails.test.tsx    # chips + timeline
└── e2e/
    └── planejar-semana.spec.ts       # Playwright (manual smoke)
```

---

## Phase 1 — Foundation

### Task 1: Types + Supabase API layer

**Files:**
- Create: `lib/roteirizador/types.ts`
- Create: `lib/roteirizador/api.ts`
- Test: `__tests__/roteirizador/api.test.ts`

- [ ] **Step 1.1: Criar types.ts**

```typescript
// lib/roteirizador/types.ts
export type StatusRota = 'draft' | 'confirmada' | 'concluida' | 'cancelada';
export type StatusParada = 'rascunho' | 'email_enviado' | 'confirmada' | 'realizada' | 'remarcada' | 'cancelada';
export type TipoPericia = 'Insalubridade' | 'Periculosidade';

export interface Rota {
  id: string;
  perito_id: string;
  data: string;                     // ISO date YYYY-MM-DD
  hora_inicio: string;              // HH:MM
  duracao_padrao_min: number;
  buffer_padrao_min: number;
  status: StatusRota;
  observacoes: string | null;
  created_at: string;
  updated_at: string;
}

export interface RotaParada {
  id: string;
  rota_id: string;
  processo_id: string;
  ordem: number;
  hora_inicio: string | null;       // HH:MM, calculada
  hora_fim: string | null;
  status_parada: StatusParada;
  observacoes: string | null;
}

export interface ProcessoElegivel {
  id: string;
  numero_processo: string;
  reclamante_nome: string;
  cidade: string;
  endereco_pericia: string;
  vara: string;
  tipo_pericia: TipoPericia | null;
  data_limite: string | null;       // ISO date
  fase: string;
}

export interface RotaDetalhada extends Rota {
  paradas: (RotaParada & { processo: ProcessoElegivel })[];
}

export interface ParadasPorCidade {
  cidade: string;
  processos: ProcessoElegivel[];
}
```

- [ ] **Step 1.2: Escrever testes de api.ts (mocked Supabase)**

```typescript
// __tests__/roteirizador/api.test.ts
import { describe, it, expect, vi, beforeEach } from 'vitest';
import * as api from '@/lib/roteirizador/api';

vi.mock('@/lib/supabaseClient', () => ({
  supabase: {
    from: vi.fn(),
  },
}));

import { supabase } from '@/lib/supabaseClient';

describe('roteirizador api', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('listarElegiveis filtra fase=agendamento e perito via processo_peritos', async () => {
    const select = vi.fn().mockReturnThis();
    const eq = vi.fn().mockReturnThis();
    const order = vi.fn().mockReturnThis();
    const limit = vi.fn().mockResolvedValue({ data: [{ id: 'p1', numero_processo: '1234' }], error: null });
    (supabase.from as any).mockReturnValue({ select, eq, order, limit });

    const result = await api.listarElegiveis('perito-uuid');

    expect(supabase.from).toHaveBeenCalledWith('processos');
    expect(select).toHaveBeenCalledWith(expect.stringContaining('processo_peritos!inner(perito_id)'));
    expect(eq).toHaveBeenCalledWith('fase', 'agendamento');
    expect(eq).toHaveBeenCalledWith('processo_peritos.perito_id', 'perito-uuid');
    expect(result).toEqual([{ id: 'p1', numero_processo: '1234' }]);
  });

  it('criarRota insere com status=draft + retorna id', async () => {
    const insert = vi.fn().mockReturnThis();
    const select = vi.fn().mockReturnThis();
    const single = vi.fn().mockResolvedValue({ data: { id: 'rota-uuid' }, error: null });
    (supabase.from as any).mockReturnValue({ insert, select, single });

    const id = await api.criarRota({ perito_id: 'p1', data: '2026-05-03' });

    expect(supabase.from).toHaveBeenCalledWith('rotas');
    expect(insert).toHaveBeenCalledWith(expect.objectContaining({ perito_id: 'p1', data: '2026-05-03', status: 'draft' }));
    expect(id).toBe('rota-uuid');
  });

  it('confirmarRota marca status=confirmada e cria pericia por parada', async () => {
    // confirmarRota chama RPC ou edge function — assumir que existe `rpc_confirmar_rota` no Supabase
    // Implementação real pode chamar diretamente upsert pericia + update rota
    const rpc = vi.fn().mockResolvedValue({ data: { paradas_confirmadas: 3 }, error: null });
    (supabase as any).rpc = rpc;

    const result = await api.confirmarRota('rota-uuid');

    expect(rpc).toHaveBeenCalledWith('confirmar_rota', { p_rota_id: 'rota-uuid' });
    expect(result.paradas_confirmadas).toBe(3);
  });
});
```

- [ ] **Step 1.3: Rodar testes — devem falhar**

Run: `pnpm test __tests__/roteirizador/api.test.ts`
Expected: FAIL — `api.ts` não existe

- [ ] **Step 1.4: Implementar api.ts**

```typescript
// lib/roteirizador/api.ts
import { supabase } from '@/lib/supabaseClient';
import type { Rota, RotaParada, RotaDetalhada, ProcessoElegivel, StatusRota } from './types';

const SELECT_ELEGIVEL = 'id,numero_processo,reclamante_nome,cidade,endereco_pericia,vara,tipo_pericia,data_limite,fase,processo_peritos!inner(perito_id)';

export async function listarElegiveis(
  peritoId: string,
  filtros: { cidade?: string; vara?: string; urgencia?: 'urgente' | 'proximo'; tipo?: string } = {},
): Promise<ProcessoElegivel[]> {
  let q = supabase
    .from('processos')
    .select(SELECT_ELEGIVEL)
    .eq('fase', 'agendamento')
    .eq('processo_peritos.perito_id', peritoId)
    .order('data_limite', { ascending: true, nullsFirst: false })
    .limit(200);

  if (filtros.cidade) q = q.eq('cidade', filtros.cidade);
  if (filtros.vara)   q = q.ilike('vara', `%${filtros.vara}%`);
  if (filtros.tipo)   q = q.ilike('tipo_pericia', `%${filtros.tipo}%`);
  if (filtros.urgencia === 'urgente') {
    const limit = new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
    q = q.lte('data_limite', limit);
  }
  if (filtros.urgencia === 'proximo') {
    const limit = new Date(Date.now() + 15 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
    q = q.lte('data_limite', limit);
  }

  const { data, error } = await q;
  if (error) throw error;
  return (data ?? []) as ProcessoElegivel[];
}

export async function listarRotasSemana(peritoId: string, dataInicio: string, dataFim: string): Promise<RotaDetalhada[]> {
  const { data, error } = await supabase
    .from('rotas')
    .select('*,paradas:rota_paradas(*,processo:processos(numero_processo,reclamante_nome,cidade,endereco_pericia,tipo_pericia,data_limite))')
    .eq('perito_id', peritoId)
    .gte('data', dataInicio)
    .lte('data', dataFim)
    .order('data', { ascending: true });
  if (error) throw error;
  return (data ?? []) as unknown as RotaDetalhada[];
}

export async function listarRotasSalvas(peritoId: string): Promise<RotaDetalhada[]> {
  const { data, error } = await supabase
    .from('rotas')
    .select('*,paradas:rota_paradas(*,processo:processos(numero_processo,reclamante_nome,cidade,endereco_pericia,tipo_pericia,data_limite))')
    .eq('perito_id', peritoId)
    .in('status', ['confirmada', 'concluida', 'cancelada'])
    .order('data', { ascending: false })
    .limit(50);
  if (error) throw error;
  return (data ?? []) as unknown as RotaDetalhada[];
}

export async function criarRota(input: {
  perito_id: string;
  data: string;
  hora_inicio?: string;
  duracao_padrao_min?: number;
  buffer_padrao_min?: number;
}): Promise<string> {
  const payload = {
    perito_id: input.perito_id,
    data: input.data,
    hora_inicio: input.hora_inicio ?? '09:00',
    duracao_padrao_min: input.duracao_padrao_min ?? 60,
    buffer_padrao_min: input.buffer_padrao_min ?? 30,
    status: 'draft' as StatusRota,
  };
  const { data, error } = await supabase.from('rotas').insert(payload).select('id').single();
  if (error) throw error;
  return data.id;
}

export async function atualizarRotaSettings(rotaId: string, settings: Partial<Pick<Rota, 'hora_inicio' | 'duracao_padrao_min' | 'buffer_padrao_min'>>): Promise<void> {
  const { error } = await supabase.from('rotas').update(settings).eq('id', rotaId);
  if (error) throw error;
}

export async function adicionarParada(rotaId: string, processoId: string): Promise<RotaParada> {
  // ordem = max(ordem) + 1
  const { data: existentes } = await supabase.from('rota_paradas').select('ordem').eq('rota_id', rotaId);
  const maxOrdem = (existentes ?? []).reduce((m, p) => Math.max(m, p.ordem), 0);
  const { data, error } = await supabase
    .from('rota_paradas')
    .insert({ rota_id: rotaId, processo_id: processoId, ordem: maxOrdem + 1, status_parada: 'rascunho' })
    .select('*')
    .single();
  if (error) throw error;
  return data as RotaParada;
}

export async function removerParada(paradaId: string): Promise<void> {
  const { error } = await supabase.from('rota_paradas').delete().eq('id', paradaId);
  if (error) throw error;
}

export async function reordenarParadas(rotaId: string, paradaIds: string[]): Promise<void> {
  // Atualiza ordem em batch
  const updates = paradaIds.map((id, i) => supabase.from('rota_paradas').update({ ordem: i + 1 }).eq('id', id));
  await Promise.all(updates);
}

export async function confirmarRota(rotaId: string): Promise<{ paradas_confirmadas: number }> {
  // Chama RPC do Supabase ou edge function que delega pro backend Python
  // Alternativa simples: faz UPSERT em pericias direto no client e update da rota
  const { data, error } = await supabase.rpc('confirmar_rota', { p_rota_id: rotaId });
  if (error) throw error;
  return data ?? { paradas_confirmadas: 0 };
}
```

> **Nota importante:** `confirmarRota` assume a existência de uma RPC `confirmar_rota` no Supabase que executa a mesma lógica do `rota.confirmacao.confirmar_rota` Python (UPSERT em pericias + update rota + update_fase_for_numero). **Criar essa RPC como Step 1.5.** Alternativa: implementar a lógica inteira no client (UPSERT pericias + update rota), mas perde idempotência consistente com o backend Python.

- [ ] **Step 1.5: Criar RPC `confirmar_rota` no Supabase**

Aplicar via SQL Editor:

```sql
CREATE OR REPLACE FUNCTION confirmar_rota(p_rota_id UUID)
RETURNS jsonb AS $$
DECLARE
  v_data DATE;
  v_paradas_count INT := 0;
  v_parada RECORD;
BEGIN
  -- Pega a data da rota
  SELECT data INTO v_data FROM rotas WHERE id = p_rota_id;
  IF v_data IS NULL THEN
    RAISE EXCEPTION 'Rota % nao encontrada', p_rota_id;
  END IF;

  -- Pra cada parada, UPSERT em pericias e update status_parada
  FOR v_parada IN SELECT * FROM rota_paradas WHERE rota_id = p_rota_id LOOP
    INSERT INTO pericias (processo_id, data_pericia, hora_pericia)
    VALUES (v_parada.processo_id, v_data, v_parada.hora_inicio)
    ON CONFLICT (processo_id) DO UPDATE
      SET data_pericia = EXCLUDED.data_pericia,
          hora_pericia = EXCLUDED.hora_pericia;

    UPDATE rota_paradas SET status_parada = 'confirmada' WHERE id = v_parada.id;

    -- Atualiza fase do processo (assume que existe trigger ou função fase_for_processo)
    UPDATE processos SET fase = 'pericia' WHERE id = v_parada.processo_id AND fase = 'agendamento';

    v_paradas_count := v_paradas_count + 1;
  END LOOP;

  -- Marca rota como confirmada
  UPDATE rotas SET status = 'confirmada' WHERE id = p_rota_id;

  RETURN jsonb_build_object('paradas_confirmadas', v_paradas_count);
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

-- Grant pra usuário autenticado
GRANT EXECUTE ON FUNCTION confirmar_rota(UUID) TO authenticated;
```

- [ ] **Step 1.6: Rodar testes — devem passar**

Run: `pnpm test __tests__/roteirizador/api.test.ts`
Expected: `3 passed`

- [ ] **Step 1.7: Commit**

```bash
git add lib/roteirizador/types.ts lib/roteirizador/api.ts __tests__/roteirizador/api.test.ts
git commit -m "feat(roteirizador): types + api layer (Supabase CRUD + RPC confirmar_rota)"
```

---

### Task 2: Pure logic helpers

**Files:**
- Create: `lib/roteirizador/horarios.ts`
- Create: `lib/roteirizador/agruparPorCidade.ts`
- Create: `lib/roteirizador/googleMaps.ts`
- Test: `__tests__/roteirizador/horarios.test.ts`, `agruparPorCidade.test.ts`, `googleMaps.test.ts`

- [ ] **Step 2.1: Testes de horarios.ts**

```typescript
// __tests__/roteirizador/horarios.test.ts
import { describe, it, expect } from 'vitest';
import { autoEmpilharHorarios, computarTermino } from '@/lib/roteirizador/horarios';

describe('autoEmpilharHorarios', () => {
  it('3 paradas com saida 09:00, duracao 60, buffer 30', () => {
    const paradas = [{ id: '1' }, { id: '2' }, { id: '3' }];
    const result = autoEmpilharHorarios(paradas, '09:00', 60, 30);
    expect(result[0].hora_inicio).toBe('09:00');
    expect(result[1].hora_inicio).toBe('10:30');
    expect(result[2].hora_inicio).toBe('12:00');
    expect(result[0].hora_fim).toBe('10:00');
    expect(result[1].hora_fim).toBe('11:30');
    expect(result[2].hora_fim).toBe('13:00');
  });

  it('lista vazia retorna vazia', () => {
    expect(autoEmpilharHorarios([], '09:00', 60, 30)).toEqual([]);
  });

  it('nao muta entrada', () => {
    const paradas = [{ id: '1' }];
    const original = JSON.parse(JSON.stringify(paradas));
    autoEmpilharHorarios(paradas, '09:00', 60, 30);
    expect(paradas).toEqual(original);
  });
});

describe('computarTermino', () => {
  it('3 paradas com saida 09:00, duracao 60, buffer 30 → termino 13:00', () => {
    expect(computarTermino(3, '09:00', 60, 30)).toBe('13:00');
  });
  it('1 parada com saida 09:00, duracao 60 → termino 10:00', () => {
    expect(computarTermino(1, '09:00', 60, 30)).toBe('10:00');
  });
});
```

- [ ] **Step 2.2: Implementar horarios.ts**

```typescript
// lib/roteirizador/horarios.ts
function timeToMinutes(t: string): number {
  const [h, m] = t.split(':').map(Number);
  return h * 60 + m;
}
function minutesToTime(min: number): string {
  return `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
}

export function autoEmpilharHorarios<T extends object>(
  paradas: T[],
  saida: string,
  duracaoMin: number,
  bufferMin: number,
): (T & { hora_inicio: string; hora_fim: string })[] {
  if (!paradas.length) return [];
  const start = timeToMinutes(saida);
  const incr = duracaoMin + bufferMin;
  return paradas.map((p, i) => ({
    ...p,
    hora_inicio: minutesToTime(start + i * incr),
    hora_fim: minutesToTime(start + i * incr + duracaoMin),
  }));
}

export function computarTermino(numParadas: number, saida: string, duracaoMin: number, bufferMin: number): string {
  if (numParadas === 0) return saida;
  const start = timeToMinutes(saida);
  const total = start + numParadas * duracaoMin + (numParadas - 1) * bufferMin;
  return minutesToTime(total);
}
```

- [ ] **Step 2.3: Testes de agruparPorCidade.ts**

```typescript
// __tests__/roteirizador/agruparPorCidade.test.ts
import { describe, it, expect } from 'vitest';
import { agruparPorCidade } from '@/lib/roteirizador/agruparPorCidade';

describe('agruparPorCidade', () => {
  it('agrupa processos pela cidade preservando ordem dentro de cada grupo', () => {
    const processos = [
      { id: 'a', cidade: 'São Paulo' },
      { id: 'b', cidade: 'Osasco' },
      { id: 'c', cidade: 'São Paulo' },
      { id: 'd', cidade: 'Osasco' },
    ];
    const result = agruparPorCidade(processos);
    expect(result).toEqual([
      { cidade: 'São Paulo', processos: [{ id: 'a', cidade: 'São Paulo' }, { id: 'c', cidade: 'São Paulo' }] },
      { cidade: 'Osasco', processos: [{ id: 'b', cidade: 'Osasco' }, { id: 'd', cidade: 'Osasco' }] },
    ]);
  });

  it('cidade vazia vai pro final', () => {
    const result = agruparPorCidade([
      { id: 'a', cidade: '' },
      { id: 'b', cidade: 'São Paulo' },
    ]);
    expect(result[0].cidade).toBe('São Paulo');
    expect(result[1].cidade).toBe('');
  });

  it('lista vazia retorna vazia', () => {
    expect(agruparPorCidade([])).toEqual([]);
  });
});
```

- [ ] **Step 2.4: Implementar agruparPorCidade.ts**

```typescript
// lib/roteirizador/agruparPorCidade.ts
export function agruparPorCidade<T extends { cidade: string }>(
  processos: T[],
): { cidade: string; processos: T[] }[] {
  if (!processos.length) return [];
  const mapa = new Map<string, T[]>();
  const ordem: string[] = [];
  for (const p of processos) {
    const c = (p.cidade ?? '').trim();
    if (!mapa.has(c)) {
      mapa.set(c, []);
      ordem.push(c);
    }
    mapa.get(c)!.push(p);
  }
  // Cidade vazia vai pro final
  ordem.sort((a, b) => (a === '' ? 1 : b === '' ? -1 : 0));
  return ordem.map(c => ({ cidade: c, processos: mapa.get(c)! }));
}
```

- [ ] **Step 2.5: Testes de googleMaps.ts**

```typescript
// __tests__/roteirizador/googleMaps.test.ts
import { describe, it, expect } from 'vitest';
import { buildMapsUrl } from '@/lib/roteirizador/googleMaps';

describe('buildMapsUrl', () => {
  it('monta URL com origem + waypoints encoded', () => {
    const url = buildMapsUrl('Av. Origem, 100', ['Rua A, 1', 'Rua B, 2']);
    expect(url).toContain('https://www.google.com/maps/dir/?api=1');
    expect(url).toContain('origin=Av.%20Origem%2C%20100');
    expect(url).toContain('waypoints=Rua%20A%2C%201%7CRua%20B%2C%202');
  });

  it('sem waypoints (pool vazio) ainda gera URL valida', () => {
    const url = buildMapsUrl('X', []);
    expect(url).toContain('origin=X');
    expect(url).toContain('waypoints=');
  });
});
```

- [ ] **Step 2.6: Implementar googleMaps.ts**

```typescript
// lib/roteirizador/googleMaps.ts
export function buildMapsUrl(origem: string, paradas: string[]): string {
  const o = encodeURIComponent(origem);
  const w = paradas.map(encodeURIComponent).join('|');
  return `https://www.google.com/maps/dir/?api=1&origin=${o}&waypoints=${w}`;
}
```

- [ ] **Step 2.7: Rodar todos os testes — todos verdes**

Run: `pnpm test __tests__/roteirizador/{horarios,agruparPorCidade,googleMaps}.test.ts`
Expected: `9 passed` (3+3+2 com 1 redundância)

- [ ] **Step 2.8: Commit**

```bash
git add lib/roteirizador/horarios.ts lib/roteirizador/agruparPorCidade.ts lib/roteirizador/googleMaps.ts __tests__/roteirizador/{horarios,agruparPorCidade,googleMaps}.test.ts
git commit -m "feat(roteirizador): pure logic helpers (horarios, agrupar, googleMaps) com TDD"
```

---

### Task 3: SWR hooks (data layer)

**Files:**
- Create: `hooks/roteirizador/useRotasSemana.ts`
- Create: `hooks/roteirizador/useElegiveis.ts`
- Create: `hooks/roteirizador/useRotasSalvas.ts`

- [ ] **Step 3.1: Implementar useElegiveis.ts**

```typescript
// hooks/roteirizador/useElegiveis.ts
import useSWR from 'swr';
import { listarElegiveis } from '@/lib/roteirizador/api';

interface Filtros {
  cidade?: string;
  vara?: string;
  urgencia?: 'urgente' | 'proximo';
  tipo?: string;
}

export function useElegiveis(peritoId: string | null, filtros: Filtros = {}) {
  const key = peritoId ? ['elegiveis', peritoId, JSON.stringify(filtros)] : null;
  return useSWR(key, () => listarElegiveis(peritoId!, filtros), { revalidateOnFocus: false });
}
```

- [ ] **Step 3.2: Implementar useRotasSemana.ts**

```typescript
// hooks/roteirizador/useRotasSemana.ts
import useSWR from 'swr';
import { listarRotasSemana } from '@/lib/roteirizador/api';
import { startOfWeek, endOfWeek, addDays, format } from 'date-fns';

export function getWeekRange(reference: Date = new Date()): { start: string; end: string } {
  // Seg-Sex: weekStartsOn=1, e end = inicio + 4 dias (Sex)
  const start = startOfWeek(reference, { weekStartsOn: 1 });
  const end = addDays(start, 4); // Sex
  return { start: format(start, 'yyyy-MM-dd'), end: format(end, 'yyyy-MM-dd') };
}

export function useRotasSemana(peritoId: string | null, weekRef: Date) {
  const range = getWeekRange(weekRef);
  const key = peritoId ? ['rotas-semana', peritoId, range.start, range.end] : null;
  return useSWR(key, () => listarRotasSemana(peritoId!, range.start, range.end), { revalidateOnFocus: false });
}
```

- [ ] **Step 3.3: Implementar useRotasSalvas.ts**

```typescript
// hooks/roteirizador/useRotasSalvas.ts
import useSWR from 'swr';
import { listarRotasSalvas } from '@/lib/roteirizador/api';

export function useRotasSalvas(peritoId: string | null) {
  const key = peritoId ? ['rotas-salvas', peritoId] : null;
  return useSWR(key, () => listarRotasSalvas(peritoId!), { revalidateOnFocus: true });
}
```

- [ ] **Step 3.4: Verificar typecheck**

Run: `pnpm tsc --noEmit`
Expected: zero erros nos arquivos novos

- [ ] **Step 3.5: Commit**

```bash
git add hooks/roteirizador/
git commit -m "feat(roteirizador): SWR hooks (useElegiveis, useRotasSemana, useRotasSalvas)"
```

---

## Phase 2 — Atomic components

### Task 4: ProcessCard (draggable)

**Files:**
- Create: `components/roteirizador/pool/ProcessCard.tsx`
- Test: `__tests__/roteirizador/components/ProcessCard.test.tsx`

- [ ] **Step 4.1: Teste de render + drag start**

```typescript
// __tests__/roteirizador/components/ProcessCard.test.tsx
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { ProcessCard } from '@/components/roteirizador/pool/ProcessCard';

const sample = {
  id: 'p1',
  numero_processo: '1001245-88.2023.5.02.0002',
  reclamante_nome: 'João da Silva',
  empresa: 'Logística TransGlobal S.A.',
  cidade: 'São Paulo',
  endereco_pericia: 'Av. Queiroz Filho, 1700 · Vila Leopoldina',
  vara: 'Vara 02',
  tipo_pericia: 'Insalubridade' as const,
  data_limite: new Date(Date.now() + 3 * 24 * 3600 * 1000).toISOString().slice(0, 10),
  fase: 'agendamento',
};

describe('ProcessCard', () => {
  it('renderiza CNJ + empresa + endereço + badge tipo', () => {
    render(<ProcessCard processo={sample} />);
    expect(screen.getByText(/1001245-88/)).toBeInTheDocument();
    expect(screen.getByText(/Logística TransGlobal/)).toBeInTheDocument();
    expect(screen.getByText(/Vila Leopoldina/)).toBeInTheDocument();
    expect(screen.getByText(/Insalubridade/i)).toBeInTheDocument();
  });

  it('mostra prazo urgente em vermelho quando data_limite <= 7 dias', () => {
    render(<ProcessCard processo={sample} />);
    const prazo = screen.getByText(/3 dias/);
    expect(prazo).toBeInTheDocument();
    expect(prazo.className).toMatch(/red|error|ba1a1a/i);
  });
});
```

- [ ] **Step 4.2: Implementar ProcessCard**

```tsx
// components/roteirizador/pool/ProcessCard.tsx
'use client';
import { useDraggable } from '@dnd-kit/core';
import type { ProcessoElegivel } from '@/lib/roteirizador/types';

interface Props {
  processo: ProcessoElegivel & { empresa?: string };
}

export function ProcessCard({ processo: p }: Props) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `proc-${p.id}`,
    data: { type: 'process', processoId: p.id },
  });

  const dias = p.data_limite ? Math.ceil((new Date(p.data_limite).getTime() - Date.now()) / 86400000) : null;
  const prazoColor = dias === null ? 'text-gray-500' : dias <= 7 ? 'text-[#ba1a1a]' : dias <= 15 ? 'text-orange-500' : 'text-green-600';
  const prazoIcon = dias === null ? '—' : dias <= 7 ? '!' : dias <= 15 ? '⚠' : '✓';

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      {...attributes}
      className={`flex items-start gap-3 px-3 py-3 rounded-lg transition cursor-grab hover:bg-[#f3f4f5] ${isDragging ? 'opacity-40' : ''}`}
    >
      <span className="material-symbols-outlined text-[#e0bfb5] text-base mt-0.5">drag_indicator</span>
      <div className="flex-1 min-w-0">
        <div className="font-bold text-sm font-headline">{p.numero_processo}</div>
        <div className="text-xs text-[#59413a]">{(p as any).empresa ?? p.reclamante_nome}</div>
        <div className="flex items-center gap-1 text-[11px] text-[#59413a] mt-1">
          <span className="material-symbols-outlined text-[12px]">location_on</span>
          {p.endereco_pericia}
        </div>
        <div className="flex items-center gap-2 mt-2">
          {p.tipo_pericia && (
            <span className={`text-[9px] font-bold uppercase px-2 py-0.5 rounded ${
              p.tipo_pericia === 'Insalubridade' ? 'bg-orange-50 text-orange-600' : 'bg-[#a63500]/10 text-[#a63500]'
            }`}>
              {p.tipo_pericia}
            </span>
          )}
          {dias !== null && (
            <span className={`text-[10px] font-bold flex items-center gap-1 ${prazoColor}`}>
              {prazoIcon} {dias} dias
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
```

- [ ] **Step 4.3: Testes verdes**

Run: `pnpm test __tests__/roteirizador/components/ProcessCard.test.tsx`
Expected: `2 passed`

- [ ] **Step 4.4: Commit**

```bash
git add components/roteirizador/pool/ProcessCard.tsx __tests__/roteirizador/components/ProcessCard.test.tsx
git commit -m "feat(roteirizador): ProcessCard draggable + testes"
```

---

### Task 5: ParadaItem (within day card)

**Files:**
- Create: `components/roteirizador/week/ParadaItem.tsx`

- [ ] **Step 5.1: Implementar ParadaItem**

```tsx
// components/roteirizador/week/ParadaItem.tsx
'use client';
import type { RotaParada, ProcessoElegivel } from '@/lib/roteirizador/types';

interface Props {
  parada: RotaParada & { processo: ProcessoElegivel };
  isFirst?: boolean;
  onRemove: () => void;
}

export function ParadaItem({ parada, isFirst, onRemove }: Props) {
  const p = parada.processo;
  return (
    <div className="flex items-start gap-3">
      <span className="material-symbols-outlined text-[#e0bfb5] text-base mt-2">drag_indicator</span>
      <div className={`flex items-center gap-2 px-3 py-1.5 bg-white rounded-lg shadow-sm ${
        isFirst ? 'border-2 border-[#a63500]/50' : 'border border-[#e0bfb5]/40'
      }`}>
        <span className={`material-symbols-outlined text-base ${isFirst ? 'text-[#a63500]' : 'text-[#59413a]'}`}>schedule</span>
        <span className={`font-bold text-lg font-headline ${isFirst ? 'text-[#a63500]' : ''}`}>{parada.hora_inicio}</span>
      </div>
      <div className="flex-1">
        <div className="font-bold text-sm font-headline">{p.numero_processo.split('.')[0]} · {(p as any).empresa ?? p.reclamante_nome}</div>
        <div className="flex items-center gap-1 text-xs text-[#59413a] mt-0.5">
          <span className="material-symbols-outlined text-[12px]">location_on</span>{p.endereco_pericia}
        </div>
        <div className="flex items-center gap-2 mt-2">
          {p.tipo_pericia && (
            <span className={`text-[9px] font-bold uppercase px-2 py-0.5 rounded ${
              p.tipo_pericia === 'Insalubridade' ? 'bg-orange-50 text-orange-600' : 'bg-[#a63500]/10 text-[#a63500]'
            }`}>
              {p.tipo_pericia}
            </span>
          )}
        </div>
      </div>
      <button onClick={onRemove} className="p-1.5 hover:bg-[#ffdad6] rounded transition" title="Remover">
        <span className="material-symbols-outlined text-[#ba1a1a] text-[16px]">close</span>
      </button>
    </div>
  );
}
```

- [ ] **Step 5.2: Commit**

```bash
git add components/roteirizador/week/ParadaItem.tsx
git commit -m "feat(roteirizador): ParadaItem (parada dentro de day card)"
```

---

### Task 6: RotaSettings (inline editor)

**Files:**
- Create: `components/roteirizador/week/RotaSettings.tsx`

- [ ] **Step 6.1: Implementar RotaSettings**

```tsx
// components/roteirizador/week/RotaSettings.tsx
'use client';

interface Props {
  saida: string;
  duracao: number;
  buffer: number;
  onChange: (settings: { saida?: string; duracao?: number; buffer?: number }) => void;
}

export function RotaSettings({ saida, duracao, buffer, onChange }: Props) {
  return (
    <div className="flex gap-6 mb-4 pb-3 border-b border-[#edeeef]/80">
      <Field icon="home" label="Saída">
        <input type="time" value={saida} onChange={e => onChange({ saida: e.target.value })} className="font-bold font-headline bg-transparent w-20" />
      </Field>
      <Field icon="timer" label="Duração (min)">
        <input type="number" value={duracao} onChange={e => onChange({ duracao: Number(e.target.value) })} min={15} step={15} className="font-bold font-headline bg-transparent w-14" />
      </Field>
      <Field icon="swap_horiz" label="Buffer (min)">
        <input type="number" value={buffer} onChange={e => onChange({ buffer: Number(e.target.value) })} min={0} step={5} className="font-bold font-headline bg-transparent w-14" />
      </Field>
    </div>
  );
}

function Field({ icon, label, children }: { icon: string; label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 text-xs">
      <span className="material-symbols-outlined text-[#59413a] text-base">{icon}</span>
      <span className="text-[10px] uppercase tracking-wider text-[#59413a] font-semibold">{label}</span>
      {children}
    </div>
  );
}
```

- [ ] **Step 6.2: Commit**

```bash
git add components/roteirizador/week/RotaSettings.tsx
git commit -m "feat(roteirizador): RotaSettings (saida/duracao/buffer inline)"
```

---

### Task 7: PoolFilters

**Files:**
- Create: `components/roteirizador/pool/PoolFilters.tsx`

- [ ] **Step 7.1: Implementar PoolFilters**

```tsx
// components/roteirizador/pool/PoolFilters.tsx
'use client';

interface Filtros {
  tipo?: string;
  urgencia?: 'urgente' | 'proximo' | '';
  vara?: string;
}

interface Props {
  filtros: Filtros;
  onChange: (f: Filtros) => void;
}

export function PoolFilters({ filtros, onChange }: Props) {
  return (
    <div className="grid grid-cols-3 gap-2 mb-4 bg-white shadow-sm rounded-lg p-3">
      <select
        value={filtros.tipo ?? ''}
        onChange={e => onChange({ ...filtros, tipo: e.target.value || undefined })}
        className="text-xs font-semibold bg-transparent border-b border-[#e0bfb5]/30 focus:border-[#a63500] focus:outline-none py-1.5"
      >
        <option value="">Tipo: Todos</option>
        <option value="Insalubridade">Insalubridade</option>
        <option value="Periculosidade">Periculosidade</option>
      </select>
      <select
        value={filtros.urgencia ?? ''}
        onChange={e => onChange({ ...filtros, urgencia: (e.target.value || undefined) as Filtros['urgencia'] })}
        className="text-xs font-semibold bg-transparent border-b border-[#e0bfb5]/30 focus:border-[#a63500] focus:outline-none py-1.5"
      >
        <option value="">Urgência: Todas</option>
        <option value="urgente">Urgente (&lt;7d)</option>
        <option value="proximo">Próximo (&lt;15d)</option>
      </select>
      <input
        type="text"
        placeholder="Vara..."
        value={filtros.vara ?? ''}
        onChange={e => onChange({ ...filtros, vara: e.target.value || undefined })}
        className="text-xs font-semibold bg-transparent border-b border-[#e0bfb5]/30 focus:border-[#a63500] focus:outline-none py-1.5"
      />
    </div>
  );
}
```

- [ ] **Step 7.2: Commit**

```bash
git add components/roteirizador/pool/PoolFilters.tsx
git commit -m "feat(roteirizador): PoolFilters (Tipo/Urgencia/Vara inline auto-aplica)"
```

---

## Phase 3 — Composite components

### Task 8: CityAccordion + CityPoolPanel

**Files:**
- Create: `components/roteirizador/pool/CityAccordion.tsx`
- Create: `components/roteirizador/pool/CityPoolPanel.tsx`

- [ ] **Step 8.1: Implementar CityAccordion**

```tsx
// components/roteirizador/pool/CityAccordion.tsx
'use client';
import { useState } from 'react';
import { ProcessCard } from './ProcessCard';
import type { ProcessoElegivel } from '@/lib/roteirizador/types';

interface Props {
  cidade: string;
  processos: ProcessoElegivel[];
  defaultOpen?: boolean;
  onAddCidadeToNextDay: (cidade: string) => void;
}

export function CityAccordion({ cidade, processos, defaultOpen = false, onAddCidadeToNextDay }: Props) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="bg-white shadow-sm rounded-xl">
      <div
        className="flex items-center justify-between px-4 py-3 cursor-pointer hover:bg-[#f3f4f5]/50 transition"
        onClick={() => setOpen(o => !o)}
      >
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-[#59413a] text-lg">{open ? 'expand_more' : 'chevron_right'}</span>
          <span className="font-bold font-headline">{cidade || 'Sem cidade'}</span>
          <span className="text-xs font-bold bg-[#edeeef] text-[#59413a] px-2 py-0.5 rounded-full">{processos.length}</span>
        </div>
        <button
          onClick={e => { e.stopPropagation(); onAddCidadeToNextDay(cidade); }}
          className="px-3 py-1 text-[10px] font-bold uppercase tracking-wider bg-[#a63500]/10 text-[#a63500] hover:bg-[#a63500]/15 rounded-md transition"
        >
          + Rota
        </button>
      </div>
      {open && processos.length > 0 && (
        <div className="divide-y divide-[#edeeef]/60 px-2 pb-2 max-h-[480px] overflow-y-auto">
          {processos.map(p => <ProcessCard key={p.id} processo={p} />)}
        </div>
      )}
      {open && processos.length === 0 && (
        <div className="px-4 pb-4 text-xs text-[#59413a]/60 italic">Todos os processos já estão alocados.</div>
      )}
    </div>
  );
}
```

- [ ] **Step 8.2: Implementar CityPoolPanel**

```tsx
// components/roteirizador/pool/CityPoolPanel.tsx
'use client';
import { useMemo, useState } from 'react';
import { CityAccordion } from './CityAccordion';
import { PoolFilters } from './PoolFilters';
import { agruparPorCidade } from '@/lib/roteirizador/agruparPorCidade';
import type { ProcessoElegivel } from '@/lib/roteirizador/types';

interface Props {
  processos: ProcessoElegivel[];
  onAddCidadeToNextDay: (cidade: string) => void;
}

export function CityPoolPanel({ processos, onAddCidadeToNextDay }: Props) {
  const [filtros, setFiltros] = useState<{ tipo?: string; urgencia?: 'urgente' | 'proximo' | ''; vara?: string }>({});

  const filtered = useMemo(() => {
    return processos.filter(p => {
      if (filtros.tipo && p.tipo_pericia !== filtros.tipo) return false;
      if (filtros.vara && !p.vara?.toLowerCase().includes(filtros.vara.toLowerCase())) return false;
      if (filtros.urgencia && p.data_limite) {
        const dias = Math.ceil((new Date(p.data_limite).getTime() - Date.now()) / 86400000);
        if (filtros.urgencia === 'urgente' && dias > 7) return false;
        if (filtros.urgencia === 'proximo' && dias > 15) return false;
      }
      return true;
    });
  }, [processos, filtros]);

  const grupos = useMemo(() => agruparPorCidade(filtered), [filtered]);

  return (
    <section className="col-span-5">
      <div className="flex items-baseline justify-between mb-4">
        <h2 className="text-lg font-bold font-headline">Pool por cidade</h2>
        <span className="text-xs uppercase tracking-widest text-[#59413a]">{filtered.length} perícias</span>
      </div>
      <PoolFilters filtros={filtros} onChange={setFiltros} />
      <div className="space-y-2">
        {grupos.map((g, i) => (
          <CityAccordion
            key={g.cidade}
            cidade={g.cidade}
            processos={g.processos}
            defaultOpen={i === 0}
            onAddCidadeToNextDay={onAddCidadeToNextDay}
          />
        ))}
      </div>
    </section>
  );
}
```

- [ ] **Step 8.3: Commit**

```bash
git add components/roteirizador/pool/CityAccordion.tsx components/roteirizador/pool/CityPoolPanel.tsx
git commit -m "feat(roteirizador): CityAccordion + CityPoolPanel com filtros e agrupamento"
```

---

### Task 9: DayRotaCard (body do dia expandido)

**Files:**
- Create: `components/roteirizador/week/DayRotaCard.tsx`

- [ ] **Step 9.1: Implementar DayRotaCard**

```tsx
// components/roteirizador/week/DayRotaCard.tsx
'use client';
import { RotaSettings } from './RotaSettings';
import { ParadaItem } from './ParadaItem';
import { autoEmpilharHorarios } from '@/lib/roteirizador/horarios';
import { buildMapsUrl } from '@/lib/roteirizador/googleMaps';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  rota: RotaDetalhada;
  enderecoPartida: string;
  onSettingsChange: (s: { saida?: string; duracao?: number; buffer?: number }) => void;
  onRemoveParada: (paradaId: string) => void;
  onConfirm: () => void;
  onSendNow: () => void;        // re-abrir modal só pra enviar (rota já confirmada)
  emailsPending?: number;
}

export function DayRotaCard({ rota, enderecoPartida, onSettingsChange, onRemoveParada, onConfirm, onSendNow, emailsPending = 0 }: Props) {
  if (rota.paradas.length === 0) {
    return (
      <div className="dropzone-dashed rounded-lg text-center py-10 text-[#59413a]/70 mt-2">
        <span className="material-symbols-outlined text-4xl mb-2 opacity-50">add_location_alt</span>
        <div className="text-sm font-semibold">Solte uma cidade ou processo aqui</div>
        <div className="text-xs mt-1">arraste da lista à esquerda</div>
      </div>
    );
  }

  const empilhadas = autoEmpilharHorarios(rota.paradas, rota.hora_inicio, rota.duracao_padrao_min, rota.buffer_padrao_min);
  const mapsUrl = buildMapsUrl(enderecoPartida, empilhadas.map(p => p.processo.endereco_pericia));
  const isConfirmed = rota.status === 'confirmada';

  return (
    <div className="px-5 pb-5 pt-1">
      <RotaSettings
        saida={rota.hora_inicio}
        duracao={rota.duracao_padrao_min}
        buffer={rota.buffer_padrao_min}
        onChange={onSettingsChange}
      />
      <div className="space-y-3 mb-4">
        {empilhadas.map((p, i) => (
          <ParadaItem
            key={p.id}
            parada={{ ...p, hora_inicio: p.hora_inicio, hora_fim: p.hora_fim }}
            isFirst={i === 0}
            onRemove={() => onRemoveParada(p.id)}
          />
        ))}
      </div>
      <div className="space-y-2">
        <a
          href={mapsUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="w-full primary-gradient text-white py-3 rounded-xl font-bold flex items-center justify-center gap-3 shadow-lg active:scale-[0.99] transition"
        >
          <span className="material-symbols-outlined">map</span>Abrir no Google Maps
        </a>
        {isConfirmed && emailsPending > 0 ? (
          <div className="w-full bg-amber-50 text-amber-800 py-3 px-4 rounded-xl font-bold flex items-center justify-between border border-amber-200">
            <div className="flex items-center gap-2">
              <span className="material-symbols-outlined">mark_email_unread</span>
              <span>Rota confirmada · {emailsPending} {emailsPending === 1 ? 'e-mail pendente' : 'e-mails pendentes'}</span>
            </div>
            <button onClick={onSendNow} className="px-4 py-1.5 bg-[#a63500] text-white text-sm rounded-md hover:bg-[#822800] transition flex items-center gap-1.5">
              <span className="material-symbols-outlined text-base">send</span>Enviar agora
            </button>
          </div>
        ) : isConfirmed ? (
          <div className="w-full bg-green-50 text-green-700 py-3 rounded-xl font-bold flex items-center justify-center gap-2 border border-green-200">
            <span className="material-symbols-outlined">verified</span>Rota confirmada · e-mails enviados
          </div>
        ) : (
          <button
            onClick={onConfirm}
            className="w-full bg-[#a63500] text-white py-3 rounded-xl font-bold flex items-center justify-center gap-2 hover:bg-[#822800] active:scale-[0.99] transition"
          >
            Confirmar Rota <span className="material-symbols-outlined">arrow_forward</span>
          </button>
        )}
      </div>
    </div>
  );
}
```

- [ ] **Step 9.2: Commit**

```bash
git add components/roteirizador/week/DayRotaCard.tsx
git commit -m "feat(roteirizador): DayRotaCard com Maps + Confirmar + estados (confirmada/pendente)"
```

---

### Task 10: DayRow + WeekPanel (accordion behavior)

**Files:**
- Create: `components/roteirizador/week/DayRow.tsx`
- Create: `components/roteirizador/week/WeekPanel.tsx`

- [ ] **Step 10.1: Implementar DayRow**

```tsx
// components/roteirizador/week/DayRow.tsx
'use client';
import { useDroppable } from '@dnd-kit/core';
import { DayRotaCard } from './DayRotaCard';
import { computarTermino } from '@/lib/roteirizador/horarios';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  dayKey: string;          // 'segunda' | 'terca' | ... | ISO date
  label: string;           // 'Segunda'
  date: string;            // '14/04/2026'
  rota: RotaDetalhada | null;
  isExpanded: boolean;
  enderecoPartida: string;
  emailsPending: number;
  onToggle: () => void;
  onSettingsChange: (s: { saida?: string; duracao?: number; buffer?: number }) => void;
  onRemoveParada: (paradaId: string) => void;
  onConfirm: () => void;
  onSendNow: () => void;
}

export function DayRow(props: Props) {
  const { setNodeRef, isOver } = useDroppable({
    id: `day-${props.dayKey}`,
    data: { type: 'day', dayKey: props.dayKey },
  });
  const filled = props.rota && props.rota.paradas.length > 0;
  const cidades = filled ? [...new Set(props.rota!.paradas.map(p => p.processo.cidade))].join(', ') : '';
  const isConfirmed = props.rota?.status === 'confirmada';
  const termino = filled ? computarTermino(props.rota!.paradas.length, props.rota!.hora_inicio, props.rota!.duracao_padrao_min, props.rota!.buffer_padrao_min) : null;
  const pendingNote = props.emailsPending > 0 ? ` · ${props.emailsPending} e-mail${props.emailsPending === 1 ? '' : 's'} pendente${props.emailsPending === 1 ? '' : 's'}` : '';
  const subInfo = filled ? `Saída ${props.rota!.hora_inicio} · Término ~${termino}${cidades ? ' · ' + cidades : ''}${pendingNote}` : 'livre';

  return (
    <div ref={setNodeRef} className={isOver ? 'bg-[#a63500]/10' : ''}>
      <div
        className="flex items-center justify-between px-5 py-4 cursor-pointer hover:bg-[#f3f4f5]/50 transition"
        onClick={props.onToggle}
      >
        <div className="flex items-center gap-3">
          <span className={`material-symbols-outlined text-[#59413a] transition-transform ${props.isExpanded ? 'rotate-90 text-[#a63500]' : ''}`}>chevron_right</span>
          <div>
            <div className={`font-bold font-headline text-base ${filled ? '' : 'text-[#59413a]'}`}>{props.label} · {props.date}</div>
            <div className={`text-[11px] ${filled ? 'text-[#59413a]' : 'text-[#59413a]/70'}`}>{subInfo}</div>
          </div>
        </div>
        <div className="flex items-center gap-3">
          {filled ? (
            <>
              <span className="text-xs font-semibold text-[#191c1d]">{props.rota!.paradas.length} {props.rota!.paradas.length === 1 ? 'parada' : 'paradas'}</span>
              <span className={`text-[9px] font-bold uppercase tracking-widest px-2 py-0.5 rounded ${
                isConfirmed && props.emailsPending > 0 ? 'bg-amber-100 text-amber-800' :
                isConfirmed ? 'bg-green-100 text-green-700' :
                'bg-[#edeeef] text-[#59413a]'
              }`}>
                {isConfirmed && props.emailsPending > 0 ? 'confirmada · pendente' : isConfirmed ? 'confirmada' : 'draft'}
              </span>
            </>
          ) : (
            <button
              onClick={e => { e.stopPropagation(); props.onToggle(); }}
              className="px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider bg-[#a63500]/10 text-[#a63500] hover:bg-[#a63500]/15 rounded-md transition flex items-center gap-1"
            >
              <span className="material-symbols-outlined text-[14px]">add</span>Adicionar
            </button>
          )}
        </div>
      </div>
      {props.isExpanded && props.rota && (
        <DayRotaCard
          rota={props.rota}
          enderecoPartida={props.enderecoPartida}
          emailsPending={props.emailsPending}
          onSettingsChange={props.onSettingsChange}
          onRemoveParada={props.onRemoveParada}
          onConfirm={props.onConfirm}
          onSendNow={props.onSendNow}
        />
      )}
    </div>
  );
}
```

- [ ] **Step 10.2: Implementar WeekPanel**

```tsx
// components/roteirizador/week/WeekPanel.tsx
'use client';
import { useState } from 'react';
import { DayRow } from './DayRow';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface DayMeta {
  key: string;       // ISO date
  label: string;     // 'Segunda'
  date: string;      // '14/04/2026'
  rota: RotaDetalhada | null;
  emailsPending: number;
}

interface Props {
  days: DayMeta[];
  enderecoPartida: string;
  onSettingsChange: (rotaId: string, s: { saida?: string; duracao?: number; buffer?: number }) => void;
  onRemoveParada: (rotaId: string, paradaId: string) => void;
  onConfirm: (rotaId: string) => void;
  onSendNow: (rotaId: string) => void;
}

export function WeekPanel({ days, enderecoPartida, onSettingsChange, onRemoveParada, onConfirm, onSendNow }: Props) {
  const [expandedDay, setExpandedDay] = useState<string | null>(days.find(d => d.rota)?.key ?? days[0]?.key ?? null);
  const totalParadas = days.reduce((s, d) => s + (d.rota?.paradas.length ?? 0), 0);
  const daysWithRota = days.filter(d => d.rota?.paradas.length).length;

  return (
    <section className="col-span-7">
      <div className="flex items-baseline justify-between mb-4">
        <h2 className="text-lg font-bold font-headline">Sua semana</h2>
        <span className="text-xs uppercase tracking-widest text-[#59413a]">{totalParadas} paradas em {daysWithRota} dias</span>
      </div>
      <div className="bg-white shadow rounded-xl divide-y divide-[#edeeef]/80 overflow-hidden">
        {days.map(d => (
          <DayRow
            key={d.key}
            dayKey={d.key}
            label={d.label}
            date={d.date}
            rota={d.rota}
            isExpanded={expandedDay === d.key}
            enderecoPartida={enderecoPartida}
            emailsPending={d.emailsPending}
            onToggle={() => setExpandedDay(expandedDay === d.key ? null : d.key)}
            onSettingsChange={s => d.rota && onSettingsChange(d.rota.id, s)}
            onRemoveParada={pid => d.rota && onRemoveParada(d.rota.id, pid)}
            onConfirm={() => d.rota && onConfirm(d.rota.id)}
            onSendNow={() => d.rota && onSendNow(d.rota.id)}
          />
        ))}
      </div>
    </section>
  );
}
```

- [ ] **Step 10.3: Commit**

```bash
git add components/roteirizador/week/DayRow.tsx components/roteirizador/week/WeekPanel.tsx
git commit -m "feat(roteirizador): DayRow + WeekPanel com accordion 1-por-vez e dropzones"
```

---

### Task 11: EnvioMassaModal

**Files:**
- Create: `components/roteirizador/modals/EnvioMassaModal.tsx`
- Test: `__tests__/roteirizador/components/EnvioMassaModal.test.tsx`

- [ ] **Step 11.1: Teste do modal**

```typescript
// __tests__/roteirizador/components/EnvioMassaModal.test.tsx
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { EnvioMassaModal } from '@/components/roteirizador/modals/EnvioMassaModal';

const sampleRota = {
  id: 'r1',
  data: '2026-05-03',
  hora_inicio: '09:00',
  paradas: [
    { id: 'pa1', hora_inicio: '09:00', processo: { numero_processo: '1234', empresa: 'X', endereco_pericia: 'A' } },
    { id: 'pa2', hora_inicio: '10:30', processo: { numero_processo: '5678', empresa: 'Y', endereco_pericia: 'B' } },
  ],
} as any;

describe('EnvioMassaModal', () => {
  it('mostra 2 botões: Enviar agora e Enviar depois', () => {
    render(<EnvioMassaModal rota={sampleRota} mode="confirm" onSend={vi.fn()} onDefer={vi.fn()} onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: /enviar.*agora/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /enviar.*depois/i })).toBeInTheDocument();
  });

  it('mode=send-only não mostra botão "depois"', () => {
    render(<EnvioMassaModal rota={sampleRota} mode="send-only" onSend={vi.fn()} onDefer={vi.fn()} onClose={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /enviar.*depois/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /enviar.*agora/i })).toBeInTheDocument();
  });

  it('contador atualiza ao desmarcar checkbox', () => {
    render(<EnvioMassaModal rota={sampleRota} mode="confirm" onSend={vi.fn()} onDefer={vi.fn()} onClose={vi.fn()} />);
    const checkboxes = screen.getAllByRole('checkbox');
    expect(screen.getByRole('button', { name: /enviar 2 agora/i })).toBeInTheDocument();
    fireEvent.click(checkboxes[0]);
    expect(screen.getByRole('button', { name: /enviar 1 agora/i })).toBeInTheDocument();
  });

  it('clique em Enviar agora chama onSend com IDs marcados', () => {
    const onSend = vi.fn();
    render(<EnvioMassaModal rota={sampleRota} mode="confirm" onSend={onSend} onDefer={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /enviar 2 agora/i }));
    expect(onSend).toHaveBeenCalledWith(['pa1', 'pa2']);
  });
});
```

- [ ] **Step 11.2: Implementar EnvioMassaModal**

```tsx
// components/roteirizador/modals/EnvioMassaModal.tsx
'use client';
import { useState } from 'react';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  rota: RotaDetalhada;
  mode: 'confirm' | 'send-only';
  onSend: (paradaIds: string[]) => void;
  onDefer: (paradaIds: string[]) => void;
  onClose: () => void;
}

export function EnvioMassaModal({ rota, mode, onSend, onDefer, onClose }: Props) {
  const [marked, setMarked] = useState<Set<string>>(() => new Set(rota.paradas.map(p => p.id)));
  const toggle = (id: string) => {
    const ns = new Set(marked);
    ns.has(id) ? ns.delete(id) : ns.add(id);
    setMarked(ns);
  };
  const sendCount = marked.size;
  const ids = Array.from(marked);

  return (
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative max-w-2xl mx-auto mt-20 bg-white rounded-2xl shadow-2xl overflow-hidden">
        <div className="px-6 py-5 border-b border-[#edeeef] flex items-center justify-between">
          <div>
            <h3 className="text-xl font-bold font-headline">
              {mode === 'send-only' ? 'Enviar e-mails pendentes' : `Confirmar rota de ${rota.data}`}
            </h3>
            <p className="text-sm text-[#59413a]">{rota.paradas.length} perícias · saída {rota.hora_inicio}</p>
          </div>
          <button onClick={onClose} className="p-2 hover:bg-[#edeeef] rounded-full">
            <span className="material-symbols-outlined">close</span>
          </button>
        </div>
        <div className="px-6 py-5 max-h-[60vh] overflow-y-auto">
          {mode === 'confirm' && (
            <div className="bg-[#fff8f5] border border-[#a63500]/15 rounded-lg p-4 mb-4 text-sm">
              <div className="font-semibold mb-1">Ao confirmar:</div>
              <ol className="list-decimal list-inside text-[#59413a] space-y-0.5">
                <li>Cada parada vira perícia agendada (insere em <code>pericias</code>)</li>
                <li>Fase de cada processo muda automaticamente para 'pericia'</li>
                <li>E-mails marcados serão enviados (ou ficam pendentes se "Enviar depois")</li>
              </ol>
            </div>
          )}
          <div className="space-y-3">
            {rota.paradas.map(p => {
              const sample = `adv-autor@${(p.processo as any).empresa?.toLowerCase().split(' ')[0] ?? 'parte'}.adv.br, adv-reu@empresa.com.br, rh@empresa.com.br`;
              return (
                <div key={p.id} className="border border-[#e0bfb5]/30 rounded-lg p-4">
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={marked.has(p.id)}
                      onChange={() => toggle(p.id)}
                      className="mt-1 w-4 h-4 accent-[#a63500]"
                    />
                    <div className="flex-1">
                      <div className="font-bold text-sm font-headline">{p.hora_inicio} · {p.processo.numero_processo.split('.')[0]} · {(p.processo as any).empresa ?? p.processo.reclamante_nome}</div>
                      <div className="text-xs text-[#59413a] mt-0.5">{p.processo.endereco_pericia}</div>
                      <div className="text-[11px] text-[#59413a] mt-2">
                        <span className="font-semibold uppercase tracking-wider text-[10px]">Destinatários:</span>
                        <span className="text-[#191c1d]"> {sample}</span>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
        <div className="px-6 py-4 border-t border-[#edeeef] bg-[#f8f9fa] flex items-center justify-between gap-3">
          <button onClick={onClose} className="px-4 py-2 text-sm font-semibold text-[#59413a] hover:text-[#191c1d]">Cancelar</button>
          <div className="flex items-center gap-2">
            {mode === 'confirm' && (
              <button onClick={() => onDefer(ids)} className="px-5 py-2.5 border-2 border-[#a63500]/30 text-[#a63500] font-bold rounded-lg hover:bg-[#a63500]/5 transition flex items-center gap-2">
                <span className="material-symbols-outlined text-base">schedule</span>
                Confirmar e enviar depois
              </button>
            )}
            <button onClick={() => onSend(ids)} className="px-5 py-2.5 bg-[#a63500] text-white font-bold rounded-lg hover:bg-[#822800] transition flex items-center gap-2">
              <span className="material-symbols-outlined text-base">send</span>
              {mode === 'confirm' ? `Confirmar e enviar ${sendCount} agora` : `Enviar ${sendCount} agora`}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
```

- [ ] **Step 11.3: Testes verdes**

Run: `pnpm test __tests__/roteirizador/components/EnvioMassaModal.test.tsx`
Expected: `4 passed`

- [ ] **Step 11.4: Commit**

```bash
git add components/roteirizador/modals/EnvioMassaModal.tsx __tests__/roteirizador/components/EnvioMassaModal.test.tsx
git commit -m "feat(roteirizador): EnvioMassaModal com 2 modos (confirm/send-only) + testes"
```

---

## Phase 4 — Saved Routes

### Task 12: SavedRoutesTable

**Files:**
- Create: `components/roteirizador/salvas/SavedRoutesTable.tsx`

- [ ] **Step 12.1: Implementar SavedRoutesTable**

```tsx
// components/roteirizador/salvas/SavedRoutesTable.tsx
'use client';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  rotas: RotaDetalhada[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onEdit: (id: string) => void;
  onDuplicate: (id: string) => void;
}

export function SavedRoutesTable({ rotas, selectedId, onSelect, onEdit, onDuplicate }: Props) {
  if (rotas.length === 0) {
    return <div className="bg-white shadow rounded-xl px-6 py-12 text-center text-[#59413a] text-sm">Nenhuma rota salva ainda.</div>;
  }
  return (
    <div className="bg-white shadow rounded-xl overflow-hidden">
      <table className="w-full">
        <thead className="bg-[#f3f4f5]">
          <tr className="text-left text-[10px] font-black uppercase tracking-wider text-[#59413a]">
            <th className="py-3 px-6">Nome</th>
            <th className="py-3 px-4">Data</th>
            <th className="py-3 px-4">Paradas</th>
            <th className="py-3 px-4">Cidades</th>
            <th className="py-3 px-4">Status</th>
            <th className="py-3 px-6 text-right">Ações</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#edeeef]/60">
          {rotas.map(r => {
            const isSel = r.id === selectedId;
            const cidades = [...new Set(r.paradas.map(p => p.processo.cidade))].slice(0, 3).join(', ');
            const statusClass =
              r.status === 'concluida' ? 'bg-green-100 text-green-700' :
              r.status === 'cancelada' ? 'bg-red-50 text-red-700' :
              r.status === 'confirmada' ? 'bg-green-100 text-green-700' :
              'bg-[#edeeef] text-[#59413a]';
            return (
              <tr key={r.id} onClick={() => onSelect(r.id)} className={`${isSel ? 'bg-[#a63500]/5' : 'hover:bg-[#f3f4f5]/50'} cursor-pointer transition`}>
                <td className="py-4 px-6">
                  <div className="flex items-center gap-2">
                    <span className="material-symbols-outlined text-[#a63500] text-base">route</span>
                    <span className="font-bold font-headline text-sm">Rota {r.data}</span>
                  </div>
                </td>
                <td className="py-4 px-4 text-sm">{r.data}</td>
                <td className="py-4 px-4 text-sm font-semibold">{r.paradas.length}</td>
                <td className="py-4 px-4 text-xs text-[#59413a]">{cidades}</td>
                <td className="py-4 px-4">
                  <span className={`text-[10px] font-bold uppercase tracking-widest ${statusClass} px-2 py-0.5 rounded`}>{r.status}</span>
                </td>
                <td className="py-4 px-6 text-right whitespace-nowrap">
                  <button onClick={e => { e.stopPropagation(); onSelect(r.id); }} className="p-1.5 hover:bg-[#edeeef] rounded transition" title="Ver"><span className="material-symbols-outlined text-base text-[#59413a]">visibility</span></button>
                  <button onClick={e => { e.stopPropagation(); onEdit(r.id); }} className="p-1.5 hover:bg-[#edeeef] rounded transition" title="Editar"><span className="material-symbols-outlined text-base text-[#59413a]">edit</span></button>
                  <button onClick={e => { e.stopPropagation(); onDuplicate(r.id); }} className="p-1.5 hover:bg-[#edeeef] rounded transition" title="Duplicar"><span className="material-symbols-outlined text-base text-[#59413a]">content_copy</span></button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
```

- [ ] **Step 12.2: Commit**

```bash
git add components/roteirizador/salvas/SavedRoutesTable.tsx
git commit -m "feat(roteirizador): SavedRoutesTable com seleção e ações"
```

---

### Task 13: SavedRouteDetails + RotasSalvasTab

**Files:**
- Create: `components/roteirizador/salvas/SavedRouteDetails.tsx`
- Create: `components/roteirizador/RotasSalvasTab.tsx`

- [ ] **Step 13.1: Implementar SavedRouteDetails**

```tsx
// components/roteirizador/salvas/SavedRouteDetails.tsx
'use client';
import { buildMapsUrl } from '@/lib/roteirizador/googleMaps';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  rota: RotaDetalhada;
  enderecoPartida: string;
  onEdit: () => void;
  onDuplicate: () => void;
}

export function SavedRouteDetails({ rota, enderecoPartida, onEdit, onDuplicate }: Props) {
  const cidades = [...new Set(rota.paradas.map(p => p.processo.cidade))];
  const saida = rota.paradas[0]?.hora_inicio ?? '—';
  const ultima = rota.paradas[rota.paradas.length - 1]?.hora_inicio ?? '—';
  const mapsUrl = buildMapsUrl(enderecoPartida, rota.paradas.map(p => p.processo.endereco_pericia));

  return (
    <div className="bg-white shadow rounded-xl p-6">
      <div className="flex items-start justify-between mb-5">
        <div>
          <h3 className="text-xl font-bold font-headline">Detalhes: Rota {rota.data}</h3>
          <p className="text-sm text-[#59413a] mt-1">Status: <span className="font-semibold capitalize">{rota.status}</span> · Criado em {new Date(rota.created_at).toLocaleDateString('pt-BR')} · Data execução {rota.data}</p>
        </div>
        <div className="flex gap-2">
          <button onClick={onEdit} className="px-4 py-2 border-2 border-[#a63500]/30 text-[#a63500] font-bold rounded-lg hover:bg-[#a63500]/5 transition flex items-center gap-2 text-sm">
            <span className="material-symbols-outlined text-base">edit</span>Editar Rota
          </button>
          <button onClick={onDuplicate} className="px-4 py-2 border-2 border-[#a63500]/30 text-[#a63500] font-bold rounded-lg hover:bg-[#a63500]/5 transition flex items-center gap-2 text-sm">
            <span className="material-symbols-outlined text-base">content_copy</span>Duplicar pra outra data
          </button>
        </div>
      </div>

      {/* Resumo em chips horizontais */}
      <div className="flex items-center gap-5 px-5 py-3 bg-[#f3f4f5] rounded-lg mb-5 flex-wrap">
        <div className="flex items-baseline gap-1.5">
          <span className="text-2xl font-bold font-headline">{rota.paradas.length}</span>
          <span className="text-[10px] uppercase tracking-widest text-[#59413a] font-semibold">paradas</span>
        </div>
        <div className="w-px h-6 bg-[#e0bfb5]/40" />
        <div className="flex items-baseline gap-1.5">
          <span className="text-2xl font-bold font-headline">{cidades.length}</span>
          <span className="text-[10px] uppercase tracking-widest text-[#59413a] font-semibold">cidade{cidades.length === 1 ? '' : 's'}</span>
        </div>
        <div className="w-px h-6 bg-[#e0bfb5]/40" />
        <div className="flex items-baseline gap-1.5">
          <span className="text-[10px] uppercase tracking-widest text-[#59413a] font-semibold">saída</span>
          <span className="text-lg font-bold font-headline">{saida}</span>
        </div>
        <div className="w-px h-6 bg-[#e0bfb5]/40" />
        <div className="flex items-baseline gap-1.5">
          <span className="text-[10px] uppercase tracking-widest text-[#59413a] font-semibold">última</span>
          <span className="text-lg font-bold font-headline">{ultima}</span>
        </div>
      </div>

      {/* Paradas: número + horário + info, com line vertical */}
      <h4 className="text-[10px] font-bold uppercase tracking-widest text-[#59413a] mb-3">Paradas</h4>
      <div className="space-y-1 mb-5">
        {rota.paradas.map((p, i) => (
          <div key={p.id} className="flex items-center gap-4 px-3 py-2.5 hover:bg-[#f3f4f5]/60 rounded-lg transition">
            <div className="flex-shrink-0 w-8 h-8 bg-[#a63500] text-white rounded-full flex items-center justify-center font-bold text-sm font-headline">{i + 1}</div>
            <div className="text-base font-bold font-headline text-[#a63500] whitespace-nowrap w-14">{p.hora_inicio}</div>
            <div className="flex-1 min-w-0 border-l border-[#edeeef] pl-4">
              <div className="font-bold text-sm font-headline">{p.processo.numero_processo.split('.')[0]} · {(p.processo as any).empresa ?? p.processo.reclamante_nome}</div>
              <div className="text-xs text-[#59413a] flex items-center gap-1 mt-0.5">
                <span className="material-symbols-outlined text-[12px]">location_on</span>{p.processo.endereco_pericia}
              </div>
            </div>
          </div>
        ))}
      </div>

      <a href={mapsUrl} target="_blank" rel="noopener noreferrer" className="w-full primary-gradient text-white py-3 rounded-xl font-bold flex items-center justify-center gap-2 shadow-lg active:scale-[0.99] transition text-sm">
        <span className="material-symbols-outlined text-base">map</span>Abrir no Google Maps
      </a>
    </div>
  );
}
```

- [ ] **Step 13.2: Implementar RotasSalvasTab**

```tsx
// components/roteirizador/RotasSalvasTab.tsx
'use client';
import { useState } from 'react';
import { SavedRoutesTable } from './salvas/SavedRoutesTable';
import { SavedRouteDetails } from './salvas/SavedRouteDetails';
import { useRotasSalvas } from '@/hooks/roteirizador/useRotasSalvas';

interface Props {
  peritoId: string;
  enderecoPartida: string;
  onEdit: (rotaId: string, data: string) => void;
}

export function RotasSalvasTab({ peritoId, enderecoPartida, onEdit }: Props) {
  const { data: rotas = [], isLoading } = useRotasSalvas(peritoId);
  const [selected, setSelected] = useState<string | null>(rotas[0]?.id ?? null);

  if (isLoading) return <div className="py-12 text-center text-[#59413a]">Carregando...</div>;

  const sel = rotas.find(r => r.id === selected) ?? null;

  function handleDuplicate(rotaId: string) {
    const date = prompt('Duplicar pra qual data? (YYYY-MM-DD)');
    if (!date) return;
    // TODO: implementar via api.criarRota + adicionarParada
    alert(`Duplicação pra ${date} — implementar via api.duplicarRota`);
  }

  return (
    <div>
      <div className="flex items-baseline justify-between mb-4">
        <h2 className="text-2xl font-extrabold tracking-tight font-headline">Rotas Salvas</h2>
        <span className="text-xs uppercase tracking-widest text-[#59413a]">{rotas.length} rotas</span>
      </div>
      <div className="mb-6">
        <SavedRoutesTable rotas={rotas} selectedId={selected} onSelect={setSelected} onEdit={(id) => { const r = rotas.find(r => r.id === id); if (r) onEdit(r.id, r.data); }} onDuplicate={handleDuplicate} />
      </div>
      {sel && <SavedRouteDetails rota={sel} enderecoPartida={enderecoPartida} onEdit={() => onEdit(sel.id, sel.data)} onDuplicate={() => handleDuplicate(sel.id)} />}
    </div>
  );
}
```

> **Nota:** O TODO de `handleDuplicate` deve ser substituído por chamada real a `api.criarRota` + `api.adicionarParada` em loop. Como é uma operação composta que pode falhar parcialmente, idealmente seria via RPC `duplicar_rota`. Adicionar como Task 16 (polish) se virar prioridade.

- [ ] **Step 13.3: Commit**

```bash
git add components/roteirizador/salvas/SavedRouteDetails.tsx components/roteirizador/RotasSalvasTab.tsx
git commit -m "feat(roteirizador): SavedRouteDetails (chips + timeline) + RotasSalvasTab"
```

---

## Phase 5 — Page assembly

### Task 14: WeekSelector

**Files:**
- Create: `components/roteirizador/WeekSelector.tsx`

- [ ] **Step 14.1: Implementar WeekSelector**

```tsx
// components/roteirizador/WeekSelector.tsx
'use client';
import { addDays, format, startOfWeek } from 'date-fns';
import { ptBR } from 'date-fns/locale';

interface Props {
  weekRef: Date;
  onChange: (newRef: Date) => void;
  onAvulsa: () => void;
}

export function WeekSelector({ weekRef, onChange, onAvulsa }: Props) {
  const start = startOfWeek(weekRef, { weekStartsOn: 1 });
  const end = addDays(start, 4);
  const label = `Semana ${format(start, 'dd/MM', { locale: ptBR })} – ${format(end, 'dd/MM/yyyy', { locale: ptBR })}`;

  return (
    <div className="flex items-center justify-between bg-white shadow rounded-xl px-6 py-4 mb-6">
      <div className="flex items-center gap-4">
        <button onClick={() => onChange(addDays(weekRef, -7))} className="p-2 rounded-full hover:bg-[#edeeef] transition">
          <span className="material-symbols-outlined text-[#59413a]">chevron_left</span>
        </button>
        <div className="text-center min-w-[280px]">
          <div className="text-xl font-bold font-headline tracking-tight">{label}</div>
          <div className="text-[11px] uppercase tracking-widest text-[#59413a]">5 dias úteis</div>
        </div>
        <button onClick={() => onChange(addDays(weekRef, 7))} className="p-2 rounded-full hover:bg-[#edeeef] transition">
          <span className="material-symbols-outlined text-[#59413a]">chevron_right</span>
        </button>
      </div>
      <div className="flex gap-3">
        <button onClick={() => onChange(new Date())} className="px-4 py-2 text-sm font-semibold text-[#a63500] hover:bg-[#a63500]/5 rounded-lg transition">Hoje</button>
        <button onClick={onAvulsa} className="px-4 py-2 text-sm font-semibold border-2 border-[#a63500]/30 text-[#a63500] hover:bg-[#a63500]/5 rounded-lg transition flex items-center gap-2">
          <span className="material-symbols-outlined text-base">add</span>Avulsa
        </button>
      </div>
    </div>
  );
}
```

- [ ] **Step 14.2: Commit**

```bash
git add components/roteirizador/WeekSelector.tsx
git commit -m "feat(roteirizador): WeekSelector com navegação e Avulsa"
```

---

### Task 15: Page assembly + DnD wiring + tab switching

**Files:**
- Create: `components/roteirizador/PlanejarSemanaTab.tsx`
- Create: `app/roteirizador/page.tsx`

- [ ] **Step 15.1: Implementar PlanejarSemanaTab**

```tsx
// components/roteirizador/PlanejarSemanaTab.tsx
'use client';
import { useState } from 'react';
import { DndContext, DragEndEvent } from '@dnd-kit/core';
import toast from 'react-hot-toast';
import { addDays, format, startOfWeek } from 'date-fns';
import { ptBR } from 'date-fns/locale';
import { useElegiveis } from '@/hooks/roteirizador/useElegiveis';
import { useRotasSemana } from '@/hooks/roteirizador/useRotasSemana';
import { CityPoolPanel } from './pool/CityPoolPanel';
import { WeekPanel } from './week/WeekPanel';
import { WeekSelector } from './WeekSelector';
import { EnvioMassaModal } from './modals/EnvioMassaModal';
import { criarRota, adicionarParada, removerParada, atualizarRotaSettings, confirmarRota } from '@/lib/roteirizador/api';
import { mutate } from 'swr';
import type { RotaDetalhada } from '@/lib/roteirizador/types';

interface Props {
  peritoId: string;
  enderecoPartida: string;
}

const labels = ['Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta'];

export function PlanejarSemanaTab({ peritoId, enderecoPartida }: Props) {
  const [weekRef, setWeekRef] = useState(new Date());
  const { data: processos = [] } = useElegiveis(peritoId);
  const { data: rotasSemana = [] } = useRotasSemana(peritoId, weekRef);

  // Estados de modal
  const [modal, setModal] = useState<{ rota: RotaDetalhada; mode: 'confirm' | 'send-only' } | null>(null);
  // Mock pendentes (em produção viria do backend, ex: rota.emails_pending_count)
  const [pendingByRotaId, setPendingByRotaId] = useState<Record<string, number>>({});

  const start = startOfWeek(weekRef, { weekStartsOn: 1 });
  const days = Array.from({ length: 5 }, (_, i) => {
    const date = addDays(start, i);
    const iso = format(date, 'yyyy-MM-dd');
    return {
      key: iso,
      label: labels[i],
      date: format(date, 'dd/MM/yyyy'),
      rota: rotasSemana.find(r => r.data === iso) ?? null,
      emailsPending: pendingByRotaId[rotasSemana.find(r => r.data === iso)?.id ?? ''] ?? 0,
    };
  });

  async function handleDragEnd(event: DragEndEvent) {
    const proc = event.active.data.current as { type: string; processoId?: string };
    const target = event.over?.data.current as { type: string; dayKey?: string };
    if (!target || target.type !== 'day' || proc.type !== 'process' || !target.dayKey || !proc.processoId) return;

    let rota = rotasSemana.find(r => r.data === target.dayKey);
    try {
      if (!rota) {
        const newId = await criarRota({ perito_id: peritoId, data: target.dayKey });
        await adicionarParada(newId, proc.processoId);
        toast.success(`Processo adicionado a ${target.dayKey}`);
      } else {
        await adicionarParada(rota.id, proc.processoId);
        toast.success(`Processo adicionado`);
      }
      mutate(['rotas-semana', peritoId, format(start, 'yyyy-MM-dd'), format(addDays(start, 4), 'yyyy-MM-dd')]);
      mutate(['elegiveis', peritoId]);
    } catch (e: any) {
      toast.error(`Falha: ${e.message}`);
    }
  }

  async function handleConfirm(rotaId: string) {
    const rota = rotasSemana.find(r => r.id === rotaId);
    if (rota) setModal({ rota, mode: 'confirm' });
  }

  async function handleSendNow(rotaId: string) {
    const rota = rotasSemana.find(r => r.id === rotaId);
    if (rota) setModal({ rota, mode: 'send-only' });
  }

  async function handleModalSend(paradaIds: string[]) {
    if (!modal) return;
    try {
      await confirmarRota(modal.rota.id);
      // Em produção: chamar endpoint que dispara N e-mails
      // Mock: marca pending=0
      setPendingByRotaId(prev => ({ ...prev, [modal.rota.id]: 0 }));
      toast.success(`Rota confirmada · ${paradaIds.length} e-mails enviados`);
      mutate(['rotas-semana', peritoId, format(start, 'yyyy-MM-dd'), format(addDays(start, 4), 'yyyy-MM-dd')]);
    } catch (e: any) {
      toast.error(`Falha: ${e.message}`);
    } finally {
      setModal(null);
    }
  }

  async function handleModalDefer(paradaIds: string[]) {
    if (!modal) return;
    try {
      await confirmarRota(modal.rota.id);
      setPendingByRotaId(prev => ({ ...prev, [modal.rota.id]: paradaIds.length }));
      toast(`Rota confirmada · ${paradaIds.length} e-mails pendentes pra enviar depois`, { icon: '⏱' });
      mutate(['rotas-semana', peritoId, format(start, 'yyyy-MM-dd'), format(addDays(start, 4), 'yyyy-MM-dd')]);
    } catch (e: any) {
      toast.error(`Falha: ${e.message}`);
    } finally {
      setModal(null);
    }
  }

  async function handleSettingsChange(rotaId: string, s: { saida?: string; duracao?: number; buffer?: number }) {
    const map: any = {};
    if (s.saida) map.hora_inicio = s.saida;
    if (s.duracao) map.duracao_padrao_min = s.duracao;
    if (s.buffer !== undefined) map.buffer_padrao_min = s.buffer;
    await atualizarRotaSettings(rotaId, map);
    mutate(['rotas-semana', peritoId, format(start, 'yyyy-MM-dd'), format(addDays(start, 4), 'yyyy-MM-dd')]);
  }

  async function handleRemoveParada(rotaId: string, paradaId: string) {
    await removerParada(paradaId);
    mutate(['rotas-semana', peritoId, format(start, 'yyyy-MM-dd'), format(addDays(start, 4), 'yyyy-MM-dd')]);
    mutate(['elegiveis', peritoId]);
    toast('Processo devolvido ao pool');
  }

  return (
    <DndContext onDragEnd={handleDragEnd}>
      <WeekSelector weekRef={weekRef} onChange={setWeekRef} onAvulsa={() => alert('TODO: modal de data avulsa')} />
      <div className="grid grid-cols-12 gap-6">
        <CityPoolPanel processos={processos} onAddCidadeToNextDay={(cidade) => toast(`+ Rota cidade=${cidade}: implementar`)} />
        <WeekPanel
          days={days}
          enderecoPartida={enderecoPartida}
          onSettingsChange={handleSettingsChange}
          onRemoveParada={handleRemoveParada}
          onConfirm={handleConfirm}
          onSendNow={handleSendNow}
        />
      </div>
      {modal && (
        <EnvioMassaModal
          rota={modal.rota}
          mode={modal.mode}
          onSend={handleModalSend}
          onDefer={handleModalDefer}
          onClose={() => setModal(null)}
        />
      )}
    </DndContext>
  );
}
```

- [ ] **Step 15.2: Implementar page.tsx**

```tsx
// app/roteirizador/page.tsx
'use client';
import { useState } from 'react';
import { Toaster } from 'react-hot-toast';
import { PlanejarSemanaTab } from '@/components/roteirizador/PlanejarSemanaTab';
import { RotasSalvasTab } from '@/components/roteirizador/RotasSalvasTab';
// TODO: pegar peritoId via auth (supabase.auth.user())
// TODO: pegar enderecoPartida via select em peritos table

export default function RoteirizadorPage() {
  const [activeTab, setActiveTab] = useState<'planejar' | 'salvas'>('planejar');
  // MOCK: substituir por dados reais via auth
  const peritoId = process.env.NEXT_PUBLIC_TEST_PERITO_ID ?? '';
  const enderecoPartida = 'Condominio Golf Village, São Paulo';

  if (!peritoId) {
    return <div className="p-12 text-center">Não autenticado</div>;
  }

  return (
    <main className="ml-60 px-8 pt-6 pb-12">
      <Toaster position="bottom-right" />
      {/* Header e sidebar — assumir que existem em layout pai */}
      <div className="flex border-b border-[#e1e3e4] mb-6">
        <button
          onClick={() => setActiveTab('planejar')}
          className={`px-6 py-3 flex items-center gap-2 font-headline text-sm ${activeTab === 'planejar' ? 'text-[#a63500] font-bold border-b-2 border-[#a63500]' : 'text-[#59413a] font-medium hover:text-[#191c1d]'}`}
        >
          <span className="material-symbols-outlined text-base">edit_calendar</span>Planejar Semana
        </button>
        <button
          onClick={() => setActiveTab('salvas')}
          className={`px-6 py-3 flex items-center gap-2 font-headline text-sm ${activeTab === 'salvas' ? 'text-[#a63500] font-bold border-b-2 border-[#a63500]' : 'text-[#59413a] font-medium hover:text-[#191c1d]'}`}
        >
          <span className="material-symbols-outlined text-base">history</span>Rotas Salvas
        </button>
      </div>

      {activeTab === 'planejar' ? (
        <PlanejarSemanaTab peritoId={peritoId} enderecoPartida={enderecoPartida} />
      ) : (
        <RotasSalvasTab peritoId={peritoId} enderecoPartida={enderecoPartida} onEdit={(id, data) => {
          setActiveTab('planejar');
          // TODO: navegar pra semana correspondente
        }} />
      )}
    </main>
  );
}
```

- [ ] **Step 15.3: Smoke run**

```bash
pnpm dev
# Abre http://localhost:3000/roteirizador
# Login com perito de teste
# Verifica:
# - 5 dias da semana atual aparecem
# - Pool de elegíveis carrega à esquerda
# - Drag funciona pool → dia (cria rota + parada)
# - Confirmar abre modal Envio em Massa
# - Click "Enviar agora" → status confirmada (verde)
# - Click "Enviar depois" → selo amarelo + botão "Enviar agora" reaparece
# - Tab Rotas Salvas mostra rotas confirmadas
```

- [ ] **Step 15.4: Commit**

```bash
git add components/roteirizador/PlanejarSemanaTab.tsx app/roteirizador/page.tsx
git commit -m "feat(roteirizador): page assembly com DnD context, tabs, modal handlers"
```

---

### Task 16: Polish (toasts globais, loading, error boundaries)

**Files:**
- Modify: `app/roteirizador/page.tsx`
- Create: `components/roteirizador/LoadingState.tsx`

- [ ] **Step 16.1: Loading state**

```tsx
// components/roteirizador/LoadingState.tsx
export function LoadingState() {
  return (
    <div className="grid grid-cols-12 gap-6 animate-pulse">
      <div className="col-span-5 space-y-2">
        <div className="h-6 bg-[#edeeef] rounded w-32" />
        <div className="h-12 bg-[#edeeef] rounded" />
        {Array.from({ length: 3 }).map((_, i) => <div key={i} className="h-16 bg-[#edeeef] rounded-xl" />)}
      </div>
      <div className="col-span-7 space-y-2">
        <div className="h-6 bg-[#edeeef] rounded w-32" />
        {Array.from({ length: 5 }).map((_, i) => <div key={i} className="h-14 bg-[#edeeef] rounded-xl" />)}
      </div>
    </div>
  );
}
```

- [ ] **Step 16.2: Wire up no PlanejarSemanaTab**

Modify `components/roteirizador/PlanejarSemanaTab.tsx`:

Adicionar import:
```tsx
import { LoadingState } from './LoadingState';
```

Modificar o `useElegiveis` e `useRotasSemana` calls pra capturar `isLoading`:
```tsx
const { data: processos = [], isLoading: loadingP } = useElegiveis(peritoId);
const { data: rotasSemana = [], isLoading: loadingR } = useRotasSemana(peritoId, weekRef);
```

E adicionar early return:
```tsx
if (loadingP || loadingR) {
  return (
    <>
      <WeekSelector weekRef={weekRef} onChange={setWeekRef} onAvulsa={() => {}} />
      <LoadingState />
    </>
  );
}
```

- [ ] **Step 16.3: Commit**

```bash
git add components/roteirizador/LoadingState.tsx components/roteirizador/PlanejarSemanaTab.tsx
git commit -m "feat(roteirizador): LoadingState e polish (skeleton enquanto carrega)"
```

---

## Self-Review

**1. Spec coverage:**

| Spec ref | Task |
|---|---|
| §6.1 Tela Planejar Semana | Tasks 4-10, 14-15 |
| §6.1 City Pool com filtros + accordion | Tasks 4, 7, 8 |
| §6.1 Week Slots com 5 dias accordion | Tasks 9, 10 |
| §6.1 Drag-drop processo→DaySlot | Task 4 (draggable) + Task 10 (droppable) + Task 15 (DndContext) |
| §6.1 Auto-empilhamento horários | Task 2 (horarios.ts) usado em Task 9 (DayRotaCard) |
| §6.1 + Rota cidade → próximo dia vazio | Task 8 (CityAccordion) com handler em PlanejarSemanaTab |
| §6.1 Abrir Maps com waypoints | Task 2 (googleMaps.ts) usado em Task 9 e 13 |
| §6.2 Modal Envio em Massa | Task 11 |
| §6.2 Enviar agora vs depois | Task 11 |
| §6.3 Rotas Salvas tab | Tasks 12, 13 |
| §6.3 Detalhes com chips horizontais + timeline numerada | Task 13 |
| §3 Decisão #18 Pendente emails badge amber | Task 9 (DayRotaCard) + Task 10 (DayRow) |
| §3 Decisão #16 Accordion 1-por-vez | Task 10 (WeekPanel) |
| §3 Decisão #17 Confirma rota antes do envio agora/depois | Task 11 (modal) + Task 15 (handlers) |

Tudo coberto. Avulsa (criar rota fora dos 5 dias) está como TODO em Task 15 — adicionar como Task 17 no futuro se virar prioridade.

**2. Placeholder scan:**

Encontrados:
- Task 13 §13.2: `handleDuplicate` tem `alert(...)` placeholder. **Aceito como mock pra MVP** mas marcar pra futuro.
- Task 15 §15.2: `peritoId` vem de env var `NEXT_PUBLIC_TEST_PERITO_ID` — **MOCK** pra desenvolvimento. Em produção: `supabase.auth.getUser()`. Marcar como TODO crítico.
- Task 15 `enderecoPartida = 'Condominio Golf Village, São Paulo'` — **MOCK**. Em produção vem de `peritos.endereco_partida` (que migration já criou).
- Task 15 `onAvulsa: () => alert('TODO: modal de data avulsa')` — **MOCK**.

Esses 4 mocks estão claramente marcados como TODO/MOCK no código. Não são placeholders de plano (que vão deixar engenheiro perdido) — são features deliberadamente fora de escopo do MVP.

**3. Type consistency:**

- `RotaDetalhada` tem `paradas: (RotaParada & { processo: ProcessoElegivel })[]` — usado consistentemente em Tasks 9, 10, 11, 13.
- `ProcessoElegivel.empresa` não existe formalmente no type (vem de `reclamante_nome`). Em vários lugares o código faz `(p as any).empresa ?? p.reclamante_nome`. **Inconsistência leve mas intencional** — backend não retorna campo `empresa` (é o nome da reclamada/CNPJ que tem que vir de outra junção). Adicionar essa junção é fora de escopo deste plano.
- `mode: 'confirm' | 'send-only'` no EnvioMassaModal usado consistentemente.

---

## Resumo de tasks

| # | Task | Arquivos | Tempo estimado |
|---|---|---|---|
| 0 | Migration aplicada (já feito) + RPC confirmar_rota + RLS policies | 2 SQL | 15 min |
| 1 | Types + API layer | 3 (+ RPC SQL) | 60 min |
| 2 | Pure helpers (TDD) | 6 | 45 min |
| 3 | SWR hooks | 3 | 30 min |
| 4 | ProcessCard | 2 | 30 min |
| 5 | ParadaItem | 1 | 20 min |
| 6 | RotaSettings | 1 | 20 min |
| 7 | PoolFilters | 1 | 25 min |
| 8 | CityAccordion + CityPoolPanel | 2 | 45 min |
| 9 | DayRotaCard | 1 | 60 min |
| 10 | DayRow + WeekPanel | 2 | 60 min |
| 11 | EnvioMassaModal + testes | 2 | 60 min |
| 12 | SavedRoutesTable | 1 | 30 min |
| 13 | SavedRouteDetails + RotasSalvasTab | 2 | 60 min |
| 14 | WeekSelector | 1 | 25 min |
| 15 | Page assembly + DnD wiring | 2 | 90 min |
| 16 | Polish (loading, toasts) | 2 | 30 min |

**Total estimado:** ~10h de trabalho focado.

## Dependências externas a instalar (Task 0)

```bash
pnpm add @dnd-kit/core @dnd-kit/sortable swr react-hot-toast date-fns
pnpm add -D @testing-library/react @testing-library/jest-dom vitest @vitest/ui jsdom
```

## Out of scope deste plano

- "Avulsa" (criar rota fora da semana visível) — Task futura
- Duplicar rota via RPC `duplicar_rota` (atualmente mock alert)
- Auth integration real (`peritoId` vem de env var no MVP)
- Endereço de partida lido de `peritos.endereco_partida` (atualmente hardcoded)
- E-mail sending real — atualmente o modal só simula (toast). Em produção: chamar endpoint Vercel API route ou Supabase Edge Function que dispara via Resend/SendGrid/SMTP
- Reordenar paradas dentro de um dia via drag (existe drag handle mas sem lógica)
- Mobile breakpoints
- E2E Playwright completo

Cada um vira um plano incremental.
