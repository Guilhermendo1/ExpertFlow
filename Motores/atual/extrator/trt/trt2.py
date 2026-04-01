"""TRT2 (São Paulo) specific extractor.

Currently inherits all logic from BaseExtractor, which contains
the TRT2 patterns from extract_final.py.

Override specific methods as TRT2-specific patterns are identified
and differ from the base implementation.
"""
import sys
import os

# Ensure parent directory is in path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from base_extractor import BaseExtractor
from trt.registry import TRTRegistry


class TRT2Extractor(BaseExtractor):
    """Extractor for TRT2 - Tribunal Regional do Trabalho da 2ª Região (São Paulo).

    This is the default/base extractor since all current logic in extract_final.py
    was developed for TRT2 processes.
    """

    TRT_CODE = "TRT2"

    # All extraction methods inherited from BaseExtractor
    # Override specific methods here as TRT2-specific patterns are identified


# Auto-register when module is imported
TRTRegistry.register("TRT2", TRT2Extractor)
