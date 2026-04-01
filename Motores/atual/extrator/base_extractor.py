"""
BaseExtractor — Abstract base class for TRT-specific extraction.

Uses the Facade/Adapter pattern: wraps extract_final.process_file() behind
a clean OOP interface so TRT-specific subclasses can override hooks without
touching the 2400-line monolith.

Design:
  - Template Method: process() defines the overall extraction flow.
  - Lazy import: extract_final is imported on first use, keeping module
    load cheap and avoiding circular imports.
  - ExtractionResult: structured dataclass that downstream consumers
    (create_supabase.py, create_excel.py) can rely on.

Usage:
    class TRT2Extractor(BaseExtractor):
        TRT_CODE = "TRT2"
        def get_ata_patterns(self): ...

    ext = TRT2Extractor()
    result = ext.process("Processo_12345", "Dr. Silva", full_text)
    print(result.data["Reclamante"])
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import os
import sys

# Ensure the extrator package directory is on sys.path so that
# `import extract_final` works regardless of the caller's cwd.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)


# ---------------------------------------------------------------------------
# Structured result
# ---------------------------------------------------------------------------

@dataclass
class ExtractionResult:
    """Structured result from the extraction pipeline.

    Attributes:
        data:           The full extraction dict — same key/value format that
                        process_file() returns and create_supabase.py consumes.
        reclamadas:     List of defendant company names (split from
                        'Demais Reclamadas').
        quesitos:       Questions by party — keys: quesitos_reclamante,
                        quesitos_reclamada, quesitos.
        agentes:        Hazardous agents summary (insalubridade /
                        periculosidade values).
        peritos:        Expert names found in the process.
        perito_tipo:    Type of expertise for the logged-in expert
                        (e.g. INSALUBRIDADE).
        warnings:       Non-critical issues encountered during extraction.
        missing_fields: Critical fields that could not be extracted.
        campos_recuperados_llm: Fields recovered by LLM fallback.
        multi_perito:   Whether the process has multiple experts.
    """

    data: Dict[str, Any]
    reclamadas: List[str] = field(default_factory=list)
    quesitos: Dict[str, str] = field(default_factory=dict)
    agentes: Dict[str, str] = field(default_factory=dict)
    peritos: List[str] = field(default_factory=list)
    perito_tipo: str = ""
    warnings: List[str] = field(default_factory=list)
    missing_fields: List[str] = field(default_factory=list)
    campos_recuperados_llm: List[str] = field(default_factory=list)
    multi_perito: bool = False


# ---------------------------------------------------------------------------
# Base extractor
# ---------------------------------------------------------------------------

class BaseExtractor(ABC):
    """Abstract base class for TRT-specific extractors.

    Uses the Template Method pattern.  The ``process()`` method defines the
    overall extraction flow.  Subclasses override *hooks* (``get_ata_patterns``,
    ``get_cover_patterns``, etc.) to inject TRT-specific regex or logic.

    For now, ``process()`` delegates entirely to
    ``extract_final.process_file()`` — the monolith.  As we migrate
    TRT-specific logic into subclasses, individual hooks will intercept and
    customise parts of the pipeline.
    """

    # Subclasses MUST set this (e.g. "TRT2", "TRT15").
    TRT_CODE: str = "BASE"

    def __init__(self):
        self._ef = None  # lazy-loaded extract_final module

    # ------------------------------------------------------------------
    # Internal: lazy import of the monolith
    # ------------------------------------------------------------------

    def _get_extract_final(self):
        """Lazy import of extract_final to avoid heavy load at class time."""
        if self._ef is None:
            import extract_final as ef
            self._ef = ef
        return self._ef

    # ------------------------------------------------------------------
    # Template Method — main entry point
    # ------------------------------------------------------------------

    def process(
        self,
        base_name: str,
        perito_name: str = "",
        full_text: Optional[str] = None,
        perito_tipo: str = "",
    ) -> ExtractionResult:
        """Run the full extraction pipeline and return a structured result.

        Currently delegates to ``extract_final.process_file()``.  The
        *full_text* and *perito_tipo* parameters are accepted for forward
        compatibility but are **not yet forwarded** to the monolith (which
        reads the file itself and infers perito_tipo internally).

        Args:
            base_name:   File base name (without extension), e.g.
                         ``"Processo_0001234-56.2023.5.02.0001"``.
            perito_name: Expert name for filtering in multi-expert processes.
            full_text:   Complete text of the process.  Reserved for future
                         use — currently ignored (process_file reads its own
                         text from disk).
            perito_tipo: Type of expertise (e.g. ``"INSALUBRIDADE"``).
                         Reserved for future use.

        Returns:
            :class:`ExtractionResult` wrapping the flat dict produced by
            ``process_file()``.
        """
        ef = self._get_extract_final()

        # --- Pre-processing hook (subclasses can modify inputs) -----------
        base_name, perito_name = self.pre_process(base_name, perito_name)

        # --- Core extraction (delegate to monolith) -----------------------
        raw: Dict[str, Any] = ef.process_file(base_name, perito_name=perito_name)

        # --- Build structured result --------------------------------------
        result = self._build_result(raw)

        # --- Post-processing hook (subclasses can adjust result) ----------
        result = self.post_process(result)

        return result

    # ------------------------------------------------------------------
    # Result builder — converts flat dict to ExtractionResult
    # ------------------------------------------------------------------

    @staticmethod
    def _build_result(raw: Dict[str, Any]) -> ExtractionResult:
        """Wrap the raw dict from process_file() into an ExtractionResult."""

        # Split 'Demais Reclamadas' into a list
        demais_str = raw.get("Demais Reclamadas", "")
        reclamadas_list: List[str] = []
        if raw.get("Reclamada"):
            reclamadas_list.append(raw["Reclamada"])
        if demais_str:
            reclamadas_list.extend(
                n.strip() for n in demais_str.split("|") if n.strip()
            )

        # Quesitos
        quesitos = {
            "quesitos_reclamante": raw.get("Quesitos Reclamante", ""),
            "quesitos_reclamada": raw.get("Quesitos Reclamada", ""),
            "quesitos": raw.get("Quesitos", ""),
        }

        # Agentes
        agentes = {
            "insalubridade": raw.get("Insalubridade", ""),
            "periculosidade": raw.get("Periculosidade", ""),
        }

        # Peritos
        peritos = raw.get("peritos_no_processo", [])

        return ExtractionResult(
            data=raw,
            reclamadas=reclamadas_list,
            quesitos=quesitos,
            agentes=agentes,
            peritos=peritos,
            perito_tipo=raw.get("perito_tipo", ""),
            warnings=[],
            missing_fields=raw.get("campos_faltando", []),
            campos_recuperados_llm=raw.get("campos_recuperados_llm", []),
            multi_perito=raw.get("multi_perito", False),
        )

    # ------------------------------------------------------------------
    # Override hooks — subclasses customise these
    # ------------------------------------------------------------------

    def pre_process(self, base_name: str, perito_name: str):
        """Pre-processing hook.  Override to normalise inputs per TRT.

        Returns:
            Tuple of (base_name, perito_name) — possibly modified.
        """
        return base_name, perito_name

    def post_process(self, result: ExtractionResult) -> ExtractionResult:
        """Post-processing hook.  Override for TRT-specific adjustments.

        Called after the core extraction and result building.  Subclasses
        can modify fields, add warnings, etc.
        """
        return result

    def get_ata_patterns(self) -> List[str]:
        """Return extra regex patterns for ATA detection.

        These will be *appended* to the default patterns in extract_final
        once hook integration is wired up.  For now returns an empty list.
        """
        return []

    def get_cover_patterns(self) -> Dict[str, str]:
        """Return extra regex patterns for cover page extraction.

        Keys should match the field names in extract_cover() (e.g.
        ``"reclamante"``, ``"reclamada"``).
        """
        return {}

    def get_intimacao_patterns(self) -> List[str]:
        """Return extra regex patterns for intimation extraction."""
        return []

    def get_quesitos_patterns(self) -> List[str]:
        """Return extra regex patterns for quesitos extraction."""
        return []

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def extract_field(self, result: ExtractionResult, field: str) -> Any:
        """Safely retrieve a field from the result data dict."""
        return result.data.get(field, "")

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} TRT={self.TRT_CODE}>"
