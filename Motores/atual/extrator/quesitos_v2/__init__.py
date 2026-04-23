"""Quesitos Extractor v3 (mantém nome de pacote v2 por compatibilidade).

Refactor arquitetural:
- Rules-based patterns (rules/) em vez de regex monstros
- Strategy pattern para classificação (classification/)
- Separação PJe (parsing) vs Quesitos (domínio)
- Pipeline enxuto delegando para camadas

Uso:
    from quesitos_v2 import extract_quesitos
    result = extract_quesitos(pdf_text)
    # result.reclamante, result.reclamada, result.juizo: list[Quesito]
"""
from .pipeline import extract_quesitos
from .quesitos import Quesito, Block, RawItem, ExtractionResult
from .pje import PJeCover, PJeDocument, PJeReclamada

# Alias de compat: Reclamada → PJeReclamada (o baseline usava 'Reclamada')
Reclamada = PJeReclamada
Document = PJeDocument

__all__ = [
    'extract_quesitos',
    'Quesito', 'Block', 'RawItem', 'ExtractionResult',
    'PJeCover', 'PJeDocument', 'PJeReclamada',
    'Reclamada', 'Document',  # compat aliases
]
