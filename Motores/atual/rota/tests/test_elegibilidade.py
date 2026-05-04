"""Testes de rota.elegibilidade."""
from __future__ import annotations
import unittest
from unittest.mock import patch

from rota.elegibilidade import listar_elegiveis


class TestListarElegiveis(unittest.TestCase):

    @patch("rota.elegibilidade._get")
    def test_filtra_fase_agendamento(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1")
        url = mock_get.call_args.args[0]
        self.assertIn("fase=eq.agendamento", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_perito_via_processo_peritos(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p-uuid-123")
        url = mock_get.call_args.args[0]
        self.assertIn("processo_peritos.perito_id=eq.p-uuid-123", url)
        self.assertIn("processo_peritos!inner(perito_id)", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_por_cidade(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1", cidade="São Paulo")
        url = mock_get.call_args.args[0]
        self.assertIn("cidade=eq.S%C3%A3o%20Paulo", url)

    @patch("rota.elegibilidade._get")
    def test_filtra_urgentes_so(self, mock_get):
        mock_get.return_value = []
        listar_elegiveis(perito_id="p1", urgencia="urgente")
        url = mock_get.call_args.args[0]
        # Urgente = data_limite <= hoje + 7 dias
        self.assertIn("data_limite=lte.", url)

    @patch("rota.elegibilidade._get")
    def test_retorna_lista(self, mock_get):
        mock_get.return_value = [
            {"id": "p1", "numero_processo": "1234", "cidade": "São Paulo"},
            {"id": "p2", "numero_processo": "5678", "cidade": "Osasco"},
        ]
        result = listar_elegiveis(perito_id="p1")
        self.assertEqual(len(result), 2)


if __name__ == "__main__":
    unittest.main()
