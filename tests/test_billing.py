#!/usr/bin/env python3
"""Testes para o sistema de billing (wallet + créditos)."""
import pytest
from unittest.mock import patch, MagicMock


class TestPrecos:
    def test_precos_definidos(self):
        from database.billing import PRECOS
        assert PRECOS["pre_laudo"] == 8
        assert PRECOS["epi_pagina"] == 3
        assert PRECOS["esclarecimentos"] == 10

    def test_free_extracoes(self):
        from database.billing import FREE_EXTRACOES_MES
        assert FREE_EXTRACOES_MES == 3


class TestVerificarCreditos:
    @patch("database.billing._get")
    @patch("database.billing._post")
    def test_plano_free_rejeita(self, mock_post, mock_get):
        from database.billing import verificar_creditos, PlanoNaoPermiteError
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 100, "plano": "free"}]
        with pytest.raises(PlanoNaoPermiteError):
            verificar_creditos("p1", "pre_laudo")

    @patch("database.billing._get")
    def test_plano_pro_suficiente(self, mock_get):
        from database.billing import verificar_creditos
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 50, "plano": "pro",
                                  "total_creditos_comprados": 100, "total_creditos_consumidos": 50}]
        result = verificar_creditos("p1", "pre_laudo")
        assert result["suficiente"] is True
        assert result["custo"] == 8
        assert result["saldo"] == 50

    @patch("database.billing._get")
    def test_plano_pro_insuficiente(self, mock_get):
        from database.billing import verificar_creditos
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 5, "plano": "pro",
                                  "total_creditos_comprados": 10, "total_creditos_consumidos": 5}]
        result = verificar_creditos("p1", "pre_laudo")
        assert result["suficiente"] is False
        assert result["custo"] == 8
        assert result["saldo"] == 5

    @patch("database.billing._get")
    def test_epi_multiplas_paginas(self, mock_get):
        from database.billing import verificar_creditos
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 100, "plano": "pro",
                                  "total_creditos_comprados": 100, "total_creditos_consumidos": 0}]
        result = verificar_creditos("p1", "epi_pagina", quantidade=5)
        assert result["custo"] == 15  # 3 × 5 páginas


class TestConsumirCreditos:
    @patch("database.billing._post")
    @patch("database.billing._patch")
    @patch("database.billing._get")
    def test_consumo_debita_saldo(self, mock_get, mock_patch, mock_post):
        from database.billing import consumir_creditos
        mock_get.side_effect = [
            [{"id": "w1", "perito_id": "p1", "saldo": 50, "plano": "pro",
              "total_creditos_comprados": 100, "total_creditos_consumidos": 50}],
            [{"total_creditos_consumidos": 50}],
        ]
        result = consumir_creditos("p1", "pre_laudo", numero_processo="1001424")
        assert result["saldo_anterior"] == 50
        assert result["custo"] == 8
        assert result["saldo_posterior"] == 42
        mock_patch.assert_called_once()  # wallet atualizada
        mock_post.assert_called_once()   # transação registrada

    @patch("database.billing._get")
    def test_consumo_sem_saldo_falha(self, mock_get):
        from database.billing import consumir_creditos, SaldoInsuficienteError
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 3, "plano": "pro",
                                  "total_creditos_comprados": 10, "total_creditos_consumidos": 7}]
        with pytest.raises(SaldoInsuficienteError) as exc:
            consumir_creditos("p1", "pre_laudo")
        assert exc.value.necessario == 8
        assert exc.value.disponivel == 3


class TestRecarregar:
    @patch("database.billing._post")
    @patch("database.billing._patch")
    @patch("database.billing._get")
    def test_recarga_adiciona_saldo(self, mock_get, mock_patch, mock_post):
        from database.billing import recarregar
        mock_get.return_value = [{"id": "w1", "perito_id": "p1", "saldo": 20, "plano": "pro",
                                  "total_creditos_comprados": 50, "total_creditos_consumidos": 30}]
        result = recarregar("p1", 120, valor_pago_brl=120.00, pacote="popular")
        assert result["saldo_anterior"] == 20
        assert result["creditos_adicionados"] == 120
        assert result["saldo_posterior"] == 140


class TestRelatorioEpi:
    @patch("extrator.gerar_relatorio_epi._get")
    def test_sem_epis(self, mock_get):
        from extrator.gerar_relatorio_epi import gerar_relatorio_epi
        mock_get.return_value = []
        result = gerar_relatorio_epi("1001424-29.2025.5.02.0511")
        assert result["itens"] == []
        assert "Nenhum EPI" in result["resumo"]

    @patch("extrator.gerar_relatorio_epi._get")
    def test_com_epis(self, mock_get):
        from extrator.gerar_relatorio_epi import gerar_relatorio_epi
        mock_get.side_effect = [
            # epi_entregas
            [
                {"ca": "41426", "descricao": "Calçado Segurança", "data_entrega": "2023-11-06",
                 "quantidade": 1, "unidade": "Par", "assinatura": True, "funcionario": "João",
                 "funcao": "Montador", "secao": "Produção"},
                {"ca": "", "descricao": "Luva Nitrílica", "data_entrega": "2023-11-06",
                 "quantidade": 5, "assinatura": False, "funcionario": "João",
                 "funcao": "Montador", "secao": "Produção"},
            ],
            # epi_catalogo CA 41426
            [{"ca": "41426", "descricao": "Calçado de Segurança", "fabricante": "Marluvas",
              "validade": "2027-01-01"}],
        ]
        result = gerar_relatorio_epi("1001424-29.2025.5.02.0511")
        assert result["resumo"]["total_epis"] == 2
        assert result["resumo"]["com_assinatura"] == 1
        assert result["resumo"]["sem_ca"] == 1
        assert len(result["alertas"]) >= 1  # Luva sem CA
        assert "41426" in result["texto_formatado"]
