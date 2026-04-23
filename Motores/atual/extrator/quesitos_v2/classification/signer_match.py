"""Strategy: match por nome do advogado signer contra cover PJe.

Mais alta confiança (0.99) — se o signer bate com um advogado do reclamante
ou de uma reclamada específica, a classificação é determinística.
"""
from typing import Optional

from ..pje.models import PJeDocument
from ..text.matching import tokens_match
from .strategy import ClassificationContext, ClassificationMatch


class SignerMatchClassifier:
    name = 'signer-match'

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> Optional[ClassificationMatch]:
        if not doc.signer:
            return None

        # Match contra advogados do reclamante
        for adv in context.cover.advogados_reclamante:
            if tokens_match(doc.signer, adv):
                return ClassificationMatch(
                    party='reclamante',
                    parte_nome=context.cover.nome_reclamante,
                    confidence=0.99,
                    strategy_name=self.name,
                    rule_name=f'rte:{adv}',
                )

        # Match contra advogados de cada reclamada específica
        for rda in context.cover.reclamadas:
            for adv in rda.advogados:
                if tokens_match(doc.signer, adv):
                    return ClassificationMatch(
                        party='reclamada',
                        parte_nome=rda.nome,
                        confidence=0.99,
                        strategy_name=self.name,
                        rule_name=f'rda:{adv}',
                    )

        return None
