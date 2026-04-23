"""ClassifierCascade: tenta strategies em ordem até obter match >= threshold.

Ordem padrão (da mais confiável para menos):
  1. SignerMatchClassifier (0.99)
  2. OpenerPatternClassifier (0.75-0.90)
  3. HeaderLabelClassifier (0.70)
  4. FallbackRdaClassifier (0.60)

Se nenhum dispara, retorna ClassificationMatch vazio (unmatched).
"""
from typing import Optional

from ..pje.models import PJeDocument
from .strategy import ClassificationContext, ClassificationMatch, Classifier
from .signer_match import SignerMatchClassifier
from .opener_patterns import OpenerPatternClassifier
from .header_label import HeaderLabelClassifier
from .fallback_rda import FallbackRdaClassifier


_UNMATCHED = ClassificationMatch(
    party='', parte_nome='', confidence=0.0,
    strategy_name='unmatched', rule_name='',
)


class ClassifierCascade:
    """Cascade de strategies. Cada strategy é tentada na ordem."""

    def __init__(self, strategies: list[Classifier], min_confidence: float = 0.6):
        self.strategies = strategies
        self.min_confidence = min_confidence

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> ClassificationMatch:
        for strategy in self.strategies:
            match = strategy.classify(doc, context)
            if match and match.confidence >= self.min_confidence:
                return match
        return _UNMATCHED


def build_default_cascade() -> ClassifierCascade:
    """Constrói a cascade padrão: signer → opener → header → fallback-rda."""
    return ClassifierCascade([
        SignerMatchClassifier(),
        OpenerPatternClassifier(),
        HeaderLabelClassifier(),
        FallbackRdaClassifier(),
    ])
