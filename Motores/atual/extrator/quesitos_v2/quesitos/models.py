"""Modelos de domínio: Quesito, Block, RawItem, ExtractionResult."""
from dataclasses import dataclass, field
from typing import Literal


Party = Literal['reclamante', 'reclamada', 'juizo']


@dataclass
class RawItem:
    """Item intermediário extraído pelo parser (antes de virar Quesito)."""
    numero: str
    texto: str
    sub_items: list[str] = field(default_factory=list)


@dataclass
class Block:
    """Um bloco de quesitos dentro de um documento (header + items)."""
    header: str
    items: list[RawItem] = field(default_factory=list)


@dataclass
class Quesito:
    """Um quesito pericial classificado."""
    numero: str                          # "1", "01", "1)", etc
    texto: str                           # texto limpo
    parte: Party                         # reclamante / reclamada / juizo
    parte_nome: str = ''                 # nome do reclamante OU empresa
    bloco_header: str = ''
    bloco_idx: int = 0
    sub_items: list[str] = field(default_factory=list)

    @classmethod
    def from_raw(
        cls,
        raw: RawItem,
        block_header: str,
        bloco_idx: int,
        parte: Party,
        parte_nome: str,
    ) -> 'Quesito':
        return cls(
            numero=raw.numero,
            texto=raw.texto,
            parte=parte,
            parte_nome=parte_nome,
            bloco_header=block_header,
            bloco_idx=bloco_idx,
            sub_items=list(raw.sub_items),
        )


@dataclass
class ExtractionResult:
    """Resultado agregado por parte."""
    reclamante: list[Quesito] = field(default_factory=list)
    reclamada: list[Quesito] = field(default_factory=list)
    juizo: list[Quesito] = field(default_factory=list)
    unmatched: list[Quesito] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.reclamante) + len(self.reclamada) + len(self.juizo)

    def add(self, quesito: Quesito) -> None:
        """Adiciona quesito à lista da parte certa."""
        target = {
            'reclamante': self.reclamante,
            'reclamada': self.reclamada,
            'juizo': self.juizo,
            '': self.unmatched,
        }.get(quesito.parte, self.unmatched)
        target.append(quesito)
