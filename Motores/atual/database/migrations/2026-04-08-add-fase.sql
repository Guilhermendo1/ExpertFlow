-- Migração: adicionar coluna `fase` na tabela processos com 8 estados
-- Data: 2026-04-08
-- Aplicar via Supabase Dashboard → SQL Editor

-- 1. Coluna fase
ALTER TABLE processos ADD COLUMN IF NOT EXISTS fase TEXT;

-- 2. Constraint: aceita apenas as 8 fases válidas
ALTER TABLE processos DROP CONSTRAINT IF EXISTS processos_fase_check;
ALTER TABLE processos ADD CONSTRAINT processos_fase_check CHECK (
  fase IS NULL OR fase IN (
    'entrada',
    'agendamento',
    'pericia',
    'laudo',
    'esclarecimentos',
    'aguardando_decisao',
    'pagamento',
    'arquivado'
  )
);

-- 3. Índice para filtros rápidos por fase (UI Kanban)
CREATE INDEX IF NOT EXISTS idx_processos_fase ON processos(fase);

-- 4. Verificar
SELECT
  column_name,
  data_type,
  (SELECT pg_get_constraintdef(oid)
   FROM pg_constraint
   WHERE conname = 'processos_fase_check') AS check_constraint
FROM information_schema.columns
WHERE table_name = 'processos' AND column_name = 'fase';
