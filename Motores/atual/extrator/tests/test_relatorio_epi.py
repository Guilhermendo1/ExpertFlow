"""Testes do módulo relatorio_epi.

Cobre:
  - Normalização de nomes de agentes
  - Matching descrição → palavras-chave
  - Cálculo de períodos cobertos vs descobertos
  - Detecção de agentes não cobertos pela matriz
  - Parse de string de agentes ('A | B | C')
"""
import unittest
from datetime import date

from extrator.relatorio_epi.correlacao_epi import (
    normalize_agent_name, get_epi_requirements, list_supported_agents,
    list_uncovered_agents, match_entrega_to_requirement, parse_agentes_string,
)
from extrator.relatorio_epi.analise_temporal import (
    Periodo, parse_date, calcular_intervalos_descobertos,
    construir_coberturas, analisar_cobertura_agente,
)


class TestNormalizacaoAgentes(unittest.TestCase):

    def test_ruido_variantes(self):
        for s in ['Ruído', 'RUIDO', 'ruido', 'Ruidos']:
            self.assertEqual(normalize_agent_name(s), 'ruido', f'falhou para {s!r}')

    def test_quimico_variantes(self):
        for s in ['Químico', 'agentes químicos', 'AGENTE QUIMICO']:
            self.assertEqual(normalize_agent_name(s), 'quimico')

    def test_biologico(self):
        self.assertEqual(normalize_agent_name('Biológico'), 'biologico')
        self.assertEqual(normalize_agent_name('Agente Biologico'), 'biologico')

    def test_inflamavel_singular(self):
        self.assertEqual(normalize_agent_name('Inflamável'), 'inflamaveis')
        self.assertEqual(normalize_agent_name('Inflamáveis'), 'inflamaveis')

    def test_energia_eletrica(self):
        self.assertEqual(normalize_agent_name('Energia Elétrica'), 'energia_eletrica')

    def test_agente_desconhecido(self):
        # Deve fallback para slug, não vazio
        key = normalize_agent_name('Vibração')
        self.assertTrue(key)
        self.assertNotIn(key, list_supported_agents())


class TestRequirements(unittest.TestCase):

    def test_ruido_tem_protetor_auricular(self):
        req = get_epi_requirements('Ruído')
        self.assertIsNotNone(req)
        self.assertEqual(req['agente'], 'Ruído')
        tipos = [e['tipo'] for e in req['epis_requeridos']]
        self.assertIn('Protetor Auricular', tipos)

    def test_quimico_tem_3_epis(self):
        req = get_epi_requirements('Químico')
        self.assertEqual(len(req['epis_requeridos']), 3)

    def test_agente_desconhecido_retorna_none(self):
        self.assertIsNone(get_epi_requirements('Magnetismo'))

    def test_uncovered_agents(self):
        agentes = ['Ruído', 'Calor', 'Vibrações', 'Frio']
        uncovered = list_uncovered_agents(agentes)
        self.assertIn('Vibrações', uncovered)
        self.assertIn('Frio', uncovered)
        self.assertNotIn('Ruído', uncovered)


class TestMatching(unittest.TestCase):

    def test_protetor_auricular_match(self):
        req = get_epi_requirements('Ruído')['epis_requeridos'][0]
        self.assertTrue(match_entrega_to_requirement('Protetor Auricular', req))
        self.assertTrue(match_entrega_to_requirement('PROTETOR AURICULAR Plug', req))
        self.assertTrue(match_entrega_to_requirement('Plug auditivo', req))
        self.assertFalse(match_entrega_to_requirement('Calçado de Segurança', req))

    def test_luva_quimica_match(self):
        req = get_epi_requirements('Químico')['epis_requeridos'][0]  # luva
        self.assertTrue(match_entrega_to_requirement('Luva nitrílica', req))
        self.assertTrue(match_entrega_to_requirement('Luva PVC verde', req))
        self.assertFalse(match_entrega_to_requirement('Capacete', req))


class TestParsePartes(unittest.TestCase):

    def test_parse_pipe(self):
        r = parse_agentes_string('Ruído | Calor | Químico')
        self.assertEqual(r, ['Ruído', 'Calor', 'Químico'])

    def test_parse_lista(self):
        r = parse_agentes_string(['Ruído', 'Calor'])
        self.assertEqual(r, ['Ruído', 'Calor'])

    def test_parse_unico(self):
        self.assertEqual(parse_agentes_string('Ruído'), ['Ruído'])

    def test_parse_vazio(self):
        self.assertEqual(parse_agentes_string(''), [])
        self.assertEqual(parse_agentes_string(None), [])


class TestPeriodo(unittest.TestCase):

    def test_dias(self):
        p = Periodo(date(2024, 1, 1), date(2024, 1, 31))
        self.assertEqual(p.dias, 30)

    def test_overlap(self):
        a = Periodo(date(2024, 1, 1), date(2024, 6, 30))
        b = Periodo(date(2024, 4, 1), date(2024, 12, 31))
        ov = a.overlap(b)
        self.assertEqual(ov.inicio, date(2024, 4, 1))
        self.assertEqual(ov.fim, date(2024, 6, 30))

    def test_overlap_disjuntos(self):
        a = Periodo(date(2024, 1, 1), date(2024, 6, 30))
        b = Periodo(date(2024, 8, 1), date(2024, 12, 31))
        self.assertIsNone(a.overlap(b))


class TestCalculoCobertura(unittest.TestCase):

    def test_sem_entregas_periodo_inteiro_descoberto(self):
        periodo = Periodo(date(2022, 1, 1), date(2024, 1, 1))
        descobertos = calcular_intervalos_descobertos(periodo, [])
        self.assertEqual(len(descobertos), 1)
        self.assertEqual(descobertos[0], periodo)

    def test_uma_entrega_cobre_periodo_interno(self):
        periodo = Periodo(date(2022, 1, 1), date(2024, 1, 1))
        # entrega em 2023-01-01, validade 180 dias → cobre 2023-01-01 → 2023-06-30
        entregas = [{'data_entrega': '2023-01-01',
                     'descricao': 'Protetor Auricular',
                     'ca': '36817', 'quantidade': 1}]
        coberturas = construir_coberturas(entregas, validade_dias=180)
        descobertos = calcular_intervalos_descobertos(periodo, coberturas)
        # Descobertos: ANTES (1/1/2022 → 31/12/2022) e DEPOIS (1/7/2023 → 1/1/2024)
        self.assertEqual(len(descobertos), 2)


class TestCoberturaIntegrada(unittest.TestCase):

    def test_caso_real_processo_1001424(self):
        """Caso conhecido: protetor auricular entregue 1x ao longo do contrato."""
        periodo = Periodo(date(2022, 11, 6), date(2026, 4, 25))
        entregas = [{
            'data_entrega': '2023-11-06',
            'descricao': 'Protetor Auricular',
            'ca': '36817', 'quantidade': 1,
        }]
        cob = analisar_cobertura_agente('Ruído', entregas, periodo)
        self.assertIsNotNone(cob)
        self.assertEqual(cob.agente, 'Ruído')
        # Deve detectar gap antes da 1ª entrega + gap após validade
        self.assertGreaterEqual(len(cob.intervalos_descobertos), 1)
        # Cobertura < 50% claramente
        self.assertLess(cob.pct_cobertura, 50)

    def test_agente_nao_correlacionado_retorna_none(self):
        periodo = Periodo(date(2022, 1, 1), date(2024, 1, 1))
        cob = analisar_cobertura_agente('Magnetismo Cosmico', [], periodo)
        self.assertIsNone(cob)


# ─── Catálogo + enriquecimento ──────────────────────────────────────────────

class TestCatalogoConsulta(unittest.TestCase):
    """Lógica de consulta/parse do catálogo (sem hit em Supabase real)."""

    def test_parse_iso_date(self):
        from datetime import date
        from extrator.relatorio_epi.catalogo_consulta import _parse_iso_date
        self.assertEqual(_parse_iso_date('2025-08-18'), date(2025, 8, 18))
        self.assertEqual(_parse_iso_date('18/08/2025'), date(2025, 8, 18))
        self.assertIsNone(_parse_iso_date(''))
        self.assertIsNone(_parse_iso_date(None))
        self.assertIsNone(_parse_iso_date('None'))

    def test_is_empty_helper(self):
        from extrator.relatorio_epi.catalogo_consulta import _is_empty
        self.assertTrue(_is_empty(None))
        self.assertTrue(_is_empty(''))
        self.assertTrue(_is_empty('None'))
        self.assertTrue(_is_empty('null'))
        self.assertFalse(_is_empty('Protetor Auricular'))
        self.assertFalse(_is_empty('0'))


# ─── Persistência Supabase (sem hit real) ──────────────────────────────────

class TestPersistencia(unittest.TestCase):
    """Garantir que save_relatorio é resiliente a falhas de Supabase."""

    def test_save_relatorio_falha_gracefully_sem_supabase(self):
        """Quando Supabase está fora ou tabela não existe, retorna None
        sem propagar exception."""
        from unittest.mock import patch
        from extrator.relatorio_epi.supabase_persistence import save_relatorio

        relatorio_minimo = {
            'meta': {'versao_matriz': '1.0'},
            'processo': {
                'numero': '1234567-89.2024.5.02.0001',
                'reclamante': 'Teste',
                'cargo': 'Auxiliar',
                'admissao': '2020-01-01',
                'demissao': '',
                'contrato_vigente': True,
                'insalubridade': ['Ruído'],
                'periculosidade': [],
            },
            'periodo_exposto': {'inicio': '2020-01-01', 'fim': '2026-04-29',
                                 'dias': 2310},
            'entregas': [],
            'enriched_cas': {},
            'cas_vencidos': [],
            'coberturas_por_agente': [],
            'agentes_nao_correlacionados': [],
            'alertas': [],
        }

        # Simular Supabase falhando
        def _fail_post(*a, **kw):
            raise Exception('PGRST205: relatorios_epi does not exist')

        with patch('database.supabase_client._post', side_effect=_fail_post):
            result = save_relatorio(relatorio_minimo, duration_ms=1000)
            self.assertIsNone(result)  # falhou gracefully

    def test_list_relatorios_vazio_quando_supabase_falha(self):
        """list_relatorios retorna [] quando consulta falha."""
        from unittest.mock import patch
        from extrator.relatorio_epi.supabase_persistence import list_relatorios

        def _fail_get(*a, **kw):
            raise Exception('connection refused')

        with patch('database.supabase_client._get', side_effect=_fail_get):
            result = list_relatorios(limit=10)
            self.assertEqual(result, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
