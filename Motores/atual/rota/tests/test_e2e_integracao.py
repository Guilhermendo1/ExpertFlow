"""Smoke test E2E do Roteirizador contra Supabase staging.

NÃO RODA POR PADRÃO — exige ENV `SMARTFLOW_E2E=1` para ativar.
Cria uma rota de teste, adiciona paradas, confirma, valida fase=pericia
e LIMPA os dados de teste no final.

Pré-requisitos:
  - SUPABASE_URL e SUPABASE_KEY configuradas (.env)
  - Existir um perito de teste no Supabase (com ENV SMARTFLOW_TEST_PERITO_ID)
  - Existirem 1+ processos do perito em fase='agendamento' (ENV
    SMARTFLOW_TEST_PROCESSO_IDS, separados por vírgula, mínimo 1)

Uso:
  cd Motores/atual && SMARTFLOW_E2E=1 \\
    SMARTFLOW_TEST_PERITO_ID=<uuid> \\
    SMARTFLOW_TEST_PROCESSO_IDS=<uuid1>,<uuid2> \\
    python3 -m pytest rota/tests/test_e2e_integracao.py -v -s
"""
from __future__ import annotations

import os
import unittest
from datetime import date, timedelta

import pytest

E2E_ATIVO = os.getenv("SMARTFLOW_E2E") == "1"
PERITO_ID = os.getenv("SMARTFLOW_TEST_PERITO_ID", "")
PROCESSO_IDS = [
    p.strip() for p in os.getenv("SMARTFLOW_TEST_PROCESSO_IDS", "").split(",") if p.strip()
]


@pytest.mark.skipif(not E2E_ATIVO, reason="E2E desativado (defina SMARTFLOW_E2E=1)")
@pytest.mark.skipif(not PERITO_ID, reason="SMARTFLOW_TEST_PERITO_ID não definido")
@pytest.mark.skipif(not PROCESSO_IDS, reason="SMARTFLOW_TEST_PROCESSO_IDS vazio")
class TestE2ERoteirizador(unittest.TestCase):

    rota_id: str = ""

    def test_fluxo_completo(self):
        from rota.modelo import (
            criar_rota, adicionar_parada, get_rota_detalhada,
        )
        from rota.confirmacao import confirmar_rota
        from database.supabase._http import _delete

        # Data 30 dias no futuro (não atrapalha rotas reais)
        data_teste = date.today() + timedelta(days=30)

        # 1. Criar rota
        rota_id = criar_rota(perito_id=PERITO_ID, data=data_teste)
        self.__class__.rota_id = rota_id
        self.assertIsNotNone(rota_id)

        # 2. Adicionar paradas
        for proc_id in PROCESSO_IDS[:2]:  # até 2 paradas
            adicionar_parada(rota_id, proc_id)

        # 3. Buscar detalhada
        rota = get_rota_detalhada(rota_id)
        self.assertEqual(rota["status"], "draft")
        self.assertGreaterEqual(len(rota["paradas"]), 1)

        # 4. Confirmar
        result = confirmar_rota(rota_id)
        self.assertEqual(result["status"], "confirmada")
        self.assertGreaterEqual(result["paradas_confirmadas"], 1)

        # 5. Verificar fase do(s) processo(s) deve ser 'pericia'
        from database.supabase._http import _get
        for proc_id in PROCESSO_IDS[:2]:
            rows = _get(f"processos?id=eq.{proc_id}&select=fase")
            self.assertEqual(rows[0]["fase"], "pericia",
                             f"Processo {proc_id} deveria estar em fase=pericia")

    def tearDown(self):
        # Cleanup: deleta a rota de teste e qualquer registro residual
        if self.__class__.rota_id:
            from database.supabase._http import _delete
            _delete(f"rotas?id=eq.{self.__class__.rota_id}")
            # rota_paradas têm CASCADE, somem junto
            # NÃO limpamos pericias — se confirmou, é dado real do staging


if __name__ == "__main__":
    unittest.main()
