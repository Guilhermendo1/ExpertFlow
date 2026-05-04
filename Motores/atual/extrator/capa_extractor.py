"""Step 2 -- Lightweight first-page extractor for Brazilian judicial process PDFs.

Reads ONLY the first page of a process PDF text and extracts basic
identification info used for routing and validation.

Usage:
    from capa_extractor import CapaExtractor

    extractor = CapaExtractor()
    first_page = CapaExtractor.extract_first_page(full_text)
    result = extractor.extract(first_page)
    print(result.numero_processo, result.regiao_trt)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from extrator.utils.text import clean

# ---------------------------------------------------------------------------
# Pre-compiled patterns (compiled once at import time)
# ---------------------------------------------------------------------------
_RE_PROCESSO = re.compile(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})')

_RE_TRT_FROM_NUM = re.compile(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}')

_RE_TRT_TEXT = re.compile(
    r'TRT\s*(?:da\s+)?(\d{1,2})[ªaº]?\s*Regi[ãa]o', re.IGNORECASE)

_RE_TRT_TRIBUNAL = re.compile(
    r'Tribunal\s+Regional\s+do\s+Trabalho\s+da\s+(\d{1,2})', re.IGNORECASE)

_RE_RECLAMANTE = re.compile(r'RECLAMANTE[:\s]+([^\n]+)', re.IGNORECASE)

# TRT15 / Ação Civil Pública: usa AUTOR em vez de RECLAMANTE
_RE_AUTOR = re.compile(r'AUTOR[:\s]+([^\n]+)', re.IGNORECASE)

_RE_RECLAMADA = re.compile(
    r'RECLAMAD[OA]S?[:\s]+(.+?)'
    r'(?=\n\s*ADVOGAD|\n\s*PROCURAD|\n\s*PERITO|\n\s*RECLAMAD'
    r'|\n\s*Data\s+da\s+Autu|\Z)',
    re.IGNORECASE | re.DOTALL,
)

# TRT15 / Ação Civil Pública: usa RÉU em vez de RECLAMADA
_RE_REU = re.compile(
    r'R[ÉE]U[:\s]+(.+?)'
    r'(?=\n\s*ADVOGAD|\n\s*PROCURAD|\n\s*PERITO|\n\s*R[ÉE]U'
    r'|\n\s*CUSTOS|\n\s*Data\s+da\s+Autu|\Z)',
    re.IGNORECASE | re.DOTALL,
)

_RE_DATA_AUTUACAO = re.compile(
    r'Data\s+da\s+Autu[aação]+:\s*(\d{2}/\d{2}/\d{4})', re.IGNORECASE)

_RE_VALOR_CAUSA = re.compile(
    r'Valor\s+da\s+[Cc]ausa\s*:?\s*R?\$?\s*([\d.,]+(?:\.\d{2})?)',
    re.IGNORECASE,
)

_RE_VARA = re.compile(
    r'(?:Vara|VARA)\s+(?:do\s+Trabalho\s+)?(?:de\s+)?(.+?)(?:\s*[-/]|$)',
    re.IGNORECASE,
)

_RE_PERITO = re.compile(r'PERITO:\s*(.+)')

# Filter for invalid reclamada names (petition text, not company names)
_LIXO_RECLAMADA = re.compile(
    r'(para exercer|percebendo|função de|em \d{2}/\d{2}/\d{4}|'
    r'salário|contrato|admitid[oa]|registro|carteira|'
    r'vínculo|empregatício|prazo|indeterminado)',
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------
@dataclass
class CapaResult:
    """Structured result from first-page extraction."""
    numero_processo: str = ''
    regiao_trt: str = ''
    reclamante: Optional[str] = None
    reclamada: Optional[str] = None
    data_autuacao: Optional[str] = None
    valor_causa: Optional[str] = None
    vara: Optional[str] = None
    peritos: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _nome_empresa_valido(nome: str) -> bool:
    """Return True if *nome* looks like a real company name."""
    nome = clean(nome)
    if not nome or len(nome) < 3:
        return False
    if len(nome) > 150:
        return False
    if _LIXO_RECLAMADA.search(nome):
        return False
    if nome.count(' ') > 15:
        return False
    return True


# ---------------------------------------------------------------------------
# Extractor
# ---------------------------------------------------------------------------
class CapaExtractor:
    """Reads ONLY the first page of a process PDF text.

    Extracts basic identification info for routing and validation.
    Designed to be fast and self-contained (no dependency on extract_final).
    """

    # -- public API ---------------------------------------------------------

    @staticmethod
    def extract_first_page(full_text: str) -> str:
        """Split full text by form-feed and return the first page."""
        return full_text.split('\x0c')[0] if full_text else ''

    def extract(self, first_page_text: str) -> CapaResult:
        """Extract basic cover info from first page text.

        Typical input: ``full_text.split('\\x0c')[0]``
        """
        text = first_page_text or ''
        result = CapaResult()

        # -- Numero do processo ------------------------------------------------
        m = _RE_PROCESSO.search(text)
        if m:
            result.numero_processo = m.group(1)

        # -- Regiao TRT --------------------------------------------------------
        result.regiao_trt = self._extract_trt(text, result.numero_processo)

        # -- Reclamante / Autor ------------------------------------------------
        m = _RE_RECLAMANTE.search(text)
        if m:
            result.reclamante = clean(m.group(1)) or None
        if not result.reclamante:
            # TRT15 / Ação Civil Pública: AUTOR em vez de RECLAMANTE
            m = _RE_AUTOR.search(text)
            if m:
                result.reclamante = clean(m.group(1)) or None

        # -- Reclamada / Réu ---------------------------------------------------
        result.reclamada = self._extract_reclamada(text)
        if not result.reclamada:
            # TRT15 / Ação Civil Pública: RÉU em vez de RECLAMADA
            m = _RE_REU.search(text)
            if m:
                nome = clean(m.group(1))
                if nome and _nome_empresa_valido(nome):
                    result.reclamada = nome

        # -- Data de autuacao --------------------------------------------------
        m = _RE_DATA_AUTUACAO.search(text)
        if m:
            result.data_autuacao = m.group(1)

        # -- Valor da causa ----------------------------------------------------
        m = _RE_VALOR_CAUSA.search(text)
        if m:
            result.valor_causa = f"R$ {m.group(1)}"

        # -- Vara --------------------------------------------------------------
        m = _RE_VARA.search(text)
        if m:
            vara_raw = clean(m.group(1))
            if vara_raw:
                result.vara = vara_raw

        # -- Peritos -----------------------------------------------------------
        result.peritos = [
            clean(m.group(1))
            for m in _RE_PERITO.finditer(text)
            if clean(m.group(1))
        ]

        return result

    # -- private helpers ----------------------------------------------------

    @staticmethod
    def _extract_trt(text: str, numero_processo: str) -> str:
        """Extract TRT region from process number or text."""
        # Primary: from the process number itself
        if numero_processo:
            m = _RE_TRT_FROM_NUM.search(numero_processo)
            if m:
                return f"TRT{int(m.group(1))}"

        # Fallback 1: "TRT da N.a Regiao"
        m = _RE_TRT_TEXT.search(text)
        if m:
            return f"TRT{int(m.group(1))}"

        # Fallback 2: "Tribunal Regional do Trabalho da N"
        m = _RE_TRT_TRIBUNAL.search(text)
        if m:
            return f"TRT{int(m.group(1))}"

        return ''

    @staticmethod
    def _extract_reclamada(text: str) -> Optional[str]:
        """Extract the first valid reclamada name."""
        all_matches = _RE_RECLAMADA.findall(text)
        for raw in all_matches:
            nome = clean(raw)
            if _nome_empresa_valido(nome):
                return nome
        return None


# ---------------------------------------------------------------------------
# CLI convenience
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    import sys

    if len(sys.argv) < 2:
        print("Usage: python capa_extractor.py <path_to_txt>")
        sys.exit(1)

    filepath = sys.argv[1]
    with open(filepath, 'r', encoding='utf-8') as f:
        full_text = f.read()

    extractor = CapaExtractor()
    first_page = CapaExtractor.extract_first_page(full_text)
    result = extractor.extract(first_page)

    print(f"Processo:    {result.numero_processo}")
    print(f"TRT:         {result.regiao_trt}")
    print(f"Reclamante:  {result.reclamante}")
    print(f"Reclamada:   {result.reclamada}")
    print(f"Autuacao:    {result.data_autuacao}")
    print(f"Valor Causa: {result.valor_causa}")
    print(f"Vara:        {result.vara}")
    print(f"Peritos:     {result.peritos}")
