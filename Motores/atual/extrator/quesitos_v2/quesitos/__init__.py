"""Camada de domínio: modelos e lógica de quesitos."""
from .models import Quesito, Block, RawItem, ExtractionResult
from .block_detector import split_into_blocks, find_headers
from .item_extractor import extract_items
from .dedup import dedup_per_block

__all__ = [
    'Quesito', 'Block', 'RawItem', 'ExtractionResult',
    'split_into_blocks', 'find_headers', 'extract_items', 'dedup_per_block',
]
