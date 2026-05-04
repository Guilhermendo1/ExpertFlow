"""Rules para headers de bloco de quesitos.

Um bloco é uma seção dentro de um documento que agrupa quesitos relacionados.
Exemplos: "QUESITOS INSALUBRIDADE", "SOBRE PERICULOSIDADE", "COM RELAÇÃO AO LOCAL".
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class BlockHeaderRule:
    name: str
    pattern: re.Pattern

    @classmethod
    def make(cls, name: str, pattern: str) -> 'BlockHeaderRule':
        # Sempre exige início de linha (anchored) e é MULTILINE
        return cls(name, re.compile(pattern, re.IGNORECASE | re.MULTILINE))


# Cada rule é uma linha de header COMPLETA (anchored com ^ e $ implícitos)
_RULES = [
    # QUESITOS TÉCNICOS – ADICIONAL DE INSALUBRIDADE, etc
    ('quesitos-plus-tail',  r'^\s*QUESITOS?\s+(?:T[ÉE]CNICOS?|DA|DE|DO|PARA\s+(?:A\s+)?(?:APURA[ÇC][ÃA]O|PER[IÍ]CIA)|AO\s+PER|À\s+PER)?\s*[A-ZÁÉÍÓÚ\s\-–º°/]*\s*$'),
    # COM RELAÇÃO AO LOCAL (DE TRABALHO)
    ('com-relacao-local',   r'^\s*COM\s+RELA[ÇC][ÃA]O\s+AO\s+LOCAL[A-ZÁÉÍÓÚ\s]*\s*$'),
    # SOBRE (ALEGADA) INSALUBRIDADE/PERICULOSIDADE
    ('sobre-alegada',       r'^\s*SOBRE\s+(?:ALEGAD[AO]\s+)?(?:INSALUBRIDADE|PERICULOSIDADE)[A-ZÁÉÍÓÚ\s\-–]*\s*$'),
    # APRESENTAÇÃO DE QUESITOS (e seu tail)
    ('apresentacao-quesitos', r'^\s*APRESENTA[ÇC][ÃA]O\s+DE\s+QUESITOS[A-ZÁÉÍÓÚ\s\-–]*\s*$'),
    # "Quesitos" sozinho (case-sensitive do header)
    ('quesitos-solo',       r'^\s*Quesitos?\s*$'),
    # Header solto: INSALUBRIDADE ou PERICULOSIDADE
    ('insalubridade-solo',  r'^\s*INSALUBRIDADE\s*$'),
    ('periculosidade-solo', r'^\s*PERICULOSIDADE\s*$'),
]


BLOCK_HEADER_RULES: list[BlockHeaderRule] = [
    BlockHeaderRule.make(name, pat) for name, pat in _RULES
]


def any_block_header_match(line: str) -> bool:
    """Testa se uma linha bate em algum header rule."""
    return any(rule.pattern.match(line) for rule in BLOCK_HEADER_RULES)
