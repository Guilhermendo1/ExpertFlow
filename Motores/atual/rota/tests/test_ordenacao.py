"""Testes de rota.ordenacao — lógica pura, sem dependência de Supabase."""
from __future__ import annotations
import unittest

from rota.ordenacao import agrupar_por_cidade


class TestAgruparPorCidade(unittest.TestCase):

    def test_paradas_mesmo_grupo_ficam_juntas(self):
        paradas = [
            {"id": "1", "cidade": "São Paulo"},
            {"id": "2", "cidade": "Osasco"},
            {"id": "3", "cidade": "São Paulo"},
            {"id": "4", "cidade": "Osasco"},
        ]
        result = agrupar_por_cidade(paradas)
        cidades_em_ordem = [p["cidade"] for p in result]
        # Cada cidade aparece em bloco contíguo
        self.assertEqual(cidades_em_ordem.count("São Paulo"), 2)
        self.assertEqual(cidades_em_ordem.count("Osasco"), 2)
        for i in range(len(cidades_em_ordem) - 1):
            if cidades_em_ordem[i] == cidades_em_ordem[i + 1]:
                continue
            # Quando muda de cidade, não pode voltar pra primeira
            self.assertNotIn(cidades_em_ordem[i], cidades_em_ordem[i + 2:])

    def test_uma_cidade_so_preserva_ordem(self):
        paradas = [
            {"id": "1", "cidade": "São Paulo"},
            {"id": "2", "cidade": "São Paulo"},
            {"id": "3", "cidade": "São Paulo"},
        ]
        result = agrupar_por_cidade(paradas)
        self.assertEqual([p["id"] for p in result], ["1", "2", "3"])

    def test_lista_vazia_retorna_vazia(self):
        self.assertEqual(agrupar_por_cidade([]), [])

    def test_cidade_em_branco_vai_pro_fim(self):
        paradas = [
            {"id": "1", "cidade": ""},
            {"id": "2", "cidade": "São Paulo"},
            {"id": "3", "cidade": None},
        ]
        result = agrupar_por_cidade(paradas)
        # Cidade preenchida vem primeiro
        self.assertEqual(result[0]["id"], "2")


if __name__ == "__main__":
    unittest.main()
