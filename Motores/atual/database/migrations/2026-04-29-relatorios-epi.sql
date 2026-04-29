-- Migration: tabela relatorios_epi — registro de cada geração do Relatório
-- Pericial de EPIs (módulo apartado, modelo pago sob demanda).
-- Data: 2026-04-29
-- Status: PENDENTE — aplicar via dashboard Supabase ou MCP
--
-- Contexto: Hoje o relatório é gerado e salvo apenas em Dados/relatorios_epi/
-- (filesystem local). Sem registro no banco = sem auditoria, sem faturamento,
-- sem histórico, sem integração com dashboard.
--
-- Esta migration cria:
--   - Tabela relatorios_epi com snapshot estruturado + paths para arquivos
--   - Bucket de Storage 'relatorios-epi' (criar manualmente se não existir)
--   - Indexes para queries comuns (por processo, perito, data)
--   - RLS desabilitada (acesso via service_key apenas)

-- =============================================================
-- TABELA
-- =============================================================

CREATE TABLE IF NOT EXISTS public.relatorios_epi (
  id                          UUID            PRIMARY KEY DEFAULT gen_random_uuid(),

  -- Vínculos
  processo_id                 UUID            REFERENCES public.processos(id) ON DELETE CASCADE,
  numero_processo             TEXT            NOT NULL,
  perito_id                   UUID,
  perito_nome                 TEXT,

  -- Snapshot do período exposto (no momento da geração)
  periodo_inicio              DATE,
  periodo_fim                 DATE,
  periodo_dias                INT,
  contrato_vigente            BOOLEAN         DEFAULT false,

  -- Snapshot de agentes e correlação
  agentes_declarados          JSONB           DEFAULT '{}'::jsonb,
    -- formato: {"insalubridade": ["Ruído","Calor"], "periculosidade": ["Inflamáveis"]}

  agentes_analisados          JSONB           DEFAULT '[]'::jsonb,
    -- formato: ["Ruído","Calor","Inflamáveis"]

  agentes_nao_correlacionados JSONB           DEFAULT '[]'::jsonb,
    -- formato: ["Vibrações","Frio"] (agentes sem matriz)

  -- Snapshot de cobertura (queryable: WHERE cobertura_por_agente->'Ruído'->>'pct' < '50')
  cobertura_por_agente        JSONB           DEFAULT '{}'::jsonb,
    -- formato: {
    --   "Ruído": {"pct": 14.4, "dias_cobertos": 182, "dias_descobertos": 1084,
    --            "intervalos": [{"inicio":"...","fim":"...","dias":N}, ...]},
    --   ...
    -- }

  -- Entregas + CAs
  total_entregas              INT             DEFAULT 0,
  total_cas                   INT             DEFAULT 0,
  cas_vencidos                JSONB           DEFAULT '[]'::jsonb,
    -- formato: [{"ca":"36817","descricao":"Protetor","dias_vencido":254,"validade":"2025-08-18"}]

  -- Alertas
  alertas                     JSONB           DEFAULT '[]'::jsonb,
    -- formato: ["3 entregas sem CA", "CA 36817 vencido há 254 dias", ...]

  -- Status pericial (perito atualiza após análise)
  status                      TEXT            NOT NULL DEFAULT 'gerado'
                              CHECK (status IN ('gerado','revisado','arquivado','cancelado')),
  conclusao_pericial          TEXT,

  -- Arquivos (Supabase Storage + fallback local)
  docx_storage_path           TEXT,
    -- ex: 'relatorios-epi/{numero}/{id}.docx'
  json_storage_path           TEXT,
  docx_local_path             TEXT,
    -- caminho absoluto na máquina (sempre preenchido se gerou local)
  json_local_path             TEXT,

  -- Metadata operacional
  versao_matriz               TEXT,
    -- versão do epi_correlacao.json usado
  duration_ms                 INT,
  cost_usd                    NUMERIC(10,4)   DEFAULT 0,
  enriquecimento_cas_count    INT             DEFAULT 0,
    -- quantos CAs foram enriquecidos via crawler nesta execução
  enriquecimento_resultado    JSONB,
    -- {"6": {"success": true}, "16461": {"success": false, "erro": "timeout"}}

  -- Auditoria
  created_at                  TIMESTAMPTZ     DEFAULT NOW(),
  updated_at                  TIMESTAMPTZ     DEFAULT NOW()
);

-- =============================================================
-- INDEXES (para queries comuns do dashboard)
-- =============================================================

CREATE INDEX IF NOT EXISTS idx_relatorios_epi_processo
  ON public.relatorios_epi(processo_id);

CREATE INDEX IF NOT EXISTS idx_relatorios_epi_numero
  ON public.relatorios_epi(numero_processo);

CREATE INDEX IF NOT EXISTS idx_relatorios_epi_perito
  ON public.relatorios_epi(perito_id);

CREATE INDEX IF NOT EXISTS idx_relatorios_epi_created
  ON public.relatorios_epi(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_relatorios_epi_status
  ON public.relatorios_epi(status)
  WHERE status != 'cancelado';

-- Index GIN em JSONB para query por agente (dashboard de qualidade)
CREATE INDEX IF NOT EXISTS idx_relatorios_epi_cobertura_gin
  ON public.relatorios_epi USING GIN (cobertura_por_agente);

-- =============================================================
-- TRIGGER updated_at
-- =============================================================

CREATE OR REPLACE FUNCTION public.relatorios_epi_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_relatorios_epi_updated_at ON public.relatorios_epi;
CREATE TRIGGER trg_relatorios_epi_updated_at
  BEFORE UPDATE ON public.relatorios_epi
  FOR EACH ROW
  EXECUTE FUNCTION public.relatorios_epi_set_updated_at();

-- =============================================================
-- COMMENTS (documentação inline)
-- =============================================================

COMMENT ON TABLE public.relatorios_epi IS
  'Registro de cada geração do Relatório Pericial de EPIs. Modelo pago sob demanda — cada linha = 1 cobrança potencial. Arquivos DOCX/JSON ficam em Supabase Storage (bucket relatorios-epi) com fallback no filesystem local.';

COMMENT ON COLUMN public.relatorios_epi.cobertura_por_agente IS
  'JSONB com {agente: {pct, dias_cobertos, dias_descobertos, intervalos}}. Permite queries como WHERE cobertura_por_agente->>"Ruído"->>"pct" < 50 para encontrar relatórios com cobertura crítica.';

COMMENT ON COLUMN public.relatorios_epi.status IS
  'gerado: emitido pelo sistema; revisado: perito analisou e preencheu conclusao_pericial; arquivado: relatório oficial entregue ao processo; cancelado: descartado.';

-- =============================================================
-- BUCKET DE STORAGE
-- =============================================================
-- IMPORTANTE: criar manualmente no painel Supabase (Storage):
--   Nome: relatorios-epi
--   Public: false
--   File size limit: 10 MB
--   Allowed MIME types: application/vnd.openxmlformats-officedocument.wordprocessingml.document,
--                        application/json
--
-- Acesso via service_role key (nunca anon).
-- =============================================================
