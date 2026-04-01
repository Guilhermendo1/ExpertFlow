"""Registry that maps TRT codes to extractor classes."""


class TRTRegistry:
    """Maps TRT region codes to their specific extractor classes.

    Usage:
        TRTRegistry.register("TRT2", TRT2Extractor)
        extractor_class = TRTRegistry.get("TRT2")
    """

    _registry: dict = {}
    _default_trt: str = "TRT2"

    @classmethod
    def register(cls, trt_code: str, extractor_class):
        """Register a TRT extractor class."""
        cls._registry[trt_code] = extractor_class

    @classmethod
    def get(cls, trt_code: str):
        """Get extractor class for a TRT code. Falls back to default."""
        return cls._registry.get(trt_code, cls._registry.get(cls._default_trt))

    @classmethod
    def list_registered(cls) -> list:
        """List all registered TRT codes."""
        return list(cls._registry.keys())

    @classmethod
    def is_registered(cls, trt_code: str) -> bool:
        return trt_code in cls._registry
