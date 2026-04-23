"""Regression tests para os 3 fixes do Tier 1 da 4ª auditoria (commit 514d77b).

Cada teste usa fixtures sintéticas minimamente representativas — sem depender
de processos privados. Roda rápido (sub-segundo), determinístico, zero I/O.

Fixes cobertos:
  1. Quesitos em numeração romana (i, ii, iii...) — RomanItemExtractor
  2. Vara 4.0 com pedido "Insalubridade e Periculosidade" inline — fallback
  3. OCR quebrado em "admitid a" / "admitid o" (espaço entre prefixo e vogal)

Executar: python3 -m extrator.tests.test_tier1_regression
Ou via unittest: python3 -m unittest extrator.tests.test_tier1_regression
"""
from __future__ import annotations

import unittest

from extrator.extractors.emprego import extract_employment
from extrator.extractors.vara_4_0 import extract_vara_4_0, merge_vara_4_0_into_result
from extrator.quesitos_v2.quesitos.item_extractor import (
    _has_roman_items,
    extract_items,
)


# ─── Fix 1: Quesitos em numeração romana ────────────────────────────────────

class TestRomanQuesitos(unittest.TestCase):
    """Petições de alguns escritórios usam i), ii), iii) em vez de 1., 2., 3."""

    def test_detecta_numeracao_romana(self):
        body = """
i) Qual é a função desempenhada pelo reclamante?
ii) Quais os agentes insalubres presentes no local de trabalho?
iii) O reclamante tinha direito a adicional de periculosidade?
"""
        lines = [l for l in body.splitlines() if l.strip()]
        self.assertTrue(_has_roman_items(lines),
                        'Deveria detectar >=2 items romanos')

    def test_extrai_items_romanos_com_conversao(self):
        body = """
i) Qual é a função desempenhada pelo reclamante?
ii) Quais os agentes insalubres presentes no local de trabalho?
iii) O reclamante tinha direito a adicional de periculosidade?
iv) Existia exposição a ruído superior ao limite de tolerância?
v) Havia fornecimento regular de EPI?
"""
        items = extract_items(body)
        self.assertEqual(len(items), 5, f'Esperava 5 items, obteve {len(items)}')
        # Numeração convertida para arábico
        numeros = [it.numero for it in items]
        self.assertEqual(numeros, ['1', '2', '3', '4', '5'])
        # Conteúdo preservado
        self.assertIn('função desempenhada', items[0].texto)
        self.assertIn('periculosidade', items[2].texto.lower())

    def test_dois_romanos_minimo_evita_falso_positivo(self):
        """Um único 'v)' isolado NÃO deve ativar o modo romano."""
        body = "Texto aleatório com v) no meio de frase normal"
        lines = body.splitlines()
        self.assertFalse(_has_roman_items(lines))


# ─── Fix 2: Vara 4.0 com pedido inline (insalubridade + periculosidade) ─────

class TestVara40PedidoInline(unittest.TestCase):
    """Varas 4.0 não têm 'Pedido:' explícito — fallback busca seções DO
    ADICIONAL DE INSALUBRIDADE/PERICULOSIDADE na petição inicial."""

    def _ata_ajude_40_sem_pedido(self) -> str:
        return """
ATA DE AUDIÊNCIA

Unidade Responsável: AJUDE 4.0 - Posto Avançado JUIZ JOÃO SILVA - Cajamar
Nova Data: 26 de março de 2026
Horário: 14:40

Trata-se de perícia em modalidade telepresencial via google meet.
Link: https://meet.google.com/abc-defg-hij
"""

    def test_detecta_ajude_40(self):
        text = self._ata_ajude_40_sem_pedido()
        meta = extract_vara_4_0(text)
        self.assertTrue(meta['is_vara_4_0'])
        self.assertEqual(meta['unidade'], 'AJUDE 4.0')
        self.assertTrue(meta['telepresencial'])
        self.assertIn('meet.google.com', meta['meet_link'])

    def test_upgrade_pedido_parcial_para_insalubridade_e_periculosidade(self):
        """Se extração normal só pegou 'Periculosidade' mas petição tem
        DO ADICIONAL DE INSALUBRIDADE + DO ADICIONAL DE PERICULOSIDADE,
        deve fazer upgrade para 'Insalubridade e Periculosidade'."""
        text = self._ata_ajude_40_sem_pedido() + """

PETIÇÃO INICIAL

DO ADICIONAL DE INSALUBRIDADE

O reclamante laborava exposto a agentes insalubres...

DO ADICIONAL DE PERICULOSIDADE

O reclamante também tinha contato com inflamáveis em tanques...
"""
        result = {'Pedido (Ata de Audiência)': 'Periculosidade'}
        merge_vara_4_0_into_result(result, text)
        self.assertEqual(
            result['Pedido (Ata de Audiência)'],
            'Insalubridade e Periculosidade',
            'Deveria upgrade de "Periculosidade" parcial para "Insalubridade e Periculosidade"'
        )

    def test_pedido_ja_completo_nao_regressao(self):
        """Se pedido já tem ambos agentes, não deve sobrescrever."""
        text = self._ata_ajude_40_sem_pedido() + """
DO ADICIONAL DE INSALUBRIDADE
texto
DO ADICIONAL DE PERICULOSIDADE
texto
"""
        result = {'Pedido (Ata de Audiência)': 'Insalubridade e Periculosidade'}
        merge_vara_4_0_into_result(result, text)
        self.assertEqual(
            result['Pedido (Ata de Audiência)'],
            'Insalubridade e Periculosidade'
        )

    def test_conformidade_com_pedido_de_sinal(self):
        """Sinal alternativo: 'conformidade com pedido de insalubridade'."""
        text = self._ata_ajude_40_sem_pedido() + """
O laudo deverá ser elaborado em conformidade com pedido de insalubridade
e também em conformidade com pedido de periculosidade da inicial.
"""
        result = {'Pedido (Ata de Audiência)': ''}
        merge_vara_4_0_into_result(result, text)
        self.assertEqual(
            result['Pedido (Ata de Audiência)'],
            'Insalubridade e Periculosidade'
        )


# ─── Fix 3: OCR quebrado em "admitid a" / "admitid o" ────────────────────────

class TestOcrAdmitido(unittest.TestCase):
    """PDF→TXT via OCR às vezes quebra 'admitida' em 'admitid a'.
    Regex precisa tolerar whitespace entre prefixo e vogal final."""

    def test_admitida_com_espaco(self):
        text = "O reclamante foi admitid a em 15/03/2020 pela empresa."
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '15/03/2020',
                         'Regex deveria tolerar espaço em "admitid a"')

    def test_admitido_com_espaco(self):
        text = "O autor foi admitid o em 10/08/2019 como operador."
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '10/08/2019')

    def test_admitida_sem_espaco_ainda_funciona(self):
        """Forma canônica 'admitida' continua funcionando (não-regressão)."""
        text = "A reclamante foi admitida em 01/01/2018 na empresa X."
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '01/01/2018')

    def test_admitida_extenso_com_espaco(self):
        text = "O reclamante foi admitid o em 20 de janeiro de 2021 como técnico."
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '20/01/2021')


if __name__ == '__main__':
    unittest.main(verbosity=2)
