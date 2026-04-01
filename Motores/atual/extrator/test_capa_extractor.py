"""Unit tests for capa_extractor.py (Step 2 -- first-page extractor)."""

import unittest
from capa_extractor import CapaExtractor, CapaResult


# --- Realistic first-page samples -----------------------------------------

SAMPLE_FULL = """PODER JUDICIÁRIO
JUSTIÇA DO TRABALHO
TRT da 2ª Região

Processo nº 1001832-20.2025.5.02.0511

RECLAMANTE: JOSE DA SILVA SANTOS
ADVOGADO: DRA. MARIA OLIVEIRA OAB/SP 123456
RECLAMADO: CONSTRUTORA ABC LTDA
ADVOGADO: DR. PEDRO SOUZA OAB/SP 654321
PERITO: ANNA PAULA MARSIGLIA DE OLIVEIRA
PERITO: LUIZ CARLOS FERREIRA

Data da Autuação: 15/03/2025
Valor da Causa: R$ 150.000,00

Vara do Trabalho de Guarulhos - 5ª
\x0cSegunda página do processo...
Conteúdo da ata de audiência aqui."""

SAMPLE_MINIMAL = """Processo 1007777-55.2024.5.15.0042
RECLAMANTE: ANA MARIA
RECLAMADO: EMPRESA X"""

SAMPLE_EMPTY = ""

SAMPLE_NO_MATCH = """Documento qualquer sem dados de processo."""

SAMPLE_TRIBUNAL_FALLBACK = """Tribunal Regional do Trabalho da 15
Processo nº 0001234-56.2023.5.15.0001
RECLAMANTE: FULANO DE TAL
RECLAMADA: EMPRESA Y LTDA
Data da Autuação: 01/01/2023
Valor da causa R$ 50.000,00"""

SAMPLE_DIRTY_RECLAMADA = """Processo nº 1009999-88.2024.5.02.0100
RECLAMANTE: JOAO TESTE
RECLAMADO: admitida em 01/01/2020 para exercer a função de operador
RECLAMADO: EMPRESA LIMPA LTDA
"""


class TestExtractFirstPage(unittest.TestCase):
    def test_splits_on_form_feed(self):
        result = CapaExtractor.extract_first_page(SAMPLE_FULL)
        self.assertNotIn('\x0c', result)
        self.assertIn('1001832', result)
        self.assertNotIn('Segunda página', result)

    def test_empty_input(self):
        self.assertEqual(CapaExtractor.extract_first_page(''), '')
        self.assertEqual(CapaExtractor.extract_first_page(None), '')

    def test_no_form_feed(self):
        result = CapaExtractor.extract_first_page(SAMPLE_MINIMAL)
        self.assertEqual(result, SAMPLE_MINIMAL)


class TestCapaExtractorFull(unittest.TestCase):
    def setUp(self):
        self.extractor = CapaExtractor()
        first_page = CapaExtractor.extract_first_page(SAMPLE_FULL)
        self.result = self.extractor.extract(first_page)

    def test_returns_capa_result(self):
        self.assertIsInstance(self.result, CapaResult)

    def test_numero_processo(self):
        self.assertEqual(self.result.numero_processo, '1001832-20.2025.5.02.0511')

    def test_regiao_trt(self):
        self.assertEqual(self.result.regiao_trt, 'TRT2')

    def test_reclamante(self):
        self.assertEqual(self.result.reclamante, 'JOSE DA SILVA SANTOS')

    def test_reclamada(self):
        self.assertEqual(self.result.reclamada, 'CONSTRUTORA ABC LTDA')

    def test_data_autuacao(self):
        self.assertEqual(self.result.data_autuacao, '15/03/2025')

    def test_valor_causa(self):
        self.assertEqual(self.result.valor_causa, 'R$ 150.000,00')

    def test_vara(self):
        self.assertIsNotNone(self.result.vara)
        self.assertIn('Guarulhos', self.result.vara)

    def test_peritos(self):
        self.assertEqual(len(self.result.peritos), 2)
        self.assertIn('ANNA PAULA MARSIGLIA DE OLIVEIRA', self.result.peritos)
        self.assertIn('LUIZ CARLOS FERREIRA', self.result.peritos)


class TestCapaExtractorMinimal(unittest.TestCase):
    def setUp(self):
        self.extractor = CapaExtractor()
        self.result = self.extractor.extract(SAMPLE_MINIMAL)

    def test_numero_processo(self):
        self.assertEqual(self.result.numero_processo, '1007777-55.2024.5.15.0042')

    def test_trt_from_number(self):
        self.assertEqual(self.result.regiao_trt, 'TRT15')

    def test_reclamante(self):
        self.assertEqual(self.result.reclamante, 'ANA MARIA')

    def test_reclamada(self):
        self.assertEqual(self.result.reclamada, 'EMPRESA X')

    def test_missing_fields(self):
        self.assertIsNone(self.result.data_autuacao)
        self.assertIsNone(self.result.valor_causa)
        self.assertEqual(self.result.peritos, [])


class TestCapaExtractorEmpty(unittest.TestCase):
    def test_empty_text(self):
        extractor = CapaExtractor()
        result = extractor.extract(SAMPLE_EMPTY)
        self.assertEqual(result.numero_processo, '')
        self.assertEqual(result.regiao_trt, '')
        self.assertIsNone(result.reclamante)
        self.assertIsNone(result.reclamada)
        self.assertEqual(result.peritos, [])

    def test_no_match_text(self):
        extractor = CapaExtractor()
        result = extractor.extract(SAMPLE_NO_MATCH)
        self.assertEqual(result.numero_processo, '')


class TestCapaExtractorFallback(unittest.TestCase):
    def test_tribunal_fallback(self):
        extractor = CapaExtractor()
        result = extractor.extract(SAMPLE_TRIBUNAL_FALLBACK)
        self.assertEqual(result.regiao_trt, 'TRT15')
        self.assertEqual(result.data_autuacao, '01/01/2023')
        self.assertEqual(result.valor_causa, 'R$ 50.000,00')


class TestDirtyReclamada(unittest.TestCase):
    def test_filters_invalid_reclamada(self):
        extractor = CapaExtractor()
        result = extractor.extract(SAMPLE_DIRTY_RECLAMADA)
        self.assertEqual(result.reclamada, 'EMPRESA LIMPA LTDA')


if __name__ == '__main__':
    unittest.main()
