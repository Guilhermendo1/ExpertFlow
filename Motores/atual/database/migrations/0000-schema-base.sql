-- ============================================================
-- SmartFlow Database Schema v2.0
-- Reestruturado 2026-03-23: processos + pericias separados
-- ============================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ============================================================
-- TRIGGER FUNCTION
-- ============================================================
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================
-- 1. PERITOS
-- ============================================================
CREATE TABLE peritos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nome TEXT NOT NULL,
    nome_completo TEXT,
    email TEXT,
    especialidade TEXT,
    ativo BOOLEAN DEFAULT TRUE,
    crea TEXT,
    conselho TEXT DEFAULT 'CREA',
    formacao TEXT,
    titulo TEXT,
    trt_padrao TEXT,
    honorarios_hora NUMERIC,
    honorarios_horas_padrao INTEGER,
    honorarios_itens JSONB,
    assinatura_cidade TEXT,
    template_folder TEXT,
    perfil_estilo JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- 2. PROCESSOS (dados do processo judicial — extração do PDF)
-- ============================================================
CREATE TABLE processos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    numero_sequencial INTEGER,
    numero_processo TEXT UNIQUE NOT NULL,
    regiao_trt TEXT,
    vara TEXT,
    foro TEXT,
    cidade TEXT,
    estado TEXT,
    -- Partes
    reclamante_nome TEXT,
    reclamante_cpf TEXT,
    reclamada_nome TEXT,
    cnpj_reclamada TEXT,
    demais_reclamadas TEXT,
    cnpj_demais_reclamadas TEXT,
    ramo_atividade TEXT,
    ramo_ativ_demais TEXT,
    cnae TEXT,
    -- Dados contratuais
    cargo TEXT,
    cargo_2 TEXT,
    data_mudanca_cargo_2 DATE,
    cargo_3 TEXT,
    data_mudanca_cargo_3 DATE,
    data_admissao DATE,
    data_demissao DATE,
    data_autuacao DATE,
    prescricao DATE,
    valor_causa TEXT,
    -- Pedido e agentes
    pedido TEXT,
    tipo_pericia TEXT,
    insalubridade TEXT,
    periculosidade TEXT,
    -- Endereço e audiência
    endereco_pericia TEXT,
    data_audiencia_instrucao DATE,
    hora_audiencia TIME,
    juiz TEXT,
    -- Laudo e prazos
    laudo_status TEXT,
    data_limite_entrega_laudo DATE,
    data_limite_impugnacao DATE,
    -- Contato
    emails TEXT,
    -- Financeiro
    honorarios DECIMAL(10,2),
    status_honorarios TEXT,
    data_julgamento DATE,
    -- Perito
    perito_responsavel TEXT,
    multi_perito BOOLEAN,
    peritos_no_processo TEXT,
    -- Gestão
    status TEXT,
    observacoes TEXT,
    metadata JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_processos_status ON processos(status);
CREATE INDEX idx_processos_cidade ON processos(cidade);
CREATE INDEX idx_processos_numero ON processos(numero_processo);

CREATE TRIGGER trigger_processos_updated_at
    BEFORE UPDATE ON processos
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at();

-- ============================================================
-- 3. PERICIAS (dados pós-vistoria — preenchidos no checklist)
-- ============================================================
CREATE TABLE pericias (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID UNIQUE NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    -- Agendamento
    data_pericia DATE,
    hora_pericia TIME,
    -- Vistoria
    data_vistoria TEXT,
    hora_vistoria TEXT,
    local_vistoria TEXT,
    -- Relatos
    acompanhantes TEXT,
    atividades_descritas TEXT,
    versao_reclamada TEXT,
    depoimentos TEXT,
    produtos_quimicos TEXT,
    equipamentos_utilizados TEXT,
    outras_info TEXT,
    -- Características do local
    setor TEXT,
    localizacao TEXT,
    construcao TEXT,
    cobertura TEXT,
    piso TEXT,
    iluminacao TEXT,
    ventilacao TEXT,
    pe_direito_m DECIMAL(5,2),
    area_total_m2 DECIMAL(10,2),
    -- EPIs/EPCs
    epis_fornecidos TEXT,
    epcs_existentes TEXT,
    -- Agentes avaliados
    agentes_insalubres_avaliados TEXT,
    agentes_periculosos_avaliados TEXT,
    insalubridade_analise JSONB,
    periculosidade_analise JSONB,
    -- Classificação
    grau_risco_nr4 TEXT,
    -- Timestamps
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_pericias_processo ON pericias(processo_id);

CREATE TRIGGER trigger_pericias_updated_at
    BEFORE UPDATE ON pericias
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at();

-- ============================================================
-- 4. RECLAMADAS
-- ============================================================
CREATE TABLE reclamadas (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    nome TEXT NOT NULL,
    cnpj TEXT,
    ramo_atividade TEXT,
    principal BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_reclamadas_processo ON reclamadas(processo_id);

-- ============================================================
-- 5. PROCESSO_PERITOS (N:N)
-- ============================================================
CREATE TABLE processo_peritos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    perito_id UUID NOT NULL REFERENCES peritos(id) ON DELETE CASCADE,
    tipo_pericia TEXT,
    responsavel BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(processo_id, perito_id)
);

CREATE INDEX idx_processo_peritos_processo ON processo_peritos(processo_id);
CREATE INDEX idx_processo_peritos_perito ON processo_peritos(perito_id);

-- ============================================================
-- 6. QUESITOS
-- ============================================================
CREATE TABLE quesitos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    parte TEXT NOT NULL CHECK (parte IN ('reclamante', 'reclamada', 'juizo')),
    numero INTEGER,
    pergunta TEXT,
    resposta TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_quesitos_processo ON quesitos(processo_id);

-- ============================================================
-- 7. CATALOGO_EPIS
-- ============================================================
CREATE TABLE catalogo_epis (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nome TEXT UNIQUE NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('EPI', 'EPC')),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- 8. PROCESSO_EPIS
-- ============================================================
CREATE TABLE processo_epis (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    epi_id UUID NOT NULL REFERENCES catalogo_epis(id) ON DELETE CASCADE,
    observacao TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(processo_id, epi_id)
);

CREATE INDEX idx_processo_epis_processo ON processo_epis(processo_id);

-- ============================================================
-- 9. CATALOGO_AGENTES
-- ============================================================
CREATE TABLE catalogo_agentes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nome TEXT NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('insalubre', 'periculoso')),
    nr_referencia TEXT,
    anexo TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(nome, tipo)
);

-- ============================================================
-- 10. PROCESSO_AGENTES
-- ============================================================
CREATE TABLE processo_agentes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    agente_id UUID NOT NULL REFERENCES catalogo_agentes(id) ON DELETE CASCADE,
    avaliado BOOLEAN DEFAULT TRUE,
    resultado TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(processo_id, agente_id)
);

CREATE INDEX idx_processo_agentes_processo ON processo_agentes(processo_id);

-- ============================================================
-- 11. LAUDOS
-- ============================================================
CREATE TABLE laudos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    processo_id UUID NOT NULL REFERENCES processos(id) ON DELETE CASCADE,
    tipo TEXT CHECK (tipo IN ('pre_laudo', 'laudo_final')),
    arquivo TEXT,
    data_geracao TIMESTAMPTZ,
    data_entrega DATE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_laudos_processo ON laudos(processo_id);

-- Indices adicionais para performance (migration v2)
CREATE INDEX IF NOT EXISTS idx_peritos_nome ON peritos(nome);
CREATE INDEX IF NOT EXISTS idx_catalogo_agentes_nome_tipo ON catalogo_agentes(nome, tipo);
CREATE INDEX IF NOT EXISTS idx_catalogo_epis_nome ON catalogo_epis(nome);

-- Trigger updated_at para peritos
CREATE TRIGGER trigger_peritos_updated_at
    BEFORE UPDATE ON peritos
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ============================================================
-- TRT Profiles: perfis de extração por região (Multi-TRT)
-- ============================================================
CREATE TABLE IF NOT EXISTS trt_profiles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trt_code TEXT UNIQUE NOT NULL,
    profile JSONB NOT NULL DEFAULT '{}',
    confidence REAL DEFAULT 0.0,
    samples_analyzed INTEGER DEFAULT 0,
    corrections_applied INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TRIGGER trigger_trt_profiles_updated_at
    BEFORE UPDATE ON trt_profiles
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- Correções de extração: log de correções do usuário para aprendizado
CREATE TABLE IF NOT EXISTS extraction_corrections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    numero_processo TEXT NOT NULL,
    trt_code TEXT NOT NULL,
    campo TEXT NOT NULL,
    valor_extraido TEXT,
    valor_corrigido TEXT,
    pattern_gerado TEXT,
    pattern_validado BOOLEAN DEFAULT FALSE,
    applied_to_profile BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_corrections_trt ON extraction_corrections(trt_code);
CREATE INDEX IF NOT EXISTS idx_corrections_campo ON extraction_corrections(campo);
CREATE INDEX IF NOT EXISTS idx_corrections_processo ON extraction_corrections(numero_processo);
