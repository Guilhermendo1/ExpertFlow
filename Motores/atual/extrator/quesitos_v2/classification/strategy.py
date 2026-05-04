"""Protocol e tipos para strategies de classificação."""
from dataclasses import dataclass
from typing import Optional, Protocol

from ..pje.models import PJeDocument, PJeCover
from ..rules.opener_rules import Party


@dataclass
class ClassificationContext:
    """Contexto passado para strategies (cover com partes conhecidas)."""
    cover: PJeCover


@dataclass
class ClassificationMatch:
    """Resultado de uma classificação bem-sucedida."""
    party: Party
    parte_nome: str             # nome do reclamante OU empresa específica
    confidence: float           # 0.0-1.0
    strategy_name: str          # debug: qual strategy disparou
    rule_name: str = ''         # debug: qual rule (se aplicável)


class Classifier(Protocol):
    """Interface que toda strategy de classificação deve implementar."""
    name: str

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> Optional[ClassificationMatch]:
        """Tenta classificar um documento. Retorna None se não conseguir."""
        ...
