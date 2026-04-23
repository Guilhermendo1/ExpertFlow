"""Similaridade semântica para validação nos testes (3-tier match).

Cascata:
  1. Match exato (após normalize)
  2. Levenshtein ratio > 0.85
  3. Cosine similarity (sentence-transformers local) > 0.90

O modelo é carregado lazy. Se sentence-transformers não estiver instalado,
retorna apenas Levenshtein.
"""
from difflib import SequenceMatcher
from typing import Optional

from .text.matching import normalize_for_match


_MODEL = None  # lazy load


def _get_model():
    global _MODEL
    if _MODEL is None:
        try:
            from sentence_transformers import SentenceTransformer
            _MODEL = SentenceTransformer('paraphrase-multilingual-MiniLM-L12-v2')
        except ImportError:
            _MODEL = False
    return _MODEL if _MODEL is not False else None


def levenshtein_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def semantic_match(extracted: str, golden: str, lev_threshold: float = 0.85,
                   sem_threshold: float = 0.90) -> bool:
    """3-tier match: exato → Levenshtein → cosine semântico.

    Retorna True se qualquer um dos níveis bate.
    """
    if not extracted or not golden:
        return False

    # 1. Match exato (normalized)
    if normalize_for_match(extracted) == normalize_for_match(golden):
        return True

    # 2. Levenshtein
    lev = levenshtein_ratio(normalize_for_match(extracted), normalize_for_match(golden))
    if lev >= lev_threshold:
        return True

    # 3. Cosine semântico (se sentence-transformers disponível)
    model = _get_model()
    if model:
        import numpy as np
        emb = model.encode([extracted, golden])
        cos = float(np.dot(emb[0], emb[1]) / (np.linalg.norm(emb[0]) * np.linalg.norm(emb[1])))
        if cos >= sem_threshold:
            return True

    return False
