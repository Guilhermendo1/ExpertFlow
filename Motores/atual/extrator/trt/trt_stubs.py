"""TRT1-TRT24 extractor stubs.

Each TRT gets a registered stub so the system knows explicitly
which TRTs it has seen vs which are truly unknown. Stubs inherit
100% from BaseExtractor (same as TRT2).

As real TRT-specific patterns are discovered (via trt_profiler or
manual analysis), override methods in the specific class.
"""

import sys
import os


from extrator.base_extractor import BaseExtractor
from extrator.trt.registry import TRTRegistry

# ── TRT names for reference ──
_TRT_NAMES = {
    1: "Rio de Janeiro",
    2: "São Paulo (Capital)",
    3: "Minas Gerais",
    4: "Rio Grande do Sul",
    5: "Bahia",
    6: "Pernambuco",
    7: "Ceará",
    8: "Pará e Amapá",
    9: "Paraná",
    10: "Distrito Federal e Tocantins",
    11: "Amazonas e Roraima",
    12: "Santa Catarina",
    13: "Paraíba",
    14: "Rondônia e Acre",
    15: "Campinas (Interior SP)",
    16: "Maranhão",
    17: "Espírito Santo",
    18: "Goiás",
    19: "Alagoas",
    20: "Sergipe",
    21: "Rio Grande do Norte",
    22: "Piauí",
    23: "Mato Grosso",
    24: "Mato Grosso do Sul",
}


def _create_trt_class(number: int):
    """Dynamically create and register a TRT extractor class."""
    trt_code = f"TRT{number}"
    name = _TRT_NAMES.get(number, f"Região {number}")

    cls = type(
        f"TRT{number}Extractor",
        (BaseExtractor,),
        {
            "TRT_CODE": trt_code,
            "__doc__": f"Extractor for {trt_code} — {name}. "
                       f"Currently uses base patterns. "
                       f"Override methods as TRT-specific patterns are identified.",
        },
    )

    TRTRegistry.register(trt_code, cls)
    return cls


# Register all TRTs (skip TRT2 which has its own module)
for _n in range(1, 25):
    if _n != 2:
        _create_trt_class(_n)
