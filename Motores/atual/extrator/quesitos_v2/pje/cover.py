"""Parse da capa PJe para identificar partes e advogados.

Formato:
    RECLAMANTE: NOME
    ADVOGADO: NOME
    RECLAMADO: EMPRESA1
    ADVOGADO: NOME
    RECLAMADO: EMPRESA2
    ADVOGADO: NOME
    PERITO: NOME
"""
import re
from typing import Optional

from .models import PJeCover, PJeReclamada


_PARTY_LINE = re.compile(
    r'^(RECLAMANTE|RECLAMADO|RECLAMADA|ADVOGADO|PERITO)\s*:\s*(.+)$',
    re.IGNORECASE,
)

_COVER_LENGTH = 5000  # chars iniciais onde a capa PJe costuma estar


def parse_cover(full_text: str) -> PJeCover:
    """Extrai cover do PJe: nome_reclamante, advogados_rte, reclamadas+advs."""
    if not full_text:
        return PJeCover()

    cover_text = full_text[:_COVER_LENGTH]
    cover = PJeCover()

    current_party: Optional[str] = None
    current_reclamada: Optional[PJeReclamada] = None

    for line in cover_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _PARTY_LINE.match(stripped)
        if not m:
            continue

        role = m.group(1).upper()
        nome = m.group(2).strip()

        if role == 'RECLAMANTE':
            if not cover.nome_reclamante:
                cover.nome_reclamante = nome
            current_party = 'reclamante'
            current_reclamada = None
        elif role in ('RECLAMADO', 'RECLAMADA'):
            current_reclamada = PJeReclamada(nome=nome)
            cover.reclamadas.append(current_reclamada)
            current_party = 'reclamada'
        elif role == 'ADVOGADO':
            if current_party == 'reclamante':
                cover.advogados_reclamante.append(nome)
            elif current_party == 'reclamada' and current_reclamada is not None:
                current_reclamada.advogados.append(nome)
        elif role == 'PERITO':
            current_party = None
            current_reclamada = None

    return cover
