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
