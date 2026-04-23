"""Deduplicação per-bloco.

Items idênticos em blocos DIFERENTES são preservados (ex: mesma pergunta sobre
calibração aparecendo em PERICULOSIDADE e em INSALUBRIDADE). Items idênticos
no MESMO bloco são removidos.
"""
from ..text.matching import normalize_for_match
from .models import Quesito


_KEY_LENGTH = 120  # chars para chave de dedup (suficiente para distinguir items similares)


def dedup_per_block(items: list[Quesito]) -> list[Quesito]:
    """Remove duplicatas dentro do mesmo bloco_idx."""
    seen_per_block: dict[int, set[str]] = {}
    out: list[Quesito] = []
    for q in items:
        block_seen = seen_per_block.setdefault(q.bloco_idx, set())
        key = normalize_for_match(q.texto)[:_KEY_LENGTH]
        if key not in block_seen:
            block_seen.add(key)
            out.append(q)
    return out
