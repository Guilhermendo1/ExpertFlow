"""Consulta da matriz Agente → EPI requerido.

Carrega data/epi_correlacao.json e expõe funções utilitárias:
  - get_epi_requerements(agente_text) → dict com EPIs requeridos
  - normalize_agent_name(text) → key canônica ('Ruído' → 'ruido')
  - match_entrega_to_requirement(entrega, requirement) → bool
  - list_uncovered_agents(agentes_extraidos) → lista de agentes
    presentes no processo que NÃO estão na matriz (para alerta de expansão)

Princípio: a matriz é fonte de verdade técnica (NR-15/16/6 + fabricantes).
Validades são CONSERVADORAS — perito sempre tem a palavra final.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

DATA_PATH = Path(__file__).parent / 'data' / 'epi_correlacao.json'


def _strip_accents(s: str) -> str:
    """Remove acentos para normalização (Ruído → Ruido)."""
    nfkd = unicodedata.normalize('NFKD', s or '')
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def _load_data() -> dict:
    """Carrega o JSON da matriz (cached)."""
    return json.loads(DATA_PATH.read_text(encoding='utf-8'))


def normalize_agent_name(text: str) -> str:
    """Normaliza nome de agente para key da matriz.

    Examples:
        'Ruído'                    → 'ruido'
        'RUIDO'                    → 'ruido'
        'agentes químicos'         → 'quimico'
        'Agente Biológico'         → 'biologico'
        'Energia Elétrica'         → 'energia_eletrica'
        'Inflamáveis'              → 'inflamaveis'
        'Inflamável'               → 'inflamaveis'
    """
    if not text:
        return ''
    s = _strip_accents(text.lower().strip())

    # Mapeamentos comuns (heurísticas tolerantes)
    if 'ruido' in s or 'ruidos' in s:
        return 'ruido'
    if 'calor' in s or 'termico' in s:
        return 'calor'
    if 'quimic' in s:
        return 'quimico'
    if 'biolog' in s or 'agente bio' in s:
        return 'biologico'
    if 'inflama' in s or 'combust' in s:
        return 'inflamaveis'
    if 'energia eletr' in s or 'eletricidade' in s or 'sep' in s:
        return 'energia_eletrica'

    # Fallback: usar a string sanitizada como key
    return re.sub(r'[^a-z0-9]+', '_', s).strip('_')


def get_epi_requirements(agente_text: str) -> Optional[dict]:
    """Retorna requisitos de EPI para um agente.

    Args:
        agente_text: nome livre do agente (ex: 'Ruído', 'agentes químicos')

    Returns:
        dict com {agente, nr, epis_requeridos, ...} ou None se agente
        não está na matriz (significa que precisa expansão).
    """
    key = normalize_agent_name(agente_text)
    data = _load_data()
    return data.get(key)


def list_supported_agents() -> list[str]:
    """Lista agentes atualmente cobertos pela matriz."""
    data = _load_data()
    return [k for k in data.keys() if not k.startswith('_')]


def list_uncovered_agents(agentes_extraidos: list[str]) -> list[str]:
    """Identifica agentes presentes no processo que NÃO têm correlação.

    Útil para alertar o perito que aquele agente não tem matriz definida
    (precisa expansão futura ou avaliação manual).

    Args:
        agentes_extraidos: lista de agentes detectados pelo extrator
                           (ex: ['Ruído', 'Calor', 'Vibrações'])

    Returns:
        Lista de agentes não cobertos (preserva texto original).
    """
    if not agentes_extraidos:
        return []
    data = _load_data()
    supported_keys = {k for k in data.keys() if not k.startswith('_')}
    uncovered = []
    for ag in agentes_extraidos:
        if not ag or not ag.strip():
            continue
        key = normalize_agent_name(ag)
        if key not in supported_keys:
            uncovered.append(ag.strip())
    return uncovered


def match_entrega_to_requirement(
    entrega_descricao: str,
    epi_requirement: dict,
) -> bool:
    """Verifica se uma entrega de EPI atende um requisito específico.

    Faz matching case-insensitive contra `palavras_chave_descricao` do
    requirement.

    Args:
        entrega_descricao: descrição livre da entrega (ex: 'Protetor Auricular')
        epi_requirement: dict do tipo {tipo, palavras_chave_descricao, ...}

    Returns:
        True se a descrição da entrega bate com pelo menos 1 palavra-chave.
    """
    if not entrega_descricao or not epi_requirement:
        return False
    desc = _strip_accents(entrega_descricao.lower())
    palavras = epi_requirement.get('palavras_chave_descricao', [])
    for kw in palavras:
        if _strip_accents(kw.lower()) in desc:
            return True
    return False


def parse_agentes_string(agentes_str) -> list[str]:
    """Parse do campo 'Insalubridade' ou 'Periculosidade' do extrator.

    Suporta formatos:
      'Ruído | Calor | Químico'         → ['Ruído', 'Calor', 'Químico']
      'Ruído; Calor; Químico'           → idem
      ['Ruído', 'Calor']                → idem (já lista)
      'Ruído'                            → ['Ruído']
      ''                                 → []
    """
    if not agentes_str:
        return []
    if isinstance(agentes_str, list):
        return [str(a).strip() for a in agentes_str if str(a).strip()]
    s = str(agentes_str)
    # Tentar | primeiro (formato canônico do extrator), depois ;, depois ,
    for sep in [' | ', '|', ';', ',']:
        if sep in s:
            return [p.strip() for p in s.split(sep) if p.strip()]
    return [s.strip()] if s.strip() else []


# ─── Funções de inspeção (para debug / tests) ────────────────────────────────

def describe_matrix() -> str:
    """Retorna resumo textual da matriz atual."""
    data = _load_data()
    meta = data.get('_meta', {})
    lines = [
        f"Matriz de Correlação Agente → EPI (v{meta.get('versao','?')})",
        f"Data: {meta.get('data_criacao','?')}",
        f"Agentes cobertos: {len(list_supported_agents())}",
        '',
    ]
    for key in list_supported_agents():
        item = data[key]
        epis = item.get('epis_requeridos', [])
        nr = item.get('nr', '?')
        tipo = item.get('tipo', '?')
        lines.append(f"  {item['agente']:25s} [{tipo:14s}] {nr:25s}  {len(epis)} EPI(s)")
    return '\n'.join(lines)


if __name__ == '__main__':
    # Smoke test
    print(describe_matrix())
    print()
    print('=== Teste: agentes não cobertos ===')
    test_agentes = ['Ruído', 'Calor', 'Vibrações', 'Frio', 'Químico']
    uncovered = list_uncovered_agents(test_agentes)
    print(f'Input: {test_agentes}')
    print(f'Não cobertos: {uncovered}')
    print()
    print('=== Teste: requirements de Ruído ===')
    req = get_epi_requirements('Ruído')
    if req:
        print(f"  Agente: {req['agente']}")
        print(f"  NR: {req['nr']}")
        for epi in req['epis_requeridos']:
            print(f"  - {epi['tipo']} (validade default: {epi['validade_default_dias']} dias)")
