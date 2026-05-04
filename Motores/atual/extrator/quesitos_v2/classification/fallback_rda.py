"""Strategy fallback: signer desconhecido + cover tem advogado do reclamante → reclamada.

Heurística baseada na observação de que o cover PJe sempre lista o advogado do
reclamante, mas pode omitir reclamadas adicionais (ex: "TOP SERVICE E OUTROS (5)").
Se um signer não bate com ninguém conhecido, provavelmente é advogado de uma
reclamada extra não listada no cover.
"""
from typing import Optional

from ..pje.models import PJeDocument
from .strategy import ClassificationContext, ClassificationMatch
from .opener_patterns import _guess_reclamada_nome


class FallbackRdaClassifier:
    name = 'fallback-rda'

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> Optional[ClassificationMatch]:
        # Só aplica se: (a) há signer, (b) cover tem advogado do reclamante
        if not doc.signer or not context.cover.advogados_reclamante:
            return None

        return ClassificationMatch(
            party='reclamada',
            parte_nome=_guess_reclamada_nome(doc.text, context),
            confidence=0.60,
            strategy_name=self.name,
            rule_name='unknown-signer-assume-rda',
        )
