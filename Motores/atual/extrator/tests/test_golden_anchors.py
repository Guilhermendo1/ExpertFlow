"""Teste E2E de regressão com golden hash de processos âncora.

Roda o pipeline completo (process_file) em 5 processos representativos e
compara o HASH SHA-256 de campos estruturais com o baseline salvo em
golden_anchors.json.

Diferente dos testes unitários sintéticos, este exercita TODO o pipeline
integrado — detecta regressões que testes de regex isolado não pegariam.

Os hashes são do FINGERPRINT (campos estruturais não-sensíveis):
  - Vara, TRT, Cargo, Datas, Pedido, Agentes, Cidade, Alertas
  - Contadores de quesitos/campos_faltando (não o texto)

Não commita dados privados: apenas hashes e metadata pública.

Executar:
  cd Motores/atual && python3 -m unittest extrator.tests.test_golden_anchors

Se um teste falhar:
  1. Analise se a mudança é intencional (melhoria real) ou regressão
  2. Para aceitar: regenerar golden com `python3 -m extrator.tests.test_golden_anchors --update`
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

# Campos estruturais que formam o fingerprint (sincronizado com generate script)
STRUCTURAL_FIELDS = [
    'Vara', 'Região TRT', 'Cargo',
    'Data de Admissão', 'Data de Demissão', 'Contrato Vigente',
    'Pedido (Ata de Audiência)', 'Insalubridade', 'Periculosidade',
    'Cidade', 'Data da Audiência de Instrução',
    'alertas_validacao',
]

GOLDEN_PATH = Path(__file__).parent / 'golden_anchors.json'


def _compute_fingerprint(result: dict) -> str:
    """Gera SHA-256 curto dos campos estruturais do resultado."""
    fp_data = {k: result.get(k, '') for k in STRUCTURAL_FIELDS}
    fp_data['_campos_faltando_count'] = len(result.get('campos_faltando', []))
    fp_data['_quesitos_reclamante_len'] = len(result.get('Quesitos Reclamante', '') or '')
    fp_data['_quesitos_reclamada_len'] = len(result.get('Quesitos Reclamada', '') or '')
    # Normalize lists into strings
    if isinstance(fp_data.get('Insalubridade'), list):
        fp_data['Insalubridade'] = '|'.join(fp_data['Insalubridade'])
    if isinstance(fp_data.get('alertas_validacao'), list):
        fp_data['alertas_validacao'] = '|'.join(fp_data['alertas_validacao'])
    fingerprint = json.dumps(fp_data, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(fingerprint.encode('utf-8')).hexdigest()[:16]


def _require_dataset():
    """Pula testes se o dataset completo não estiver disponível (CI isolado)."""
    txt_dir = Path(__file__).parent.parent / 'Dados' / 'txt'
    if not txt_dir.exists() or not any(txt_dir.glob('*.txt')):
        raise unittest.SkipTest(
            f'Dataset ausente em {txt_dir}. '
            f'Estes testes requerem Dados/txt/ populado (gitignored).'
        )


class TestGoldenAnchors(unittest.TestCase):
    """Cada âncora corresponde a um perfil distinto:
       - TRT15 + contrato vigente (tribunal diferente + estado vigente)
       - 89ª Vara tradicional (OCR médio, demissão via contestação)
       - AJUDE 4.0 (vara virtual telepresencial)
       - 1º Núcleo de Justiça 4.0 (outra vara 4.0)
       - Vara com quesitos bem preenchidos (cobertura de quesitos_v2)
    """

    @classmethod
    def setUpClass(cls):
        _require_dataset()
        if not GOLDEN_PATH.exists():
            raise unittest.SkipTest(f'Golden manifest ausente: {GOLDEN_PATH}')
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding='utf-8'))

        # cwd deve ser Motores/atual/extrator para process_file encontrar Dados/
        target_cwd = Path(__file__).parent.parent
        cls.original_cwd = os.getcwd()
        os.chdir(target_cwd)
        # Ensure import path
        parent = target_cwd.parent
        if str(parent) not in sys.path:
            sys.path.insert(0, str(parent))

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.original_cwd)

    def _check_anchor(self, arq: str):
        """Executa process_file e compara hash com golden."""
        from extrator.extract_final import process_file
        result = process_file(arq, perito_name='')
        self.assertIsNotNone(result, f'process_file retornou None para {arq}')
        actual_hash = _compute_fingerprint(result)
        expected_hash = self.golden[arq]['hash']
        self.assertEqual(
            actual_hash, expected_hash,
            f'\n\nGolden hash mismatch para {arq}\n'
            f'  esperado: {expected_hash}\n'
            f'  obtido:   {actual_hash}\n'
            f'  metadata golden: {self.golden[arq]}\n\n'
            f'Se a mudança é intencional, regenere o golden com:\n'
            f'  python3 -m extrator.tests.test_golden_anchors --update\n'
        )

    def test_anchor_trt15(self):
        self._check_anchor('Processo_0010471-24.2025.5.15.0045')

    def test_anchor_89a_vara(self):
        self._check_anchor('Processo_1000023-34.2024.5.02.0089')

    def test_anchor_ajude_4_0(self):
        self._check_anchor('Processo_1000051-23.2026.5.02.0221-1')

    def test_anchor_nucleo_4_0(self):
        self._check_anchor('Processo_1000112-49.2024.5.02.0221')

    def test_anchor_quesitos_completos(self):
        self._check_anchor('Processo_1000042-95.2025.5.02.0221')


def _update_golden():
    """Regenera o golden_anchors.json com os hashes atuais (aceita mudanças)."""
    _require_dataset()
    target_cwd = Path(__file__).parent.parent
    os.chdir(target_cwd)
    parent = target_cwd.parent
    if str(parent) not in sys.path:
        sys.path.insert(0, str(parent))

    from extrator.extract_final import process_file

    golden = json.loads(GOLDEN_PATH.read_text())
    for arq in list(golden.keys()):
        result = process_file(arq, perito_name='')
        new_hash = _compute_fingerprint(result)
        old_hash = golden[arq]['hash']
        golden[arq]['hash'] = new_hash
        golden[arq]['vara'] = (result.get('Vara') or '')[:30]
        golden[arq]['trt'] = result.get('Região TRT', '')
        golden[arq]['dem'] = result.get('Data de Demissão', '') or (
            '(vigente)' if result.get('Contrato Vigente') else ''
        )
        golden[arq]['campos_faltando'] = len(result.get('campos_faltando', []))
        status = '=' if new_hash == old_hash else f'{old_hash} → {new_hash}'
        print(f'  {arq}: {status}')

    GOLDEN_PATH.write_text(json.dumps(golden, indent=2, ensure_ascii=False))
    print(f'\nAtualizado {GOLDEN_PATH}')


if __name__ == '__main__':
    if '--update' in sys.argv:
        _update_golden()
    else:
        unittest.main(verbosity=2)
