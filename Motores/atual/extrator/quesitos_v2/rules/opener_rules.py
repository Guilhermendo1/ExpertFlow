"""Rules declarativos para detecção de parte via opener da petição.

Cada rule é uma tupla (nome, regex, parte, confidence).
Adicionar padrão = 1 linha nova. Nome serve para debug.
"""
import re
from dataclasses import dataclass
from typing import Literal


Party = Literal['reclamante', 'reclamada', 'juizo']


@dataclass(frozen=True)
class PartyRule:
    name: str                 # debug/log: qual rule disparou
    pattern: re.Pattern       # regex compilado
    party: Party
    confidence: float

    @classmethod
    def make(cls, name: str, pattern: str, party: Party, confidence: float) -> 'PartyRule':
        return cls(name, re.compile(pattern, re.IGNORECASE), party, confidence)


# Rules RECLAMADA (empresa apresentando petição)
_RDA = [
    ('que-lhe-move',        r'que\s+lhe\s+(?:move|promove)',                              0.95),
    ('que-lhe-movida',      r'que\s+lhe\s+(?:é\s+)?(?:movida|promovida)',                 0.95),
    ('que-nome-move',       r'que\s+(?:o[\s\(]|a[\s\(]).*\s+move(?:\s+também)?\s+contra', 0.90),
    ('bastante-procurador', r'por\s+seu(?:s)?\s+advogad[oa]s?\s+e\s+(?:bastante|procurador)', 0.95),
    ('advs-procurador',     r'por\s+seus?\s+advogad[oa]s?\s+e\s+procurador',              0.95),
    ('ajuntada-quesitos',   r'requer(?:em)?\s+(?:a\s+)?ajuntada\s+d[oa]s?\s+quesit',      0.90),
    ('contestacao-defesa',  r'em\s+sede\s+de\s+(?:contesta[çc][ãa]o|defesa)',             0.90),
    ('reclamada-requer',    r'reclamad[ao]\s+requer',                                     0.85),
    ('numbered-reclamada',  r'\(\d+ª?\s+reclamad[ao]\)',                                  0.98),
    ('SA-nos-autos',        r'S/?A[.,\s]+(?:nos|por\s+seu)\s',                            0.80),
    ('LTDA-nos-autos',      r'LTDA[\.,\s]+(?:nos|por\s+seu|j[aá]\s+devidamente)\s',       0.80),
    ('EIRELI-nos-autos',    r'EIRELI[\.,\s]+(?:nos|por\s+seu)\s',                         0.80),
]

# Rules RECLAMANTE
_RTE = [
    ('qualificado-reclamacao-epigrafe', r'qualificad[oa]\s+na\s+(?:reclama[çc][ãa]o|presente|inicial)\s+trabalhista\s+em\s+ep[ií]grafe', 0.95),
    ('promove-em-face',      r'que\s+promove\s+em\s+face\s+d',                            0.95),
    ('reclamante-qualificado', r'reclamante[\s,]+j[aá]\s+qualificad',                     0.90),
    ('condicao-reclamante',  r'na\s+condi[çc][ãa]o\s+de\s+(?:reclamante|autor)\s+',       0.90),
    ('autor-presente-acao',  r'autor(?:a)?\s+(?:da|na)\s+presente\s+a[çc][ãa]o',          0.90),
]


OPENER_RULES: list[PartyRule] = (
    [PartyRule.make(name, pat, 'reclamada', conf) for name, pat, conf in _RDA] +
    [PartyRule.make(name, pat, 'reclamante', conf) for name, pat, conf in _RTE]
)
