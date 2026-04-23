-- ============================================================
-- TABELA: processo_chunks (RAG para extração híbrida)
-- ============================================================
-- Armazena chunks de texto dos processos com embeddings
-- para busca semântica durante a extração de campos

CREATE TABLE IF NOT EXISTS processo_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    processo_id UUID REFERENCES processos(id) ON DELETE CASCADE,
    numero_processo TEXT NOT NULL,
    tipo_documento TEXT,  -- peticao, ata, ppp, intimacao, contestacao
    chunk_index INTEGER,
    conteudo TEXT NOT NULL,
    embedding VECTOR(384),
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Índices para performance
CREATE INDEX IF NOT EXISTS idx_processo_chunks_numero
    ON processo_chunks(numero_processo);

CREATE INDEX IF NOT EXISTS idx_processo_chunks_tipo
    ON processo_chunks(tipo_documento);

-- Função RPC para busca semântica em chunks de processos
CREATE OR REPLACE FUNCTION buscar_processo_chunks(
    query_embedding VECTOR(384),
    filter_processo TEXT DEFAULT NULL,
    match_threshold FLOAT DEFAULT 0.3,
    match_count INT DEFAULT 5
)
RETURNS TABLE (
    id UUID,
    numero_processo TEXT,
    tipo_documento TEXT,
    chunk_index INTEGER,
    conteudo TEXT,
    metadata JSONB,
    similarity FLOAT
)
LANGUAGE plpgsql
AS $$
BEGIN
    RETURN QUERY
    SELECT
        pc.id,
        pc.numero_processo,
        pc.tipo_documento,
        pc.chunk_index,
        pc.conteudo,
        pc.metadata,
        1 - (pc.embedding <=> query_embedding) AS similarity
    FROM processo_chunks pc
    WHERE
        (filter_processo IS NULL OR pc.numero_processo = filter_processo)
        AND 1 - (pc.embedding <=> query_embedding) > match_threshold
    ORDER BY pc.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;


-- ============================================================
-- TABELA: documentos_conhecimento (RAG para laudos + NRs)
-- ============================================================
-- Armazena chunks de NRs, laudos de referencia, guias e templates
-- para busca semantica durante geracao de pre-laudos

CREATE TABLE IF NOT EXISTS documentos_conhecimento (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    titulo TEXT NOT NULL,
    tipo TEXT NOT NULL,  -- laudo_referencia, norma_regulamentadora, guia, impugnacao
    conteudo TEXT NOT NULL,
    embedding VECTOR(384),
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_conhecimento_tipo
    ON documentos_conhecimento(tipo);

-- Funcao RPC para busca semantica na base de conhecimento
CREATE OR REPLACE FUNCTION buscar_conhecimento(
    query_embedding VECTOR(384),
    filter_tipo TEXT DEFAULT NULL,
    match_threshold FLOAT DEFAULT 0.3,
    match_count INT DEFAULT 5
)
RETURNS TABLE (
    id UUID,
    titulo TEXT,
    tipo TEXT,
    conteudo TEXT,
    similarity FLOAT
)
LANGUAGE plpgsql
AS $$
BEGIN
    RETURN QUERY
    SELECT
        bc.id,
        bc.titulo,
        bc.tipo,
        bc.conteudo,
        1 - (bc.embedding <=> query_embedding) AS similarity
    FROM documentos_conhecimento bc
    WHERE
        (filter_tipo IS NULL OR bc.tipo = filter_tipo)
        AND 1 - (bc.embedding <=> query_embedding) > match_threshold
    ORDER BY bc.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;
