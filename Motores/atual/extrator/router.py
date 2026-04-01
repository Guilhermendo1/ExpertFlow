"""
Router — Decision engine for the modular extraction pipeline.

Deterministic routing (no LLM):
  1. Parses TRT code from process number (CNJ format)
  2. Checks Supabase for existing process -> NEW or UPDATE
  3. Selects TRT-specific extractor from registry
"""

import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Literal

# ---------------------------------------------------------------------------
# Imports from sibling packages
# ---------------------------------------------------------------------------
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from trt.registry import TRTRegistry

logger = logging.getLogger(__name__)

# CNJ pattern: NNNNNNN-DD.AAAA.J.RR.OOOO
_CNJ_RE = re.compile(
    r"^\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}$"
)


# =========================================================================
# Data classes
# =========================================================================

@dataclass
class RoutingDecision:
    """Immutable result of the routing step."""
    mode: Literal["new", "update"]
    trt_code: str                           # e.g. "TRT2", "TRT15"
    extractor_class: type                   # TRT-specific extractor class
    existing_id: Optional[str] = None       # Supabase UUID when mode='update'
    existing_data: Optional[dict] = None    # Current DB record when mode='update'


# =========================================================================
# Router
# =========================================================================

class Router:
    """Deterministic routing engine. No LLM needed.

    1. Checks Supabase for existing process -> NEW or UPDATE
    2. Selects TRT-specific extractor from registry
    """

    def __init__(self, use_supabase: bool = True):
        """
        Args:
            use_supabase: If False, always routes as 'new' (useful for testing
                          or when Supabase is unavailable).
        """
        self.use_supabase = use_supabase
        self._db = None

        if self.use_supabase:
            try:
                # Try multiple import paths
                _db_dir = str(Path(__file__).resolve().parent.parent / "database")
                if _db_dir not in sys.path:
                    sys.path.insert(0, _db_dir)
                import supabase_client as db
                self._db = db
                logger.info("Router: Supabase client loaded successfully.")
            except Exception as exc:
                logger.warning(
                    "Router: Could not load Supabase client (%s). "
                    "Falling back to 'new' mode for all processes.", exc
                )
                self.use_supabase = False

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def route(self, capa_result) -> RoutingDecision:
        """Route based on a CapaResult (or any object with .numero_processo).

        Args:
            capa_result: Object that exposes ``numero_processo`` as attribute
                         or dict key.

        Returns:
            RoutingDecision with mode, trt_code, extractor_class, and
            optionally existing_id / existing_data.
        """
        numero = self._extract_numero(capa_result)
        if not numero:
            raise ValueError(
                "capa_result must provide 'numero_processo' "
                "(as attribute or dict key)."
            )

        # 1. Parse TRT code from the process number
        trt_code = self.parse_trt_from_number(numero)
        logger.info("Router: Parsed TRT code '%s' from '%s'.", trt_code, numero)

        # 2. Ensure TRT extractors are loaded
        if not TRTRegistry.list_registered():
            try:
                from trt import trt2  # noqa: F401 — triggers auto-registration
            except ImportError:
                pass

        # 3. Lookup extractor class
        if not TRTRegistry.is_registered(trt_code):
            # Fallback to TRT2 with warning
            from trt.trt2 import TRT2Extractor
            extractor_class = TRT2Extractor
            logger.warning("%s não possui extrator específico. Usando TRT2 (genérico).", trt_code)
            print(f"  ⚠ {trt_code} sem extrator próprio — usando TRT2 genérico")
        else:
            extractor_class = TRTRegistry.get(trt_code)
        logger.info(
            "Router: Selected extractor '%s' for %s.",
            extractor_class.__name__, trt_code
        )

        # 3. Check Supabase for existing record
        mode = "new"
        existing_id = None
        existing_data = None

        if self.use_supabase:
            try:
                existing_id = self._db.get_processo_id(numero)
                if existing_id:
                    mode = "update"
                    existing_data = self._db.get_processo(numero)
                    logger.info(
                        "Router: Process '%s' found in Supabase (id=%s). Mode=UPDATE.",
                        numero, existing_id
                    )
                else:
                    logger.info(
                        "Router: Process '%s' not found in Supabase. Mode=NEW.",
                        numero
                    )
            except Exception as exc:
                logger.warning(
                    "Router: Supabase query failed for '%s' (%s). "
                    "Defaulting to mode=NEW.", numero, exc
                )

        # 4. Build decision
        decision = RoutingDecision(
            mode=mode,
            trt_code=trt_code,
            extractor_class=extractor_class,
            existing_id=existing_id,
            existing_data=existing_data,
        )
        logger.info("Router: Decision -> %s", decision)
        return decision

    # -----------------------------------------------------------------
    # TRT parsing
    # -----------------------------------------------------------------

    @staticmethod
    def parse_trt_from_number(numero_processo: str) -> str:
        """Extract TRT code from CNJ process number format.

        Format: NNNNNNN-DD.AAAA.J.RR.OOOO
        RR = positions 19-20 (regional code).

        Returns:
            String like "TRT2", "TRT15".
        """
        clean = numero_processo.strip()

        # Validate CNJ format
        if not _CNJ_RE.match(clean):
            raise ValueError(
                f"Invalid CNJ process number format: '{clean}'. "
                f"Expected NNNNNNN-DD.AAAA.J.RR.OOOO"
            )

        # Split by dots: ['NNNNNNN-DD', 'AAAA', 'J', 'RR', 'OOOO']
        parts = clean.replace("-", ".").split(".")
        # parts = ['NNNNNNN', 'DD', 'AAAA', 'J', 'RR', 'OOOO']
        rr = parts[4]
        trt_code = f"TRT{int(rr)}"
        return trt_code

    # -----------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------

    @staticmethod
    def _extract_numero(capa_result) -> Optional[str]:
        """Get numero_processo from attribute or dict key."""
        if hasattr(capa_result, "numero_processo"):
            return capa_result.numero_processo
        if isinstance(capa_result, dict):
            return capa_result.get("numero_processo")
        return None


# =========================================================================
# Standalone test
# =========================================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(name)s | %(message)s")

    # -- Test 1: TRT parsing --
    test_cases = [
        ("1001234-56.2024.5.02.0001", "TRT2"),
        ("0000123-45.2023.5.15.0042", "TRT15"),
        ("0001000-00.2025.5.01.0010", "TRT1"),
        ("9999999-99.2020.5.09.0100", "TRT9"),
    ]

    print("=" * 50)
    print("Test 1: parse_trt_from_number")
    print("=" * 50)
    all_passed = True
    for numero, expected in test_cases:
        result = Router.parse_trt_from_number(numero)
        status = "PASS" if result == expected else "FAIL"
        if status == "FAIL":
            all_passed = False
        print(f"  {status}: '{numero}' -> {result} (expected {expected})")

    # Invalid format
    try:
        Router.parse_trt_from_number("12345")
        print("  FAIL: Should have raised ValueError for invalid format")
        all_passed = False
    except ValueError:
        print("  PASS: Correctly rejected invalid format '12345'")

    # -- Test 2: Router with use_supabase=False --
    print()
    print("=" * 50)
    print("Test 2: Route with use_supabase=False")
    print("=" * 50)

    # Register a dummy extractor so the registry has something
    class _DummyTRT2Extractor:
        pass

    class _DummyTRT15Extractor:
        pass

    TRTRegistry.register("TRT2", _DummyTRT2Extractor)
    TRTRegistry.register("TRT15", _DummyTRT15Extractor)

    router = Router(use_supabase=False)

    capa_dict = {"numero_processo": "1001234-56.2024.5.02.0001"}
    decision = router.route(capa_dict)
    assert decision.mode == "new", f"Expected 'new', got '{decision.mode}'"
    assert decision.trt_code == "TRT2"
    assert decision.extractor_class is _DummyTRT2Extractor
    assert decision.existing_id is None
    print(f"  PASS: Dict input -> {decision}")

    @dataclass
    class FakeCapaResult:
        numero_processo: str = "0000123-45.2023.5.15.0042"

    decision2 = router.route(FakeCapaResult())
    assert decision2.mode == "new"
    assert decision2.trt_code == "TRT15"
    assert decision2.extractor_class is _DummyTRT15Extractor
    print(f"  PASS: Object input -> {decision2}")

    print()
    if all_passed:
        print("All tests PASSED.")
    else:
        print("Some tests FAILED.")
