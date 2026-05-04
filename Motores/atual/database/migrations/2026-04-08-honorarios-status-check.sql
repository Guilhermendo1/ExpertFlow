-- Migração: CHECK constraint em honorarios.status
-- Data: 2026-04-08
-- Contexto: garantir vocabulário consistente do status de honorário
--
-- Vocabulário oficial:
--   aguardando  → honorário arbitrado, esperando prazo de pagamento
--   pago        → pagamento confirmado (data_pagamento setada)
--   em_atraso   → data_previsao_pagamento < hoje e data_pagamento null
--   cancelado   → processo encerrado sem pagamento efetivo
--   contestado  → reclamante/reclamada contestou o valor arbitrado

-- 1. Normalizar valores existentes antes de aplicar constraint
UPDATE honorarios
  SET status = 'aguardando'
  WHERE status IN ('aguardando_pagamento', 'pendente', NULL, '');

-- 2. Drop old constraint se existir
ALTER TABLE honorarios DROP CONSTRAINT IF EXISTS honorarios_status_check;

-- 3. Add new constraint
ALTER TABLE honorarios ADD CONSTRAINT honorarios_status_check CHECK (
  status IS NULL OR status IN (
    'aguardando',
    'pago',
    'em_atraso',
    'cancelado',
    'contestado'
  )
);

-- 4. Verificar
SELECT status, COUNT(*) AS total
FROM honorarios
GROUP BY status
ORDER BY total DESC;
