"""Modelos PJe: representação de documentos, capa e partes.

Separado dos modelos de quesitos (quesitos/models.py) para respeitar SRP:
- pje.models: tudo que PJe dá (id, signer, tipo, text)
- quesitos.models: Quesito, Block, ExtractionResult (domínio)
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass
class PJeReclamada:
    """Reclamada no processo com seus advogados."""
    nome: str
    advogados: list[str] = field(default_factory=list)


@dataclass
class PJeCover:
    """Capa do processo PJe com partes identificadas."""
    nome_reclamante: str = ''
    advogados_reclamante: list[str] = field(default_factory=list)
    reclamadas: list[PJeReclamada] = field(default_factory=list)


@dataclass
class PJeDocument:
    """Um documento do sumário PJe (metadata + texto opcional).

    Os campos `text`, `signer` e `position` são preenchidos pelo segmenter,
    não pelo sumario_parser.
    """
    id: str                              # 8-char hex (ex: "d1a0951")
    tipo: str                            # "Apresentação de Quesitos", "Petição", etc
    descricao: str                       # ex: "Quesitos Insalubridade_RARLY..."
    juntada_date: Optional[date] = None
    # Campos populados pelo segmenter:
    signer: str = ''
    text: str = ''
    position: tuple[int, int] = (0, 0)
