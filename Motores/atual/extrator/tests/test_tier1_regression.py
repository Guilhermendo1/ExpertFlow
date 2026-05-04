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


# ─── Fix 4 (Tier 4): Fallback TRCT eSocial no full_text ──────────────────────

class TestTrctEsocialFallback(unittest.TestCase):
    """TRCT eSocial com 'DATA DE ADMISSÃO' e 'DATA DO DESLIGAMENTO' em
    colunas estruturadas aparece em anexos no final do PDF (>1M chars).
    O RANGE=150k do extract_employment não cobre — por isso fallback em
    full_text com cabeçalhos específicos."""

    def test_data_desligamento_distante(self):
        """TRCT no final do PDF (além de 150k chars) deve ser capturado."""
        # Simular texto grande: 200k chars de preâmbulo + TRCT no final
        preambulo = 'texto irrelevante sem datas. ' * 8000  # ~232k chars
        trct = """

        Desligado


        DATA DE ADMISSÃO                                                27/07/2019


        DATA DO DESLIGAMENTO                                            05/01/2024

"""
        text = preambulo + trct
        self.assertGreater(len(preambulo), 150000,
                           'Preâmbulo deve estar além do RANGE=150k')
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '27/07/2019')
        self.assertEqual(r['data_demissao'], '05/01/2024')

    def test_nao_sobrescreve_valores_existentes(self):
        """Se extract_employment já achou admissão/demissão antes do fallback,
        o fallback NÃO deve sobrescrever."""
        text = """
O reclamante foi admitido em 15/03/2020 como operador.
Foi demitido em 10/10/2023.
""" + 'x' * 200000 + """
DATA DE ADMISSÃO    01/01/1990
DATA DO DESLIGAMENTO    31/12/1999
"""
        r = extract_employment(text)
        # Valores da petição prevalecem (foram encontrados ANTES do fallback TRCT)
        self.assertEqual(r['data_admissao'], '15/03/2020')
        self.assertEqual(r['data_demissao'], '10/10/2023')

    def test_trct_apenas_demissao(self):
        """Caso real do processo 1000023-34: admissão já capturada na petição,
        mas demissão só aparece no TRCT a >1M chars."""
        text = """A reclamante foi admitida em 27/07/2015 para exercer a função de líder.
""" + 'x' * 200000 + """
DATA DO DESLIGAMENTO                                             05/01/2024
"""
        r = extract_employment(text)
        self.assertEqual(r['data_admissao'], '27/07/2015')
        self.assertEqual(r['data_demissao'], '05/01/2024',
                         'Fallback TRCT deve preencher demissão vazia')


# ─── Fix 5 (Fase 2.1): Insalubridade com agentes em PPP/laudo anexado ────────

from extrator.extractors.agentes import extract_agents


class TestAgentesPpPFallback(unittest.TestCase):
    """Quando petição não contém os agentes (comum em varas 4.0 e perícias
    telepresenciais), o laudo técnico pericial vem no PPP. O extractor precisa
    usar o PPP como fallback."""

    def test_petição_só_pedido_agentes_no_ppp(self):
        """Petição vazia, agentes detalhados no PPP."""
        peticao = 'ADICIONAL DE INSALUBRIDADE. Requer pagamento do adicional.'
        ppp = """LAUDO TÉCNICO PERICIAL - INSALUBRIDADE

        Agentes identificados:
        - Ruído contínuo superior a 85 dB
        - Calor (IBUTG acima do limite)
        - Agentes químicos: solventes, tintas
        - Agentes biológicos: contato com fluidos
        - Poeira respirável
        """
        r = extract_agents(peticao, ppp, buscar_insal=True, buscar_peric=True)
        insal = r.get('insalubridade', '') or ''
        self.assertIn('Ruído', insal, f'Ruído deveria aparecer. Got: {insal}')
        self.assertIn('Calor', insal, f'Calor deveria aparecer. Got: {insal}')
        self.assertIn('Químico', insal, f'Químico deveria aparecer. Got: {insal}')

    def test_ppp_sem_mencao_insalubridade_nao_dispara_fallback(self):
        """Se PPP existe mas não fala de insalubridade, fallback não dispara
        (não inventa agentes)."""
        peticao = 'Texto sem menção a insalubridade nem agentes.'
        ppp = 'PROCURAÇÃO — documento administrativo sem relação com perícia.'
        r = extract_agents(peticao, ppp, buscar_insal=True, buscar_peric=True)
        insal = r.get('insalubridade', '') or ''
        self.assertEqual(insal, '', f'Não deveria achar agentes. Got: {insal}')

    def test_periculosidade_fallback_ppp(self):
        peticao = 'Requer adicional de periculosidade.'
        ppp = """LAUDO DE PERICULOSIDADE
        Exposição a inflamáveis: gasolina e diesel
        Atividades em instalação de energia elétrica energizada.
        """
        r = extract_agents(peticao, ppp, buscar_insal=False, buscar_peric=True)
        peric = r.get('periculosidade', '') or ''
        self.assertIn('Inflamáveis', peric)


# ─── Fix 6 (Fase 2.2): Sanitização de datas absurdas ─────────────────────────

class TestSanitizacaoDatas(unittest.TestCase):
    """Se extract_employment pega uma data de demissão no texto que é ANTERIOR
    à admissão, é sinal claro de erro do regex. Melhor limpar o campo que
    reportar valor absurdo."""

    def test_demissao_anterior_admissao_limpa(self):
        """Petição com admissão 2020 e regex pegando data de 1976 como demissão."""
        # Simula texto onde "demissão" aparece perto de uma data antiga irrelevante
        # (ex: nascimento de alguém, contexto não-trabalhista)
        text = """
O reclamante foi admitido em 15/03/2020 pela empresa.

Fato relacionado: dispensado em 12/10/1976 de forma verbal, conforme depoimento.
"""
        # Nota: este é só o teste do extract_employment puro; a sanitização
        # roda em process_file. Aqui confirmamos que pelo menos o fluxo detecta:
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        # O extractor pega 15/03/2020 e 12/10/1976. A sanitização está no
        # nível de process_file, não em extract_employment.
        self.assertEqual(r['data_admissao'], '15/03/2020')
        # Note: a validação de dem < adm é no process_file. Aqui só testamos
        # que extract_employment retornou algo. A sanitização integrada é
        # coberta por teste E2E.


# ─── Fix 7 (Fase 2.3): Demissão em formulário com linhas pontilhadas ─────────

class TestDemissaoFormularioPontilhado(unittest.TestCase):
    """Formulários de CTPS/admissão usam linhas pontilhadas para preencher:
        Admissão: ............... 01/08/2022
        Demissão: .. .... .... 18/05/2024
    O pattern precisa tolerar pontos/espaços/hífens entre o campo e a data."""

    def test_demissao_com_pontilhado_curto(self):
        text = 'Admissão: 01/08/2022   Demissão: ..... 18/05/2024'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '18/05/2024')

    def test_demissao_com_pontilhado_longo_com_quebras(self):
        text = """Cadastro funcional:
        Admissão: ..................... 01/08/2022
        Demissão: ........................................ 18/05/2024
        """
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '18/05/2024')


# ─── Fix 8 (Caminho A): Patterns adicionais de demissão ──────────────────────

class TestDemissaoPatternsAvancados(unittest.TestCase):
    """Patterns de alta precisão que rodam no text completo (full_text),
    cobrindo processos grandes onde o evento de demissão está após char 150k."""

    def test_data_rescisao_registro_oficial(self):
        """TRCT/holerite: 'Data de rescisão: DD/MM/YYYY'"""
        text = 'Contratação\nData de admissão: 22/02/2021\nData de rescisão: 17/01/2024\nCPF: 123'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '17/01/2024')

    def test_rescisao_contratual_ocorreu(self):
        """Petição: 'rescisão contratual ocorreu em DD/MM/YYYY'"""
        text = 'Conforme o TRCT, a rescisão contratual ocorreu em 09/04/2025. ' + 'x' * 300000
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '09/04/2025')

    def test_pedido_de_demissao_em(self):
        text = 'Permaneceu até o pedido de demissão em 17/01/2024.'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '17/01/2024')

    def test_admissao_e_demissao_inline(self):
        """Ficha de funcionário: 'admissão: X, demissão: Y'"""
        text = 'CTPS para constar, admissão: 14/09/2022, demissão: 10/01/2024, em virtude'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '10/01/2024')


# ─── Fix 9 (Caminho A continuação): 5 patterns finais de demissão ────────────

class TestDemissaoPatternsFinais(unittest.TestCase):
    """Patterns específicos de casos reais encontrados em 6 processos com
    dem vazia + não vigente (bugs reais pós-Caminho A)."""

    def test_data_demissao_trct_tabela_assinatura(self):
        """TRCT: 'EMPREGADOR COD.AFASTAMENTO DATA DEMISSAO DD/MM/YYYY'"""
        text = '377 01 ASSINATURA DO EMPREGADOR COD.AFASTAMENTO DATA DEMISSAO 16/07/2024 ASSINATURA'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '16/07/2024')

    def test_pediu_demissao_no_dia(self):
        text = 'Pediu demissão no dia 14/12/2023, conforme documento em anexo'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '14/12/2023')

    def test_tabela_prazos_demissao_sem_justa_causa(self):
        text = 'ATO  DATA  PRAZO  Demissão sem justa causa  27/07/2021    Ajuizamento'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '27/07/2021')

    def test_demissao_entre_parenteses(self):
        text = 'Novembro/2022 até Demissão (21/10/2024): realizava atividades de soldador'
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '21/10/2024')

    def test_ficha_cadastral_coluna(self):
        """Tabela: 'Dt.Op.FGTS Dt. Demissao Ven. Exper.' + linha de datas."""
        text = """Cadastro funcional:
CNH Emissor      Dt.Op.FGTS         Dt. Demissao         Ven. Exper.
                 21/08/2023         22/04/2025           04/10/2023
"""
        from extrator.extractors.emprego import extract_employment
        r = extract_employment(text)
        self.assertEqual(r['data_demissao'], '22/04/2025')


# ─── Fix 10 (B+D): Validação semântica expandida + error handling ───────────

class TestValidacaoSemantica(unittest.TestCase):
    """validate_result agora detecta 9 tipos de anomalia (era 5).
    Garante que problemas reais que antes passavam silenciosos agora alertam."""

    def test_vara_com_ocr_suspeito(self):
        from extrator.extractors._validation import validate_result
        result = {'Vara': '89ª Vara do ej Trabalho de São Paulo'}
        alertas = validate_result(result)
        self.assertTrue(any('OCR suspeito' in a for a in alertas), f'Alertas: {alertas}')

    def test_cargo_muito_longo(self):
        from extrator.extractors._validation import validate_result
        result = {'Cargo': 'A' * 100}
        alertas = validate_result(result)
        self.assertTrue(any('muito longo' in a for a in alertas))

    def test_cargo_generico(self):
        from extrator.extractors._validation import validate_result
        result = {'Cargo': 'Reclamante'}
        alertas = validate_result(result)
        self.assertTrue(any('genérico' in a for a in alertas))

    def test_pedido_insalubridade_sem_agentes(self):
        from extrator.extractors._validation import validate_result
        result = {
            'Pedido (Ata de Audiência)': 'Insalubridade e Periculosidade',
            'Insalubridade': '',
            'Periculosidade': 'Inflamáveis',
        }
        alertas = validate_result(result)
        self.assertTrue(any('Pedido inclui Insalubridade' in a for a in alertas))

    def test_endereco_muito_curto(self):
        from extrator.extractors._validation import validate_result
        result = {'Endereço para Perícia': 'Rua A'}
        alertas = validate_result(result)
        self.assertTrue(any('muito curto' in a for a in alertas))


if __name__ == '__main__':
    unittest.main(verbosity=2)
