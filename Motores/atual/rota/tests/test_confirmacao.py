"""Testes de rota.confirmacao."""
from __future__ import annotations
import unittest
from unittest.mock import patch, MagicMock

from rota.confirmacao import confirmar_rota


class TestConfirmarRota(unittest.TestCase):

    @patch("rota.confirmacao.update_fase_for_numero")
    @patch("rota.confirmacao.upsert_pericia")
    @patch("rota.confirmacao._patch")
    @patch("rota.confirmacao.get_rota_detalhada")
    def test_confirma_rota_3_paradas(
        self, mock_get_rota, mock_patch, mock_upsert_pericia, mock_update_fase
    ):
        mock_get_rota.return_value = {
            "id": "rota-x",
            "data": "2026-05-03",
            "status": "draft",
            "paradas": [
                {
                    "id": "p1", "processo_id": "proc-a", "hora_inicio": "09:00",
                    "processo": {"numero_processo": "1234567-89"},
                },
                {
                    "id": "p2", "processo_id": "proc-b", "hora_inicio": "10:30",
                    "processo": {"numero_processo": "9876543-21"},
                },
                {
                    "id": "p3", "processo_id": "proc-c", "hora_inicio": "12:00",
                    "processo": {"numero_processo": "1111111-11"},
                },
            ],
        }
        mock_upsert_pericia.return_value = {"id": "pericia-fake"}
        mock_update_fase.return_value = "pericia"

        result = confirmar_rota("rota-x")

        # 3 chamadas a upsert_pericia (uma por parada)
        self.assertEqual(mock_upsert_pericia.call_count, 3)
        # Primeira chamada: processo_id correto + data + hora
        first_call = mock_upsert_pericia.call_args_list[0]
        self.assertEqual(first_call.args[0], "proc-a")
        dados = first_call.args[1]
        self.assertEqual(dados["data_pericia"], "2026-05-03")
        self.assertEqual(dados["hora_pericia"], "09:00")

        # update_fase_for_numero chamado para cada processo
        self.assertEqual(mock_update_fase.call_count, 3)

        # status da rota e das paradas atualizados
        # Primeiro patch: paradas → confirmada (3x); último: rota → confirmada
        self.assertGreaterEqual(mock_patch.call_count, 4)
        ultima_chamada_patch = mock_patch.call_args_list[-1]
        self.assertIn("rotas?id=eq.rota-x", ultima_chamada_patch.args[0])
        self.assertEqual(ultima_chamada_patch.args[1], {"status": "confirmada"})

        self.assertEqual(result["status"], "confirmada")
        self.assertEqual(result["paradas_confirmadas"], 3)

    @patch("rota.confirmacao.get_rota_detalhada")
    def test_rota_inexistente_dispara_value_error(self, mock_get_rota):
        mock_get_rota.return_value = None
        with self.assertRaises(ValueError):
            confirmar_rota("nao-existe")

    @patch("rota.confirmacao.get_rota_detalhada")
    def test_rota_sem_paradas_dispara_value_error(self, mock_get_rota):
        mock_get_rota.return_value = {"id": "r1", "paradas": []}
        with self.assertRaises(ValueError):
            confirmar_rota("r1")


if __name__ == "__main__":
    unittest.main()
