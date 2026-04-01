import pytest
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from honorarios.controle_pagamento import processar_sentenca, confirmar_pagamento


@patch("honorarios.controle_pagamento._get_supabase")
def test_processar_sentenca(mock_sb):
    sb = MagicMock()
    sb._get.return_value = [{"id": "uuid-123"}]
    sb.upsert_honorario.return_value = True
    sb._patch.return_value = True
    mock_sb.return_value = sb

    r = processar_sentenca(
        "1001424-29.2025.5.02.0511",
        "Arbitro os honorários periciais em R$ 3.500,00, a cargo da reclamada.",
        "15/03/2026"
    )
    assert r["valor_arbitrado"] == 3500.00
    assert r["pagador"] == "reclamada"
    sb.upsert_honorario.assert_called_once()
    sb._patch.assert_called_once()


@patch("honorarios.controle_pagamento._get_supabase")
def test_confirmar_pagamento(mock_sb):
    sb = MagicMock()
    sb.registrar_pagamento.return_value = True
    mock_sb.return_value = sb

    ok = confirmar_pagamento("uuid-123", "20/03/2026")
    assert ok is True
    sb.registrar_pagamento.assert_called_once_with("uuid-123", "20/03/2026")
