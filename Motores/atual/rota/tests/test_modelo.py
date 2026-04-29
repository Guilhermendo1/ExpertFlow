"""Testes de rota.modelo — CRUD com mocks de Supabase HTTP."""
from __future__ import annotations
import unittest
from datetime import date
from unittest.mock import patch

from rota.modelo import criar_rota, get_rota


class TestCriarRota(unittest.TestCase):

    @patch("rota.modelo._post")
    def test_cria_rota_com_defaults(self, mock_post):
        mock_post.return_value = [{"id": "abc-uuid", "perito_id": "perito-1", "data": "2026-05-03"}]
        rota_id = criar_rota(perito_id="perito-1", data=date(2026, 5, 3))
        self.assertEqual(rota_id, "abc-uuid")
        # Conferir payload chamado
        called_with = mock_post.call_args
        self.assertEqual(called_with.args[0], "rotas")
        payload = called_with.args[1][0]
        self.assertEqual(payload["perito_id"], "perito-1")
        self.assertEqual(payload["data"], "2026-05-03")
        self.assertEqual(payload["status"], "draft")

    @patch("rota.modelo._post")
    def test_cria_rota_com_overrides(self, mock_post):
        mock_post.return_value = [{"id": "x"}]
        criar_rota(
            perito_id="p1", data=date(2026, 5, 3),
            hora_inicio="08:30", duracao_padrao_min=45, buffer_padrao_min=20,
        )
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["hora_inicio"], "08:30")
        self.assertEqual(payload["duracao_padrao_min"], 45)
        self.assertEqual(payload["buffer_padrao_min"], 20)


class TestGetRota(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_get_rota_existente(self, mock_get):
        mock_get.return_value = [{"id": "abc", "data": "2026-05-03", "status": "draft"}]
        result = get_rota("abc")
        self.assertEqual(result["id"], "abc")
        self.assertEqual(result["status"], "draft")

    @patch("rota.modelo._get")
    def test_get_rota_inexistente_retorna_none(self, mock_get):
        mock_get.return_value = []
        self.assertIsNone(get_rota("nao-existe"))


if __name__ == "__main__":
    unittest.main()
