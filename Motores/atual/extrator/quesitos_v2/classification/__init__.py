"""Camada de classificação: strategies em cascata.

Cada strategy tenta classificar um documento retornando ClassificationMatch ou None.
A cascade aplica as strategies em ordem até obter um match com confidence >= threshold.
"""
from .strategy import ClassificationMatch, ClassificationContext, Classifier
from .cascade import build_default_cascade, ClassifierCascade

__all__ = [
    'ClassificationMatch', 'ClassificationContext', 'Classifier',
    'ClassifierCascade', 'build_default_cascade',
]
