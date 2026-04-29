# Roteirizador — Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Entregar o módulo Python `Motores/atual/rota/` (CRUD, ordenação, confirmação), a migration do Supabase (`rotas`, `rota_paradas`, `peritos.endereco_partida`, `processos.data_limite`), e a CLI mínima — testados, prontos pro frontend Next.js consumir via PostgREST.

**Architecture:** Módulo Python organizado em arquivos focados (modelo, elegibilidade, ordenacao, confirmacao). Acesso ao Supabase via helpers HTTP existentes (`database.supabase._http`). Confirmação reusa `database.supabase.pericias.upsert_pericia` para que a fase derive automaticamente via `database.fases.derive_fase`. Lógica pura (ordenação) com TDD; CRUD com mocks de HTTP. Smoke test E2E manual contra Supabase staging.

**Tech Stack:** Python 3.9+, `unittest.TestCase` + pytest, helpers HTTP existentes do SmartFlow, Supabase via PostgREST, MCP `mcp__supabase-smartflow__supabase_sql` para aplicar migration.

**Spec:** [`Motores/atual/docs/specs/2026-04-29-roteirizador-design.md`](../specs/2026-04-29-roteirizador-design.md)

---

## File Structure

**Novos arquivos:**

```
Motores/atual/database/migrations/
└── 2026-04-29-roteirizador.sql

Motores/atual/rota/
├── __init__.py            # exports públicos (criar_rota, listar_elegiveis, etc.)
├── modelo.py              # CRUD rotas + paradas
├── elegibilidade.py       # listar processos em fase=agendamento + filtros
├── ordenacao.py           # agrupar_por_cidade + auto_empilhar_horarios (lógica pura)
├── confirmacao.py         # confirmar_rota (UPSERT pericias → fase deriva)
├── cli.py                 # CLI debug (criar/listar/confirmar)
└── tests/
    ├── __init__.py
    ├── test_ordenacao.py       # unit (lógica pura, sem DB)
    ├── test_modelo.py          # unit (mock HTTP)
    ├── test_elegibilidade.py   # unit (mock HTTP)
    ├── test_confirmacao.py     # unit (mock HTTP)
    └── test_e2e_integracao.py  # integração contra staging (manual)
```

**Modificados:**

- `Motores/atual/pyproject.toml` — adicionar `"rota*"` aos includes do setuptools

---

## Phase 1 — Database Migration

### Task 1: Escrever e aplicar migration

**Files:**
- Create: `Motores/atual/database/migrations/2026-04-29-roteirizador.sql`

- [ ] **Step 1.1: Criar arquivo de migration**

Conteúdo completo:

```sql
-- Migration: Roteirizador (rotas, paradas, endereço de partida, data limite)
-- Data: 2026-04-29
-- Spec: Motores/atual/docs/specs/2026-04-29-roteirizador-design.md

-- ============================================================
-- 1) peritos.endereco_partida (migrar de localStorage)
-- ============================================================
ALTER TABLE peritos ADD COLUMN IF NOT EXISTS endereco_partida TEXT;
COMMENT ON COLUMN peritos.endereco_partida IS
    'Endereço de partida padrão para montagem de rotas. Cross-device.';

-- ============================================================
-- 2) processos.data_limite (dispara badge URGENTE no Roteirizador)
-- ============================================================
ALTER TABLE processos ADD COLUMN IF NOT EXISTS data_limite DATE;
COMMENT ON COLUMN processos.data_limite IS
    'Data limite explícita (definida pelo perito ou juiz). Usada para urgência: <=7 dias = urgente.';
CREATE INDEX IF NOT EXISTS idx_processos_data_limite
    ON processos(data_limite) WHERE data_limite IS NOT NULL;

-- ============================================================
-- 3) rotas (uma rota = um dia de perícias)
-- ============================================================
CREATE TABLE IF NOT EXISTS rotas (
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
CREATE UNIQUE INDEX IF NOT EXISTS idx_rotas_perito_data ON rotas(perito_id, data);
CREATE INDEX IF NOT EXISTS idx_rotas_perito_status ON rotas(perito_id, status);
COMMENT ON TABLE rotas IS 'Rota = um dia de perícias planejadas pelo perito';

-- ============================================================
-- 4) rota_paradas (cada parada = um processo dentro da rota)
-- ============================================================
CREATE TABLE IF NOT EXISTS rota_paradas (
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
CREATE UNIQUE INDEX IF NOT EXISTS idx_paradas_rota_processo ON rota_paradas(rota_id, processo_id);
CREATE INDEX IF NOT EXISTS idx_paradas_processo ON rota_paradas(processo_id);
CREATE INDEX IF NOT EXISTS idx_paradas_rota_ordem ON rota_paradas(rota_id, ordem);
COMMENT ON TABLE rota_paradas IS 'Cada parada é um processo dentro de uma rota, com ordem e horário';

-- ============================================================
-- 5) Trigger: updated_at em rotas
-- ============================================================
CREATE OR REPLACE FUNCTION trigger_set_updated_at_rotas()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS rotas_updated_at ON rotas;
CREATE TRIGGER rotas_updated_at
    BEFORE UPDATE ON rotas
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at_rotas();
```

- [ ] **Step 1.2: Aplicar migration via MCP Supabase**

Use o tool `mcp__supabase-smartflow__supabase_sql` com o conteúdo do arquivo. Se o tool pedir confirmação, aprovar. Se aplicar parcialmente, rodar de novo (DDL é idempotente com `IF NOT EXISTS` / `IF NOT EXISTS`).

- [ ] **Step 1.3: Verificar schema aplicado**

Run via `mcp__supabase-smartflow__supabase_tables`:
```
expected output: tabelas 'rotas' e 'rota_paradas' presentes
```

Run via `mcp__supabase-smartflow__supabase_columns` com `table='peritos'`:
```
expected: coluna 'endereco_partida' (TEXT)
```

Run via `mcp__supabase-smartflow__supabase_columns` com `table='processos'`:
```
expected: coluna 'data_limite' (DATE)
```

- [ ] **Step 1.4: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/database/migrations/2026-04-29-roteirizador.sql
git commit -m "feat(roteirizador): migration — rotas, rota_paradas, peritos.endereco_partida, processos.data_limite"
```

---

## Phase 2 — Module Bootstrap

### Task 2: Criar pacote `rota/` e registrar em pyproject

**Files:**
- Create: `Motores/atual/rota/__init__.py`
- Create: `Motores/atual/rota/tests/__init__.py`
- Modify: `Motores/atual/pyproject.toml:38-45` (adicionar `"rota*"` aos includes)

- [ ] **Step 2.1: Criar `rota/__init__.py` (placeholder)**

Conteúdo:

```python
"""SmartFlow — Roteirizador.

Módulo de planejamento de rotas de perícias (1 dia = 1 rota).

Submódulos:
  - modelo:        CRUD de rotas e paradas
  - elegibilidade: listagem de processos elegíveis (fase='agendamento')
  - ordenacao:     agrupar por cidade + auto-empilhar horários
  - confirmacao:   confirmar rota (insere pericias, dispara fase=pericia)
  - cli:           CLI mínima de debug

Spec: Motores/atual/docs/specs/2026-04-29-roteirizador-design.md
"""

# Exports preenchidos conforme submódulos forem criados.
__all__ = []
```

- [ ] **Step 2.2: Criar `rota/tests/__init__.py` (vazio)**

Conteúdo:

```python
```

- [ ] **Step 2.3: Adicionar `"rota*"` em pyproject.toml**

Editar `Motores/atual/pyproject.toml` linhas 38-45 — adicionar `"rota*"` à lista include:

```toml
include = [
    "checklist*",
    "database*",
    "esclarecimentos*",
    "extrator*",
    "honorarios*",
    "laudo*",
    "rota*",
]
```

- [ ] **Step 2.4: Reinstalar pacote em modo editable**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
pip install -e .
```

Expected output (snippet): `Successfully installed smartflow-0.1.0`

- [ ] **Step 2.5: Verificar import**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -c "import rota; print(rota.__doc__[:50])"
```

Expected output: `SmartFlow — Roteirizador.` (primeiros 50 chars do docstring)

- [ ] **Step 2.6: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/__init__.py Motores/atual/rota/tests/__init__.py Motores/atual/pyproject.toml
git commit -m "feat(roteirizador): bootstrap do pacote rota/ + registro em pyproject"
```

---

## Phase 3 — Lógica Pura (TDD)

### Task 3: `ordenacao.agrupar_por_cidade`

Função pura: recebe lista de paradas (com `cidade`), retorna lista ordenada agrupando paradas da mesma cidade.

**Files:**
- Create: `Motores/atual/rota/ordenacao.py`
- Create: `Motores/atual/rota/tests/test_ordenacao.py`

- [ ] **Step 3.1: Escrever teste falhante**

Criar `Motores/atual/rota/tests/test_ordenacao.py`:

```python
"""Testes de rota.ordenacao — lógica pura, sem dependência de Supabase."""
from __future__ import annotations
import unittest

from rota.ordenacao import agrupar_por_cidade


class TestAgruparPorCidade(unittest.TestCase):

    def test_paradas_mesmo_grupo_ficam_juntas(self):
        paradas = [
            {"id": "1", "cidade": "São Paulo"},
            {"id": "2", "cidade": "Osasco"},
            {"id": "3", "cidade": "São Paulo"},
            {"id": "4", "cidade": "Osasco"},
        ]
        result = agrupar_por_cidade(paradas)
        cidades_em_ordem = [p["cidade"] for p in result]
        # Cada cidade aparece em bloco contíguo
        self.assertEqual(cidades_em_ordem.count("São Paulo"), 2)
        self.assertEqual(cidades_em_ordem.count("Osasco"), 2)
        for i in range(len(cidades_em_ordem) - 1):
            if cidades_em_ordem[i] == cidades_em_ordem[i + 1]:
                continue
            # Quando muda de cidade, não pode voltar pra primeira
            self.assertNotIn(cidades_em_ordem[i], cidades_em_ordem[i + 2:])

    def test_uma_cidade_so_preserva_ordem(self):
        paradas = [
            {"id": "1", "cidade": "São Paulo"},
            {"id": "2", "cidade": "São Paulo"},
            {"id": "3", "cidade": "São Paulo"},
        ]
        result = agrupar_por_cidade(paradas)
        self.assertEqual([p["id"] for p in result], ["1", "2", "3"])

    def test_lista_vazia_retorna_vazia(self):
        self.assertEqual(agrupar_por_cidade([]), [])

    def test_cidade_em_branco_vai_pro_fim(self):
        paradas = [
            {"id": "1", "cidade": ""},
            {"id": "2", "cidade": "São Paulo"},
            {"id": "3", "cidade": None},
        ]
        result = agrupar_por_cidade(paradas)
        # Cidade preenchida vem primeiro
        self.assertEqual(result[0]["id"], "2")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3.2: Rodar teste — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_ordenacao.py -v
```

Expected: `ERROR rota/tests/test_ordenacao.py — ImportError: cannot import name 'agrupar_por_cidade'` (módulo `rota.ordenacao` ainda não existe)

- [ ] **Step 3.3: Implementar `agrupar_por_cidade`**

Criar `Motores/atual/rota/ordenacao.py`:

```python
"""Ordenação de paradas: agrupar por cidade + auto-empilhar horários.

Lógica 100% pura — sem dependência de banco de dados.
"""
from __future__ import annotations

from datetime import time, datetime, timedelta
from typing import Iterable


def agrupar_por_cidade(paradas: list[dict]) -> list[dict]:
    """Reordena paradas agrupando as da mesma cidade contiguamente.

    Mantém a ordem relativa de paradas na mesma cidade. Cidades vazias
    (None ou string em branco) vão pro fim. A primeira ocorrência de cada
    cidade define a posição do grupo.

    Args:
        paradas: lista de dicts com pelo menos a chave 'cidade'.

    Returns:
        Nova lista (não muta a entrada) com paradas agrupadas.
    """
    if not paradas:
        return []

    # Mapeia cidade → posição da primeira ocorrência (preserva ordem de chegada)
    primeira_pos: dict[str, int] = {}
    for i, p in enumerate(paradas):
        cidade = (p.get("cidade") or "").strip()
        if cidade and cidade not in primeira_pos:
            primeira_pos[cidade] = i

    def chave(p: dict) -> tuple[int, int]:
        cidade = (p.get("cidade") or "").strip()
        if not cidade:
            # Cidade vazia → vai pro fim
            return (10**9, paradas.index(p))
        return (primeira_pos[cidade], paradas.index(p))

    return sorted(paradas, key=chave)
```

- [ ] **Step 3.4: Rodar teste — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_ordenacao.py::TestAgruparPorCidade -v
```

Expected: `4 passed`

- [ ] **Step 3.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/ordenacao.py Motores/atual/rota/tests/test_ordenacao.py
git commit -m "feat(roteirizador): ordenacao.agrupar_por_cidade + testes unitários"
```

---

### Task 4: `ordenacao.auto_empilhar_horarios`

Função pura: recebe paradas (já ordenadas), `hora_inicio`, `duracao_min`, `buffer_min` — retorna paradas com `hora_inicio` e `hora_fim` calculados sequencialmente.

**Files:**
- Modify: `Motores/atual/rota/ordenacao.py` (adicionar função)
- Modify: `Motores/atual/rota/tests/test_ordenacao.py` (adicionar TestCase)

- [ ] **Step 4.1: Adicionar teste falhante**

Adicionar ao final de `Motores/atual/rota/tests/test_ordenacao.py` (antes de `if __name__`):

```python
from datetime import time
from rota.ordenacao import auto_empilhar_horarios


class TestAutoEmpilharHorarios(unittest.TestCase):

    def test_3_paradas_1h_30min_buffer_a_partir_das_9h(self):
        paradas = [{"id": "1"}, {"id": "2"}, {"id": "3"}]
        result = auto_empilhar_horarios(
            paradas, hora_inicio=time(9, 0), duracao_min=60, buffer_min=30
        )
        self.assertEqual(result[0]["hora_inicio"], time(9, 0))
        self.assertEqual(result[0]["hora_fim"], time(10, 0))
        self.assertEqual(result[1]["hora_inicio"], time(10, 30))
        self.assertEqual(result[1]["hora_fim"], time(11, 30))
        self.assertEqual(result[2]["hora_inicio"], time(12, 0))
        self.assertEqual(result[2]["hora_fim"], time(13, 0))

    def test_uma_parada_so(self):
        result = auto_empilhar_horarios(
            [{"id": "x"}], hora_inicio=time(8, 0), duracao_min=45, buffer_min=15
        )
        self.assertEqual(result[0]["hora_inicio"], time(8, 0))
        self.assertEqual(result[0]["hora_fim"], time(8, 45))

    def test_lista_vazia(self):
        self.assertEqual(
            auto_empilhar_horarios([], time(9, 0), 60, 30),
            []
        )

    def test_nao_muta_entrada(self):
        paradas = [{"id": "1"}]
        original = [dict(p) for p in paradas]
        auto_empilhar_horarios(paradas, time(9, 0), 60, 30)
        self.assertEqual(paradas, original)
```

- [ ] **Step 4.2: Rodar teste — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_ordenacao.py::TestAutoEmpilharHorarios -v
```

Expected: `ImportError: cannot import name 'auto_empilhar_horarios'`

- [ ] **Step 4.3: Implementar `auto_empilhar_horarios`**

Adicionar ao final de `Motores/atual/rota/ordenacao.py`:

```python
def auto_empilhar_horarios(
    paradas: list[dict],
    hora_inicio: time,
    duracao_min: int,
    buffer_min: int,
) -> list[dict]:
    """Empilha horários sequencialmente em cada parada.

    Para a parada N (zero-indexed):
        hora_inicio_N = hora_inicio + N * (duracao_min + buffer_min)
        hora_fim_N    = hora_inicio_N + duracao_min

    Args:
        paradas: lista de dicts (qualquer outro campo é preservado).
        hora_inicio: time da primeira parada.
        duracao_min: duração de cada parada em minutos (>= 1).
        buffer_min: tempo de deslocamento/buffer entre paradas em minutos (>= 0).

    Returns:
        Nova lista com hora_inicio e hora_fim preenchidos. Não muta a entrada.
    """
    if not paradas:
        return []
    if duracao_min < 1:
        raise ValueError("duracao_min deve ser >= 1")
    if buffer_min < 0:
        raise ValueError("buffer_min deve ser >= 0")

    base = datetime.combine(datetime.today(), hora_inicio)
    incremento_min = duracao_min + buffer_min

    out: list[dict] = []
    for i, p in enumerate(paradas):
        novo = dict(p)  # cópia rasa
        inicio_dt = base + timedelta(minutes=i * incremento_min)
        fim_dt = inicio_dt + timedelta(minutes=duracao_min)
        novo["hora_inicio"] = inicio_dt.time()
        novo["hora_fim"] = fim_dt.time()
        out.append(novo)
    return out
```

- [ ] **Step 4.4: Rodar testes — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_ordenacao.py -v
```

Expected: `8 passed` (4 do agrupar + 4 do empilhar)

- [ ] **Step 4.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/ordenacao.py Motores/atual/rota/tests/test_ordenacao.py
git commit -m "feat(roteirizador): ordenacao.auto_empilhar_horarios + testes"
```

---

## Phase 4 — Data Layer (CRUD)

### Task 5: `modelo.criar_rota` + `get_rota`

**Files:**
- Create: `Motores/atual/rota/modelo.py`
- Create: `Motores/atual/rota/tests/test_modelo.py`

- [ ] **Step 5.1: Escrever teste falhante**

Criar `Motores/atual/rota/tests/test_modelo.py`:

```python
"""Testes de rota.modelo — CRUD com mocks de Supabase HTTP."""
from __future__ import annotations
import unittest
from datetime import date
from unittest.mock import patch

from rota.modelo import criar_rota, get_rota


class TestCriarRota(unittest.TestCase):

    @patch("rota.modelo._post")
    def test_cria_rota_com_defaults(self, mock_post):
        mock_post.return_value = [{"id": "abc-uuid", "perito_id": "perito-1", "data": "2026-05-03"}]
        rota_id = criar_rota(perito_id="perito-1", data=date(2026, 5, 3))
        self.assertEqual(rota_id, "abc-uuid")
        # Conferir payload chamado
        called_with = mock_post.call_args
        self.assertEqual(called_with.args[0], "rotas")
        payload = called_with.args[1][0]
        self.assertEqual(payload["perito_id"], "perito-1")
        self.assertEqual(payload["data"], "2026-05-03")
        self.assertEqual(payload["status"], "draft")

    @patch("rota.modelo._post")
    def test_cria_rota_com_overrides(self, mock_post):
        mock_post.return_value = [{"id": "x"}]
        criar_rota(
            perito_id="p1", data=date(2026, 5, 3),
            hora_inicio="08:30", duracao_padrao_min=45, buffer_padrao_min=20,
        )
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["hora_inicio"], "08:30")
        self.assertEqual(payload["duracao_padrao_min"], 45)
        self.assertEqual(payload["buffer_padrao_min"], 20)


class TestGetRota(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_get_rota_existente(self, mock_get):
        mock_get.return_value = [{"id": "abc", "data": "2026-05-03", "status": "draft"}]
        result = get_rota("abc")
        self.assertEqual(result["id"], "abc")
        self.assertEqual(result["status"], "draft")

    @patch("rota.modelo._get")
    def test_get_rota_inexistente_retorna_none(self, mock_get):
        mock_get.return_value = []
        self.assertIsNone(get_rota("nao-existe"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 5.2: Rodar — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py -v
```

Expected: `ImportError: cannot import name 'criar_rota'`

- [ ] **Step 5.3: Implementar `modelo.py` (criar_rota + get_rota)**

Criar `Motores/atual/rota/modelo.py`:

```python
"""CRUD de rotas e paradas via PostgREST/Supabase."""
from __future__ import annotations

import urllib.parse
from datetime import date, time
from typing import Optional

from database.supabase._http import _get, _post, _patch, _delete


# ============================================================
# ROTAS — CRUD
# ============================================================

def criar_rota(
    perito_id: str,
    data: date,
    hora_inicio: str = "09:00",
    duracao_padrao_min: int = 60,
    buffer_padrao_min: int = 30,
    observacoes: Optional[str] = None,
) -> str:
    """Cria uma rota nova com status='draft'. Retorna rota_id."""
    payload = {
        "perito_id": perito_id,
        "data": data.isoformat() if isinstance(data, date) else data,
        "hora_inicio": hora_inicio,
        "duracao_padrao_min": duracao_padrao_min,
        "buffer_padrao_min": buffer_padrao_min,
        "status": "draft",
    }
    if observacoes:
        payload["observacoes"] = observacoes
    result = _post("rotas", [payload])
    return result[0]["id"]


def get_rota(rota_id: str) -> Optional[dict]:
    """Busca uma rota pelo ID. Retorna None se não existe."""
    rows = _get(f"rotas?id=eq.{rota_id}&select=*")
    return rows[0] if rows else None
```

- [ ] **Step 5.4: Rodar — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py::TestCriarRota rota/tests/test_modelo.py::TestGetRota -v
```

Expected: `4 passed`

- [ ] **Step 5.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/modelo.py Motores/atual/rota/tests/test_modelo.py
git commit -m "feat(roteirizador): modelo.criar_rota + get_rota com testes"
```

---

### Task 6: `modelo` — paradas (adicionar, remover, reordenar)

**Files:**
- Modify: `Motores/atual/rota/modelo.py`
- Modify: `Motores/atual/rota/tests/test_modelo.py`

- [ ] **Step 6.1: Adicionar testes falhantes**

Adicionar ao final de `Motores/atual/rota/tests/test_modelo.py` (antes do `if __name__`):

```python
class TestAdicionarParada(unittest.TestCase):

    @patch("rota.modelo._post")
    @patch("rota.modelo._get")
    def test_adiciona_no_fim_quando_ordem_nao_especificada(self, mock_get, mock_post):
        # Já existem 2 paradas (ordem 1 e 2)
        mock_get.return_value = [{"ordem": 1}, {"ordem": 2}]
        mock_post.return_value = [{"id": "parada-3-id"}]
        parada_id = adicionar_parada(rota_id="rota-x", processo_id="proc-y")
        self.assertEqual(parada_id, "parada-3-id")
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["ordem"], 3)

    @patch("rota.modelo._post")
    @patch("rota.modelo._get")
    def test_primeira_parada_recebe_ordem_1(self, mock_get, mock_post):
        mock_get.return_value = []  # rota vazia
        mock_post.return_value = [{"id": "p1"}]
        adicionar_parada(rota_id="r", processo_id="proc")
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["ordem"], 1)


class TestRemoverParada(unittest.TestCase):

    @patch("rota.modelo._delete")
    def test_remove_por_id(self, mock_delete):
        remover_parada("parada-x")
        mock_delete.assert_called_once_with("rota_paradas?id=eq.parada-x")


class TestReordenarParadas(unittest.TestCase):

    @patch("rota.modelo._patch")
    def test_aplica_ordem_segundo_lista(self, mock_patch):
        reordenar_paradas("rota-x", ["parada-c", "parada-a", "parada-b"])
        # Cada parada recebeu seu PATCH
        self.assertEqual(mock_patch.call_count, 3)
        # Primeira ordem aplicada à parada-c
        call_0 = mock_patch.call_args_list[0]
        self.assertIn("parada-c", call_0.args[0])
        self.assertEqual(call_0.args[1], {"ordem": 1})
```

E adicionar imports no topo do arquivo de teste (junto dos outros):

```python
from rota.modelo import (
    criar_rota, get_rota,
    adicionar_parada, remover_parada, reordenar_paradas,
)
```

(Substitua o `from rota.modelo import criar_rota, get_rota` que já existe.)

- [ ] **Step 6.2: Rodar — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py -v
```

Expected: `ImportError: cannot import name 'adicionar_parada'`

- [ ] **Step 6.3: Implementar funções de parada em `modelo.py`**

Adicionar ao final de `Motores/atual/rota/modelo.py`:

```python
# ============================================================
# PARADAS — CRUD
# ============================================================

def adicionar_parada(
    rota_id: str,
    processo_id: str,
    ordem: Optional[int] = None,
    hora_inicio: Optional[str] = None,
    hora_fim: Optional[str] = None,
    observacoes: Optional[str] = None,
) -> str:
    """Adiciona uma parada à rota. Se `ordem` não for informada, vai pro fim."""
    if ordem is None:
        existentes = _get(f"rota_paradas?rota_id=eq.{rota_id}&select=ordem")
        max_ordem = max((p["ordem"] for p in existentes), default=0)
        ordem = max_ordem + 1

    payload = {
        "rota_id": rota_id,
        "processo_id": processo_id,
        "ordem": ordem,
        "status_parada": "rascunho",
    }
    if hora_inicio:
        payload["hora_inicio"] = hora_inicio
    if hora_fim:
        payload["hora_fim"] = hora_fim
    if observacoes:
        payload["observacoes"] = observacoes

    result = _post("rota_paradas", [payload])
    return result[0]["id"]


def remover_parada(parada_id: str) -> None:
    """Remove uma parada da rota. Não dispara erros se parada já foi removida."""
    _delete(f"rota_paradas?id=eq.{parada_id}")


def reordenar_paradas(rota_id: str, paradas_ordenadas: list[str]) -> None:
    """Atualiza a ordem das paradas conforme lista (1-indexed).

    Args:
        rota_id: ID da rota (usado apenas para auditoria/log futuro).
        paradas_ordenadas: lista de parada_ids na ordem desejada.
    """
    for i, parada_id in enumerate(paradas_ordenadas, start=1):
        _patch(f"rota_paradas?id=eq.{parada_id}", {"ordem": i})
```

- [ ] **Step 6.4: Rodar — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py -v
```

Expected: `8 passed`

- [ ] **Step 6.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/modelo.py Motores/atual/rota/tests/test_modelo.py
git commit -m "feat(roteirizador): modelo — paradas (adicionar/remover/reordenar) com testes"
```

---

### Task 7: `modelo.listar_rotas` + `get_rota_detalhada`

**Files:**
- Modify: `Motores/atual/rota/modelo.py`
- Modify: `Motores/atual/rota/tests/test_modelo.py`

- [ ] **Step 7.1: Adicionar testes**

Adicionar ao final de `Motores/atual/rota/tests/test_modelo.py` (antes do `if __name__`):

```python
class TestListarRotas(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_lista_todas_do_perito(self, mock_get):
        mock_get.return_value = [
            {"id": "r1", "data": "2026-05-03", "status": "confirmada"},
            {"id": "r2", "data": "2026-05-10", "status": "draft"},
        ]
        rotas = listar_rotas(perito_id="p1")
        self.assertEqual(len(rotas), 2)

    @patch("rota.modelo._get")
    def test_filtra_por_status(self, mock_get):
        mock_get.return_value = [{"id": "r1"}]
        listar_rotas(perito_id="p1", status="draft")
        called_url = mock_get.call_args.args[0]
        self.assertIn("status=eq.draft", called_url)


class TestGetRotaDetalhada(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_compoe_rota_paradas_processos(self, mock_get):
        # 1ª chamada: rota; 2ª: paradas com processos embutidos
        mock_get.side_effect = [
            [{"id": "r1", "data": "2026-05-03", "status": "draft"}],
            [
                {
                    "id": "p1", "ordem": 1, "processo_id": "proc-a",
                    "processos": {"numero_processo": "1234567-89", "cidade": "São Paulo"},
                },
                {
                    "id": "p2", "ordem": 2, "processo_id": "proc-b",
                    "processos": {"numero_processo": "9876543-21", "cidade": "Osasco"},
                },
            ],
        ]
        result = get_rota_detalhada("r1")
        self.assertEqual(result["id"], "r1")
        self.assertEqual(len(result["paradas"]), 2)
        self.assertEqual(result["paradas"][0]["processo"]["cidade"], "São Paulo")

    @patch("rota.modelo._get")
    def test_rota_inexistente_retorna_none(self, mock_get):
        mock_get.return_value = []
        self.assertIsNone(get_rota_detalhada("nao-existe"))
```

E atualizar imports no topo do arquivo de teste:

```python
from rota.modelo import (
    criar_rota, get_rota, listar_rotas, get_rota_detalhada,
    adicionar_parada, remover_parada, reordenar_paradas,
)
```

- [ ] **Step 7.2: Rodar — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py -v
```

Expected: `ImportError: cannot import name 'listar_rotas'`

- [ ] **Step 7.3: Implementar funções**

Adicionar ao final de `Motores/atual/rota/modelo.py`:

```python
def listar_rotas(perito_id: str, status: Optional[str] = None) -> list[dict]:
    """Lista rotas do perito (mais recentes primeiro), opcionalmente filtrando por status."""
    url = f"rotas?perito_id=eq.{perito_id}&select=*&order=data.desc"
    if status:
        url += f"&status=eq.{status}"
    return _get(url)


def get_rota_detalhada(rota_id: str) -> Optional[dict]:
    """Retorna rota + paradas + processo de cada parada (join via PostgREST)."""
    rotas = _get(f"rotas?id=eq.{rota_id}&select=*")
    if not rotas:
        return None
    rota = rotas[0]

    # PostgREST embed: paradas + processos relacionados
    paradas = _get(
        f"rota_paradas?rota_id=eq.{rota_id}"
        f"&select=*,processos(numero_processo,cidade,endereco_pericia,reclamante_nome,data_limite,fase)"
        f"&order=ordem.asc"
    )
    # Normaliza estrutura: 'processos' (embed) vira 'processo' (singular)
    rota["paradas"] = [
        {**p, "processo": p.pop("processos", None)}
        for p in paradas
    ]
    return rota
```

- [ ] **Step 7.4: Rodar — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_modelo.py -v
```

Expected: `12 passed`

- [ ] **Step 7.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/modelo.py Motores/atual/rota/tests/test_modelo.py
git commit -m "feat(roteirizador): modelo.listar_rotas + get_rota_detalhada"
```

---

## Phase 5 — Eligibility

### Task 8: `elegibilidade.listar_elegiveis`

**Files:**
- Create: `Motores/atual/rota/elegibilidade.py`
- Create: `Motores/atual/rota/tests/test_elegibilidade.py`

- [ ] **Step 8.1: Escrever testes falhantes**

Criar `Motores/atual/rota/tests/test_elegibilidade.py`:

```python
"""Testes de rota.elegibilidade."""
from __future__ import annotations
import unittest
from unittest.mock import patch

from rota.elegibilidade import listar_elegiveis


class TestListarElegiveis(unittest.TestCase):

    @patch("rota.elegibilidade._get")
    def test_filtra_fase_agendamento(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1")
        url = mock_get.call_args.args[0]
        self.assertIn("fase=eq.agendamento", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_perito_via_processo_peritos(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p-uuid-123")
        url = mock_get.call_args.args[0]
        self.assertIn("processo_peritos.perito_id=eq.p-uuid-123", url)
        self.assertIn("processo_peritos!inner(perito_id)", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_por_cidade(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1", cidade="São Paulo")
        url = mock_get.call_args.args[0]
        self.assertIn("cidade=eq.S%C3%A3o%20Paulo", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_urgentes_so(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1", urgencia="urgente")
        url = mock_get.call_args.args[0]
        # Urgente = data_limite <= hoje + 7 dias
        self.assertIn("data_limite=lte.", url)

    @patch("rota.elegibilidade._get")
    def test_retorna_lista(self, mock_get):
        mock_get.return_value = [
            {"id": "p1", "numero_processo": "1234", "cidade": "São Paulo"},
            {"id": "p2", "numero_processo": "5678", "cidade": "Osasco"},
        ]
        result = listar_elegiveis(perito_id="p1")
        self.assertEqual(len(result), 2)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 8.2: Rodar — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_elegibilidade.py -v
```

Expected: `ImportError: cannot import name 'listar_elegiveis'`

- [ ] **Step 8.3: Implementar `elegibilidade.py`**

Criar `Motores/atual/rota/elegibilidade.py`:

```python
"""Listagem de processos elegíveis para entrar em uma rota.

Critério principal: fase='agendamento' do perito logado.
Filtros adicionais: cidade, vara, urgência, tipo de perícia.
"""
from __future__ import annotations

import urllib.parse
from datetime import date, timedelta
from typing import Optional

from database.supabase._http import _get


def listar_elegiveis(
    perito_id: str,
    cidade: Optional[str] = None,
    vara: Optional[str] = None,
    urgencia: Optional[str] = None,  # 'urgente' | 'proximo' | None
    tipo: Optional[str] = None,      # 'insalubridade' | 'periculosidade' | None
    limit: int = 100,
) -> list[dict]:
    """Lista processos elegíveis para entrar numa rota.

    Args:
        perito_id: filtra processos vinculados a este perito.
        cidade: filtra por nome exato da cidade.
        vara: filtra por LIKE no nome da vara.
        urgencia: 'urgente' (data_limite ≤ hoje+7d) | 'proximo' (≤ hoje+15d).
        tipo: filtra processos com agentes daquele tipo.
        limit: máximo de resultados.

    Returns:
        Lista de dicts com campos básicos do processo.
    """
    # Vínculo perito↔processo é via tabela M2M `processo_peritos`.
    # PostgREST permite embed inner join: o filtro processo_peritos.perito_id=eq.X
    # combinado com `processo_peritos!inner(perito_id)` no select faz join e filtra.
    select = (
        "id,numero_processo,reclamante_nome,cidade,"
        "endereco_pericia,vara,tipo_pericia,data_limite,fase,"
        "processo_peritos!inner(perito_id)"
    )
    parts = [
        f"select={select}",
        "fase=eq.agendamento",
        f"processo_peritos.perito_id=eq.{perito_id}",
        f"limit={limit}",
        "order=data_limite.asc.nullslast",
    ]

    if cidade:
        parts.append(f"cidade=eq.{urllib.parse.quote(cidade)}")
    if vara:
        parts.append(f"vara=ilike.*{urllib.parse.quote(vara)}*")
    if urgencia == "urgente":
        limite = (date.today() + timedelta(days=7)).isoformat()
        parts.append(f"data_limite=lte.{limite}")
    elif urgencia == "proximo":
        limite = (date.today() + timedelta(days=15)).isoformat()
        parts.append(f"data_limite=lte.{limite}")
    if tipo:
        parts.append(f"tipo_pericia=ilike.*{urllib.parse.quote(tipo)}*")

    url = "processos?" + "&".join(parts)
    return _get(url)
```

> Nota: O vínculo perito↔processo é via tabela M2M `processo_peritos(processo_id, perito_id)` — confirmado em [`Motores/atual/database/schema.sql:189-199`](../../database/schema.sql). Usamos PostgREST inner-embed para join+filter.

- [ ] **Step 8.4: Rodar — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_elegibilidade.py -v
```

Expected: `5 passed`

- [ ] **Step 8.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/elegibilidade.py Motores/atual/rota/tests/test_elegibilidade.py
git commit -m "feat(roteirizador): elegibilidade.listar_elegiveis com filtros (M2M via processo_peritos)"
```

---

## Phase 6 — Confirmation

### Task 9: `confirmacao.confirmar_rota`

**Files:**
- Create: `Motores/atual/rota/confirmacao.py`
- Create: `Motores/atual/rota/tests/test_confirmacao.py`

- [ ] **Step 9.1: Escrever testes**

Criar `Motores/atual/rota/tests/test_confirmacao.py`:

```python
"""Testes de rota.confirmacao."""
from __future__ import annotations
import unittest
from unittest.mock import patch, MagicMock

from rota.confirmacao import confirmar_rota


class TestConfirmarRota(unittest.TestCase):

    @patch("rota.confirmacao.update_fase_for_numero")
    @patch("rota.confirmacao.upsert_pericia")
    @patch("rota.confirmacao._patch")
    @patch("rota.confirmacao.get_rota_detalhada")
    def test_confirma_rota_3_paradas(
        self, mock_get_rota, mock_patch, mock_upsert_pericia, mock_update_fase
    ):
        mock_get_rota.return_value = {
            "id": "rota-x",
            "data": "2026-05-03",
            "status": "draft",
            "paradas": [
                {
                    "id": "p1", "processo_id": "proc-a", "hora_inicio": "09:00",
                    "processo": {"numero_processo": "1234567-89"},
                },
                {
                    "id": "p2", "processo_id": "proc-b", "hora_inicio": "10:30",
                    "processo": {"numero_processo": "9876543-21"},
                },
                {
                    "id": "p3", "processo_id": "proc-c", "hora_inicio": "12:00",
                    "processo": {"numero_processo": "1111111-11"},
                },
            ],
        }
        mock_upsert_pericia.return_value = {"id": "pericia-fake"}
        mock_update_fase.return_value = "pericia"

        result = confirmar_rota("rota-x")

        # 3 chamadas a upsert_pericia (uma por parada)
        self.assertEqual(mock_upsert_pericia.call_count, 3)
        # Primeira chamada: processo_id correto + data + hora
        first_call = mock_upsert_pericia.call_args_list[0]
        self.assertEqual(first_call.args[0], "proc-a")
        dados = first_call.args[1]
        self.assertEqual(dados["data_pericia"], "2026-05-03")
        self.assertEqual(dados["hora_pericia"], "09:00")

        # update_fase_for_numero chamado para cada processo
        self.assertEqual(mock_update_fase.call_count, 3)

        # status da rota e das paradas atualizados
        # Primeiro patch: paradas → confirmada (3x); último: rota → confirmada
        self.assertGreaterEqual(mock_patch.call_count, 4)
        ultima_chamada_patch = mock_patch.call_args_list[-1]
        self.assertIn("rotas?id=eq.rota-x", ultima_chamada_patch.args[0])
        self.assertEqual(ultima_chamada_patch.args[1], {"status": "confirmada"})

        self.assertEqual(result["status"], "confirmada")
        self.assertEqual(result["paradas_confirmadas"], 3)

    @patch("rota.confirmacao.get_rota_detalhada")
    def test_rota_inexistente_dispara_value_error(self, mock_get_rota):
        mock_get_rota.return_value = None
        with self.assertRaises(ValueError):
            confirmar_rota("nao-existe")

    @patch("rota.confirmacao.get_rota_detalhada")
    def test_rota_sem_paradas_dispara_value_error(self, mock_get_rota):
        mock_get_rota.return_value = {"id": "r1", "paradas": []}
        with self.assertRaises(ValueError):
            confirmar_rota("r1")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 9.2: Rodar — deve falhar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_confirmacao.py -v
```

Expected: `ImportError: cannot import name 'confirmar_rota'`

- [ ] **Step 9.3: Implementar `confirmacao.py`**

Criar `Motores/atual/rota/confirmacao.py`:

```python
"""Confirmação de rota: insere pericias e dispara transição automática de fase.

Princípio: NÃO mexe diretamente em `processos.fase`. Apenas insere/atualiza
linhas em `pericias` (com data_pericia + hora_pericia) e chama
`update_fase_for_numero` para que a derivação automática em
`database.fases.derive_fase` mova o processo para fase='pericia'.

Idempotência: usa `database.supabase.pericias.upsert_pericia` que faz
INSERT/UPDATE conforme já exista linha em pericias para o processo_id.
"""
from __future__ import annotations

from typing import Optional

from database.supabase._http import _patch
from database.supabase.pericias import upsert_pericia
from database.fases import update_fase_for_numero

from rota.modelo import get_rota_detalhada


def confirmar_rota(rota_id: str) -> dict:
    """Confirma a rota: insere/atualiza pericias e move fase para 'pericia'.

    Para cada parada:
      1. UPSERT em pericias(processo_id, data_pericia, hora_pericia)
      2. status_parada = 'confirmada'
      3. update_fase_for_numero (deriva fase=pericia automaticamente)

    Ao final:
      - rota.status = 'confirmada'

    Args:
        rota_id: ID da rota a confirmar.

    Returns:
        dict com {'status': 'confirmada', 'paradas_confirmadas': N, 'erros': []}

    Raises:
        ValueError: se rota não existe ou está vazia (sem paradas).
    """
    rota = get_rota_detalhada(rota_id)
    if not rota:
        raise ValueError(f"Rota {rota_id} não encontrada")

    paradas = rota.get("paradas") or []
    if not paradas:
        raise ValueError(f"Rota {rota_id} não tem paradas — adicione antes de confirmar")

    data_rota = rota["data"]  # ex: "2026-05-03"
    erros: list[dict] = []
    confirmadas = 0

    for parada in paradas:
        processo_id = parada["processo_id"]
        hora_inicio = parada.get("hora_inicio") or rota.get("hora_inicio") or "09:00"
        numero_processo = (parada.get("processo") or {}).get("numero_processo")

        try:
            # 1. UPSERT pericia
            upsert_pericia(processo_id, {
                "data_pericia": data_rota,
                "hora_pericia": hora_inicio,
            })

            # 2. status_parada = 'confirmada'
            _patch(
                f"rota_paradas?id=eq.{parada['id']}",
                {"status_parada": "confirmada"},
            )

            # 3. dispara derivação de fase (se temos número do processo)
            if numero_processo:
                update_fase_for_numero(numero_processo)

            confirmadas += 1
        except Exception as e:
            erros.append({"parada_id": parada["id"], "processo_id": processo_id, "erro": str(e)})

    # Atualiza status da rota se ao menos uma parada foi confirmada
    if confirmadas > 0:
        _patch(f"rotas?id=eq.{rota_id}", {"status": "confirmada"})

    return {
        "status": "confirmada" if confirmadas > 0 else "erro",
        "paradas_confirmadas": confirmadas,
        "paradas_total": len(paradas),
        "erros": erros,
    }
```

- [ ] **Step 9.4: Rodar — deve passar**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/test_confirmacao.py -v
```

Expected: `3 passed`

- [ ] **Step 9.5: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/confirmacao.py Motores/atual/rota/tests/test_confirmacao.py
git commit -m "feat(roteirizador): confirmacao.confirmar_rota — UPSERT pericias + fase auto-deriva"
```

---

## Phase 7 — CLI

### Task 10: `cli.py`

CLI mínima com 4 comandos: `criar`, `listar`, `mostrar`, `confirmar`.

**Files:**
- Create: `Motores/atual/rota/cli.py`

- [ ] **Step 10.1: Implementar `cli.py`**

Criar `Motores/atual/rota/cli.py`:

```python
"""CLI mínima do Roteirizador — para debug e operações manuais.

Uso:
    python3 -m rota.cli criar <perito_id> <YYYY-MM-DD>
    python3 -m rota.cli listar <perito_id> [--status draft|confirmada|...]
    python3 -m rota.cli mostrar <rota_id>
    python3 -m rota.cli confirmar <rota_id>
    python3 -m rota.cli elegiveis <perito_id> [--cidade NOME] [--urgente]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from rota.modelo import (
    criar_rota, get_rota_detalhada, listar_rotas,
)
from rota.confirmacao import confirmar_rota
from rota.elegibilidade import listar_elegiveis


def cmd_criar(args):
    data = date.fromisoformat(args.data)
    rota_id = criar_rota(perito_id=args.perito_id, data=data)
    print(json.dumps({"rota_id": rota_id, "data": args.data}, indent=2))


def cmd_listar(args):
    rotas = listar_rotas(perito_id=args.perito_id, status=args.status)
    print(json.dumps(rotas, indent=2, default=str))


def cmd_mostrar(args):
    rota = get_rota_detalhada(args.rota_id)
    if not rota:
        print(f"Rota {args.rota_id} não encontrada", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(rota, indent=2, default=str))


def cmd_confirmar(args):
    result = confirmar_rota(args.rota_id)
    print(json.dumps(result, indent=2))


def cmd_elegiveis(args):
    elegiveis = listar_elegiveis(
        perito_id=args.perito_id,
        cidade=args.cidade,
        urgencia="urgente" if args.urgente else None,
    )
    print(json.dumps(elegiveis, indent=2, default=str))


def main():
    parser = argparse.ArgumentParser(prog="rota.cli", description="Roteirizador CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_criar = sub.add_parser("criar", help="Cria rota nova")
    p_criar.add_argument("perito_id")
    p_criar.add_argument("data", help="YYYY-MM-DD")
    p_criar.set_defaults(func=cmd_criar)

    p_listar = sub.add_parser("listar", help="Lista rotas do perito")
    p_listar.add_argument("perito_id")
    p_listar.add_argument("--status", default=None)
    p_listar.set_defaults(func=cmd_listar)

    p_mostrar = sub.add_parser("mostrar", help="Mostra rota detalhada")
    p_mostrar.add_argument("rota_id")
    p_mostrar.set_defaults(func=cmd_mostrar)

    p_confirmar = sub.add_parser("confirmar", help="Confirma rota (insere pericias)")
    p_confirmar.add_argument("rota_id")
    p_confirmar.set_defaults(func=cmd_confirmar)

    p_eleg = sub.add_parser("elegiveis", help="Lista processos elegíveis")
    p_eleg.add_argument("perito_id")
    p_eleg.add_argument("--cidade", default=None)
    p_eleg.add_argument("--urgente", action="store_true")
    p_eleg.set_defaults(func=cmd_elegiveis)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
```

- [ ] **Step 10.2: Verificar CLI roda (não exige Supabase pra mostrar help)**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m rota.cli --help
```

Expected output (snippet): `usage: rota.cli [-h] {criar,listar,mostrar,confirmar,elegiveis} ...`

- [ ] **Step 10.3: Commit**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/cli.py
git commit -m "feat(roteirizador): CLI — criar/listar/mostrar/confirmar/elegiveis"
```

---

## Phase 8 — Exports e Smoke Test

### Task 11: Atualizar `__init__.py` e rodar smoke test E2E

**Files:**
- Modify: `Motores/atual/rota/__init__.py` (preencher exports)
- Create: `Motores/atual/rota/tests/test_e2e_integracao.py` (manual run)

- [ ] **Step 11.1: Atualizar `__init__.py` com exports públicos**

Substituir conteúdo de `Motores/atual/rota/__init__.py`:

```python
"""SmartFlow — Roteirizador.

Módulo de planejamento de rotas de perícias (1 dia = 1 rota).

Submódulos:
  - modelo:        CRUD de rotas e paradas
  - elegibilidade: listagem de processos elegíveis (fase='agendamento')
  - ordenacao:     agrupar por cidade + auto-empilhar horários
  - confirmacao:   confirmar rota (insere pericias, dispara fase=pericia)
  - cli:           CLI mínima de debug

Spec: Motores/atual/docs/specs/2026-04-29-roteirizador-design.md
"""

from rota.modelo import (
    criar_rota,
    get_rota,
    get_rota_detalhada,
    listar_rotas,
    adicionar_parada,
    remover_parada,
    reordenar_paradas,
)
from rota.elegibilidade import listar_elegiveis
from rota.ordenacao import agrupar_por_cidade, auto_empilhar_horarios
from rota.confirmacao import confirmar_rota

__all__ = [
    "criar_rota",
    "get_rota",
    "get_rota_detalhada",
    "listar_rotas",
    "adicionar_parada",
    "remover_parada",
    "reordenar_paradas",
    "listar_elegiveis",
    "agrupar_por_cidade",
    "auto_empilhar_horarios",
    "confirmar_rota",
]
```

- [ ] **Step 11.2: Criar smoke test E2E (manual, contra staging)**

Criar `Motores/atual/rota/tests/test_e2e_integracao.py`:

```python
"""Smoke test E2E do Roteirizador contra Supabase staging.

NÃO RODA POR PADRÃO — exige ENV `SMARTFLOW_E2E=1` para ativar.
Cria uma rota de teste, adiciona paradas, confirma, valida fase=pericia
e LIMPA os dados de teste no final.

Pré-requisitos:
  - SUPABASE_URL e SUPABASE_KEY configuradas (.env)
  - Existir um perito de teste no Supabase (com ENV SMARTFLOW_TEST_PERITO_ID)
  - Existirem 1+ processos do perito em fase='agendamento' (ENV
    SMARTFLOW_TEST_PROCESSO_IDS, separados por vírgula, mínimo 1)

Uso:
  cd Motores/atual && SMARTFLOW_E2E=1 \\
    SMARTFLOW_TEST_PERITO_ID=<uuid> \\
    SMARTFLOW_TEST_PROCESSO_IDS=<uuid1>,<uuid2> \\
    python3 -m pytest rota/tests/test_e2e_integracao.py -v -s
"""
from __future__ import annotations

import os
import unittest
from datetime import date, timedelta

import pytest

E2E_ATIVO = os.getenv("SMARTFLOW_E2E") == "1"
PERITO_ID = os.getenv("SMARTFLOW_TEST_PERITO_ID", "")
PROCESSO_IDS = [
    p.strip() for p in os.getenv("SMARTFLOW_TEST_PROCESSO_IDS", "").split(",") if p.strip()
]


@pytest.mark.skipif(not E2E_ATIVO, reason="E2E desativado (defina SMARTFLOW_E2E=1)")
@pytest.mark.skipif(not PERITO_ID, reason="SMARTFLOW_TEST_PERITO_ID não definido")
@pytest.mark.skipif(not PROCESSO_IDS, reason="SMARTFLOW_TEST_PROCESSO_IDS vazio")
class TestE2ERoteirizador(unittest.TestCase):

    rota_id: str = ""

    def test_fluxo_completo(self):
        from rota.modelo import (
            criar_rota, adicionar_parada, get_rota_detalhada,
        )
        from rota.confirmacao import confirmar_rota
        from database.supabase._http import _delete

        # Data 30 dias no futuro (não atrapalha rotas reais)
        data_teste = date.today() + timedelta(days=30)

        # 1. Criar rota
        rota_id = criar_rota(perito_id=PERITO_ID, data=data_teste)
        self.__class__.rota_id = rota_id
        self.assertIsNotNone(rota_id)

        # 2. Adicionar paradas
        for proc_id in PROCESSO_IDS[:2]:  # até 2 paradas
            adicionar_parada(rota_id, proc_id)

        # 3. Buscar detalhada
        rota = get_rota_detalhada(rota_id)
        self.assertEqual(rota["status"], "draft")
        self.assertGreaterEqual(len(rota["paradas"]), 1)

        # 4. Confirmar
        result = confirmar_rota(rota_id)
        self.assertEqual(result["status"], "confirmada")
        self.assertGreaterEqual(result["paradas_confirmadas"], 1)

        # 5. Verificar fase do(s) processo(s) deve ser 'pericia'
        from database.supabase._http import _get
        for proc_id in PROCESSO_IDS[:2]:
            rows = _get(f"processos?id=eq.{proc_id}&select=fase")
            self.assertEqual(rows[0]["fase"], "pericia",
                             f"Processo {proc_id} deveria estar em fase=pericia")

    def tearDown(self):
        # Cleanup: deleta a rota de teste e qualquer registro residual
        if self.__class__.rota_id:
            from database.supabase._http import _delete
            _delete(f"rotas?id=eq.{self.__class__.rota_id}")
            # rota_paradas têm CASCADE, somem junto
            # NÃO limpamos pericias — se confirmou, é dado real do staging


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 11.3: Rodar suite completa de testes unitários (sem E2E)**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -m pytest rota/tests/ -v
```

Expected: `~21 passed, 1 skipped` (E2E pulado por falta de SMARTFLOW_E2E=1)

- [ ] **Step 11.4: Verificar exports**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
python3 -c "from rota import criar_rota, listar_elegiveis, confirmar_rota, agrupar_por_cidade; print('OK — exports funcionam')"
```

Expected: `OK — exports funcionam`

- [ ] **Step 11.5: [OPCIONAL] Rodar E2E contra staging**

> Só execute este passo após confirmar com o usuário que pode tocar dados de staging. Pega um perito_id real e 1-2 processo_ids em fase='agendamento'.

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code/Motores/atual"
SMARTFLOW_E2E=1 \
  SMARTFLOW_TEST_PERITO_ID="<uuid-do-perito>" \
  SMARTFLOW_TEST_PROCESSO_IDS="<uuid1>,<uuid2>" \
  python3 -m pytest rota/tests/test_e2e_integracao.py -v -s
```

Expected: `1 passed` + cleanup automático.

- [ ] **Step 11.6: Commit final**

```bash
cd "/Users/guilhermenunes/Documents/Projetos/ExpertFlow/SmartFlow - Claude Code"
git add Motores/atual/rota/__init__.py Motores/atual/rota/tests/test_e2e_integracao.py
git commit -m "feat(roteirizador): exports públicos + smoke test E2E"
```

---

## Self-Review Notes

**Spec coverage check:**
- §4.1 Tabelas novas → Task 1 ✓
- §4.2 Mudanças em existentes → Task 1 ✓
- §5.1 API pública (modelo) → Tasks 5, 6, 7 ✓
- §5.1 API pública (elegibilidade) → Task 8 ✓
- §5.1 API pública (ordenacao) → Tasks 3, 4 ✓
- §5.1 API pública (confirmacao) → Task 9 ✓
- §5.1 API pública (email_lote) → **NÃO inclusa neste plano** (movida para o plano frontend; ver nota abaixo)
- §5.2 Princípios (idempotência, fase derivada, falhas parciais) → Task 9 implementação cobre ✓
- §6 Frontend → out-of-scope deste plano (será plano separado no repo expertflow-tau)
- §9.1 Premissa `perito_responsavel_id` → marcada inline em Task 8 (ajustar se nome do campo for diferente) ✓

**Por quê email_lote não está aqui:** o ExpertFlow atual já faz envio de e-mail per-process pelo frontend (botão "Enviar E-mail de Agendamento" na tela do processo). A "Envio em Massa" é uma tela frontend que itera sobre as paradas da rota e chama o mesmo endpoint que o per-process já usa. Não há infra Python de envio hoje, então construir `email_lote.py` aqui seria especulativo. Quando o plano de frontend for criado, ele vai detalhar essa tela e reutilizar o endpoint existente.

**Placeholder scan:** Nenhum "TODO/TBD". Todas as funções têm corpo. Todos os comandos têm output esperado.

**Type consistency:** `criar_rota` retorna `str` (rota_id) em todos os locais. `get_rota_detalhada` retorna `Optional[dict]` consistente. `confirmar_rota` retorna dict com chaves `status`, `paradas_confirmadas`, `paradas_total`, `erros` em todos os testes e implementação.

**Premissas a confirmar com o perito antes de executar:**

1. **Coluna `processos.perito_responsavel_id`** — verificar nome exato no schema atual. Se for via tabela `processo_peritos`, ajustar `elegibilidade.listar_elegiveis` para fazer join.
2. **Coluna `processos.tipo_pericia`** — usada no filtro de tipo. Se for representada via outra estrutura (ex: array de agentes), ajustar.
3. **Persistência de `endereco_partida`** — frontend hoje grava em localStorage. Após migration, frontend precisa ser atualizado pra ler/gravar de `peritos.endereco_partida` (escopo do plano frontend).

---

## Resumo de tasks

| # | Task | Arquivos | Tempo estimado |
|---|---|---|---|
| 1 | Migration SQL + apply | 1 SQL | 10 min |
| 2 | Bootstrap pacote | 3 (init, init test, pyproject) | 5 min |
| 3 | ordenacao.agrupar_por_cidade | 2 (impl + test) | 15 min |
| 4 | ordenacao.auto_empilhar_horarios | 2 | 15 min |
| 5 | modelo.criar_rota + get_rota | 2 | 15 min |
| 6 | modelo.paradas (3 funções) | 2 | 25 min |
| 7 | modelo.listar_rotas + detalhada | 2 | 20 min |
| 8 | elegibilidade.listar_elegiveis | 2 | 20 min |
| 9 | confirmacao.confirmar_rota | 2 | 30 min |
| 10 | cli.py | 1 | 15 min |
| 11 | exports + smoke E2E | 2 | 20 min |

**Total:** ~3h30 de trabalho focado.
