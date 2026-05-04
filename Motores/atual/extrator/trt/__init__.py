"""TRT-specific extractors package."""
from .registry import TRTRegistry
from . import trt2       # Auto-registers TRT2Extractor
from . import trt_stubs  # Auto-registers TRT1, TRT3-TRT24 stubs
