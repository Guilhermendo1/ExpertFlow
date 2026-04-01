-- SmartFlow Ciclo Completo — Migração 31/03/2026
-- Tabelas para esclarecimentos, honorários e extensão de laudos

CREATE TABLE IF NOT EXISTS esclarecimentos (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    parte TEXT NOT NULL,
    pergunta TEXT NOT NULL,
    resposta_sugerida TEXT,
    resposta_final TEXT,
    status TEXT DEFAULT 'pendente',
    doc_id TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_esclarecimentos_processo ON esclarecimentos(processo_id);
CREATE INDEX IF NOT EXISTS idx_esclarecimentos_status ON esclarecimentos(status);

CREATE TABLE IF NOT EXISTS honorarios (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    valor_arbitrado NUMERIC,
    pagador TEXT,
    data_sentenca DATE,
    resultado_pericia TEXT,
    data_previsao_pagamento DATE,
    data_pagamento DATE,
    status TEXT DEFAULT 'aguardando_sentenca',
    observacoes TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_honorarios_processo ON honorarios(processo_id);
CREATE INDEX IF NOT EXISTS idx_honorarios_status ON honorarios(status);

ALTER TABLE laudos ADD COLUMN IF NOT EXISTS arquivo_path TEXT;
ALTER TABLE laudos ADD COLUMN IF NOT EXISTS arquivo_tipo TEXT;
ALTER TABLE laudos ADD COLUMN IF NOT EXISTS resumo_estruturado JSONB;
ALTER TABLE laudos ADD COLUMN IF NOT EXISTS chunks_indexados BOOLEAN DEFAULT FALSE;
ALTER TABLE laudos ADD COLUMN IF NOT EXISTS data_upload TIMESTAMPTZ;
