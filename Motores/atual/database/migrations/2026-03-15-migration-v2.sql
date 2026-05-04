-- SmartFlow Migration v2 - Base Conhecimento + Indices + RAG
-- Executar no Supabase SQL Editor

-- Criar tabela base_conhecimento_chunks

CREATE TABLE IF NOT EXISTS base_conhecimento_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    titulo TEXT NOT NULL,
    tipo TEXT NOT NULL,
    conteudo TEXT NOT NULL,
    embedding VECTOR(384),
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);
    

-- Criar indice tipo
CREATE INDEX IF NOT EXISTS idx_conhecimento_tipo ON base_conhecimento_chunks(tipo);

-- Criar RPC buscar_conhecimento

CREATE OR REPLACE FUNCTION buscar_conhecimento(
    query_embedding VECTOR(384),
    filter_tipo TEXT DEFAULT NULL,
    match_threshold FLOAT DEFAULT 0.3,
    match_count INT DEFAULT 5
) RETURNS TABLE (id UUID, titulo TEXT, tipo TEXT, conteudo TEXT, similarity FLOAT)
LANGUAGE plpgsql AS $$
BEGIN
    RETURN QUERY
    SELECT bc.id, bc.titulo, bc.tipo, bc.conteudo,
           1 - (bc.embedding <=> query_embedding) AS similarity
    FROM base_conhecimento_chunks bc
    WHERE (filter_tipo IS NULL OR bc.tipo = filter_tipo)
      AND 1 - (bc.embedding <=> query_embedding) > match_threshold
    ORDER BY bc.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;
    

-- Criar indice peritos nome
CREATE INDEX IF NOT EXISTS idx_peritos_nome ON peritos(nome);

-- Criar indice catalogo_agentes
CREATE INDEX IF NOT EXISTS idx_catalogo_agentes_nome_tipo ON catalogo_agentes(nome, tipo);

-- Criar indice catalogo_epis
CREATE INDEX IF NOT EXISTS idx_catalogo_epis_nome ON catalogo_epis(nome);

-- Criar trigger peritos updated_at

CREATE TRIGGER trigger_peritos_updated_at
    BEFORE UPDATE ON peritos
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
    