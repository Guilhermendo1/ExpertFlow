"""Strategy: match por rules declarativos no opener da petição.

Aplica as OPENER_RULES (rules/opener_rules.py) contra os primeiros 5000 chars
do documento e soma as confidences por parte. A parte com maior score vence.
"""
from typing import Optional

from ..pje.models import PJeDocument
from ..rules import OPENER_RULES, PartyRule
from .strategy import ClassificationContext, ClassificationMatch


_HEAD_SIZE = 5000


class OpenerPatternClassifier:
    name = 'opener-pattern'

    def classify(
        self,
        doc: PJeDocument,
        context: ClassificationContext,
    ) -> Optional[ClassificationMatch]:
        if not doc.text:
            return None

        head = doc.text[:_HEAD_SIZE]
        rte_matches: list[PartyRule] = []
        rda_matches: list[PartyRule] = []

        for rule in OPENER_RULES:
            if rule.pattern.search(head):
                if rule.party == 'reclamante':
                    rte_matches.append(rule)
                elif rule.party == 'reclamada':
                    rda_matches.append(rule)

        rte_score = sum(r.confidence for r in rte_matches)
        rda_score = sum(r.confidence for r in rda_matches)

        if rte_score == 0 and rda_score == 0:
            return None

        if rda_score > rte_score:
            parte_nome = _guess_reclamada_nome(doc.text, context)
            best_rule = max(rda_matches, key=lambda r: r.confidence)
            return ClassificationMatch(
                party='reclamada',
                parte_nome=parte_nome,
                confidence=min(0.90, best_rule.confidence),
                strategy_name=self.name,
                rule_name=best_rule.name,
            )
        if rte_score > rda_score:
            best_rule = max(rte_matches, key=lambda r: r.confidence)
            return ClassificationMatch(
                party='reclamante',
                parte_nome=context.cover.nome_reclamante,
                confidence=min(0.90, best_rule.confidence),
                strategy_name=self.name,
                rule_name=best_rule.name,
            )

        return None  # tied → deixa próxima strategy tentar


_COMPANY_SUFFIXES = {'LTDA', 'EIRELI', 'EPP', 'ME', 'S/A', 'SA', 'S.A', 'S.A.'}


def _guess_reclamada_nome(text: str, context: ClassificationContext) -> str:
    """Tenta adivinhar qual reclamada específica assinou o doc olhando nomes no texto."""
    if not context.cover.reclamadas:
        return ''
    text_upper = text[:3000].upper()
    for rda in context.cover.reclamadas:
        # Tokens significativos do nome (ignora LTDA, S/A, etc.)
        tokens = [
            t for t in rda.nome.upper().split()
            if len(t) > 3 and t not in _COMPANY_SUFFIXES
        ]
        if tokens and any(t in text_upper for t in tokens[:2]):
            return rda.nome
    return ''
