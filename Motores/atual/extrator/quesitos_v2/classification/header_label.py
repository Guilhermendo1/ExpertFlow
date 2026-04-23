"""Strategy: match por header explícito "DA RECLAMADA" / "DO JUÍZO"."""
import re
from typing import Optional

from ..pje.models import PJeDocument
from .strategy import ClassificationContext, ClassificationMatch


_RDA_HEADER = re.compile(r'\b(?:DA|DO)\s+RECLAMAD[AO]\b', re.IGNORECASE)
_JUIZO_HEADER = re.compile(r'\bDO\s+JU[IÍ]Z[OA]?\b', re.IGNORECASE)
_HEAD_SIZE = 2000


class HeaderLabelClassifier:
    name = 'header-label'

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> Optional[ClassificationMatch]:
        if not doc.text:
            return None
        head = doc.text[:_HEAD_SIZE]
        if _RDA_HEADER.search(head):
            return ClassificationMatch(
                party='reclamada',
                parte_nome='',  # não sabemos qual reclamada específica
                confidence=0.70,
                strategy_name=self.name,
                rule_name='DA/DO RECLAMADA',
            )
        if _JUIZO_HEADER.search(head):
            return ClassificationMatch(
                party='juizo',
                parte_nome='',
                confidence=0.70,
                strategy_name=self.name,
                rule_name='DO JUIZO',
            )
        return None
