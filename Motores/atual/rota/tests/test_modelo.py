"""Testes de rota.modelo — CRUD com mocks de Supabase HTTP."""
from __future__ import annotations
import unittest
from datetime import date
from unittest.mock import patch

from rota.modelo import (
    criar_rota, get_rota, listar_rotas, get_rota_detalhada,
    adicionar_parada, remover_parada, reordenar_paradas,
)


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


class TestAdicionarParada(unittest.TestCase):

    @patch("rota.modelo._post")
    @patch("rota.modelo._get")
    def test_adiciona_no_fim_quando_ordem_nao_especificada(self, mock_get, mock_post):
        # Já existem 2 paradas (ordem 1 e 2)
        mock_get.return_value = [{"ordem": 1}, {"ordem": 2}]
        mock_post.return_value = [{"id": "parada-3-id"}]
        parada_id = adicionar_parada(rota_id="rota-x", processo_id="proc-y")
        self.assertEqual(parada_id, "parada-3-id")
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["ordem"], 3)

    @patch("rota.modelo._post")
    @patch("rota.modelo._get")
    def test_primeira_parada_recebe_ordem_1(self, mock_get, mock_post):
        mock_get.return_value = []  # rota vazia
        mock_post.return_value = [{"id": "p1"}]
        adicionar_parada(rota_id="r", processo_id="proc")
        payload = mock_post.call_args.args[1][0]
        self.assertEqual(payload["ordem"], 1)


class TestRemoverParada(unittest.TestCase):

    @patch("rota.modelo._delete")
    def test_remove_por_id(self, mock_delete):
        remover_parada("parada-x")
        mock_delete.assert_called_once_with("rota_paradas?id=eq.parada-x")


class TestReordenarParadas(unittest.TestCase):

    @patch("rota.modelo._patch")
    def test_aplica_ordem_segundo_lista(self, mock_patch):
        reordenar_paradas("rota-x", ["parada-c", "parada-a", "parada-b"])
        # Cada parada recebeu seu PATCH
        self.assertEqual(mock_patch.call_count, 3)
        # Primeira ordem aplicada à parada-c
        call_0 = mock_patch.call_args_list[0]
        self.assertIn("parada-c", call_0.args[0])
        self.assertEqual(call_0.args[1], {"ordem": 1})


class TestListarRotas(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_lista_todas_do_perito(self, mock_get):
        mock_get.return_value = [
            {"id": "r1", "data": "2026-05-03", "status": "confirmada"},
            {"id": "r2", "data": "2026-05-10", "status": "draft"},
        ]
        rotas = listar_rotas(perito_id="p1")
        self.assertEqual(len(rotas), 2)

    @patch("rota.modelo._get")
    def test_filtra_por_status(self, mock_get):
        mock_get.return_value = [{"id": "r1"}]
        listar_rotas(perito_id="p1", status="draft")
        called_url = mock_get.call_args.args[0]
        self.assertIn("status=eq.draft", called_url)


class TestGetRotaDetalhada(unittest.TestCase):

    @patch("rota.modelo._get")
    def test_compoe_rota_paradas_processos(self, mock_get):
        # 1ª chamada: rota; 2ª: paradas com processos embutidos
        mock_get.side_effect = [
            [{"id": "r1", "data": "2026-05-03", "status": "draft"}],
            [
                {
                    "id": "p1", "ordem": 1, "processo_id": "proc-a",
                    "processos": {"numero_processo": "1234567-89", "cidade": "São Paulo"},
                },
                {
                    "id": "p2", "ordem": 2, "processo_id": "proc-b",
                    "processos": {"numero_processo": "9876543-21", "cidade": "Osasco"},
                },
            ],
        ]
        result = get_rota_detalhada("r1")
        self.assertEqual(result["id"], "r1")
        self.assertEqual(len(result["paradas"]), 2)
        self.assertEqual(result["paradas"][0]["processo"]["cidade"], "São Paulo")

    @patch("rota.modelo._get")
    def test_rota_inexistente_retorna_none(self, mock_get):
        mock_get.return_value = []
        self.assertIsNone(get_rota_detalhada("nao-existe"))


if __name__ == "__main__":
    unittest.main()
