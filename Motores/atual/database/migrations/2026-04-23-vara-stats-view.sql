-- Migration: view vara_stats — estatísticas agregadas por vara
-- Data: 2026-04-23
-- Status: APLICADA em 2026-04-23 via Chrome MCP
-- Contexto: habilita extrator/vara_monitor.py a usar SQL server-side (1 request)
--
-- IMPORTANTE: usa subqueries correlacionadas (não LEFT JOIN) para evitar
-- cartesiano — 1 vara × N correções inflava COUNT(*) proporcionalmente.

CREATE OR REPLACE VIEW vara_stats AS
SELECT
  p.vara,
  COUNT(*)::int AS total_processos,
  (SELECT COUNT(*)::int FROM extraction_corrections ec
   WHERE ec.vara = p.vara) AS total_correcoes,
  CASE
    WHEN COUNT(*) = 0 THEN 0::numeric
    ELSE ROUND(((SELECT COUNT(*)::numeric FROM extraction_corrections ec
                 WHERE ec.vara = p.vara) / COUNT(*)) * 100, 1)
  END AS taxa_erro_pct,
  ROUND((
    CASE
      WHEN COUNT(*) = 0 THEN 0
      ELSE ((SELECT COUNT(*)::numeric FROM extraction_corrections ec
             WHERE ec.vara = p.vara) / COUNT(*) * 100)
           * LN(GREATEST(COUNT(*), 2))
    END
  )::numeric, 2) AS score,
  (SELECT ARRAY_AGG(campo ORDER BY cnt DESC) FROM (
     SELECT campo, COUNT(*) AS cnt
     FROM extraction_corrections ec
     WHERE ec.vara = p.vara
     GROUP BY campo
     ORDER BY cnt DESC
     LIMIT 3
  ) t) AS campos_problematicos,
  MIN(p.created_at) AS primeiro_visto,
  MAX(p.created_at) AS ultimo_visto
FROM processos p
WHERE p.vara IS NOT NULL
GROUP BY p.vara
ORDER BY score DESC;

-- Verificar
-- SELECT vara, total_processos, total_correcoes, taxa_erro_pct, score
-- FROM vara_stats ORDER BY score DESC LIMIT 10;
