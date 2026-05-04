"""Rules-based patterns. Cada regra é um dado nomeado, testável isoladamente.

Adicionar novo padrão = adicionar uma linha na lista correspondente.
"""
from .opener_rules import OPENER_RULES, PartyRule
from .block_headers import BLOCK_HEADER_RULES
from .end_markers import END_MARKER_RULES
from .noise import NOISE_RULES, ANSWERED_RULES

__all__ = [
    'PartyRule',
    'OPENER_RULES', 'BLOCK_HEADER_RULES', 'END_MARKER_RULES',
    'NOISE_RULES', 'ANSWERED_RULES',
]
