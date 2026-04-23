"""Item extractor: extrai items numerados (ou não) do body de um bloco.

Estratégia: detecta o MODO (numbered vs unnumbered) por look-ahead e delega
para o extractor apropriado. Strategy pattern — cada modo é isolado e testável.
"""
import re
from abc import ABC, abstractmethod

from ..rules.end_markers import is_end_marker
from ..rules.noise import is_noise
from .models import RawItem


# Item start: número + pontuação (. ) - –) + texto OU número + espaço + MAIÚSCULA
_ITEM_START = re.compile(
    r'^\s*(\d{1,3})'
    r'(?:'
    r'\s*[\.\)\-–]\s*(?=[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç"\u201c\u201d\(])'  # A: pontuação
    r'|\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ])'                                            # B: só MAIÚSCULA
    r')'
    r'(.{5,})$'
)

# Linha que é APENAS um número (artefato OCR onde texto quebra)
_NUMBER_ONLY = re.compile(r'^\s*(\d{1,3})\s*[\.\)\-–]\s*$')

# Numeração romana minúscula (i, ii, iii, iv, v, vi, vii, viii, ix, x, xi, ..., xxxix)
# Usado em processos com formatação alternativa (ex: petições de alguns escritórios).
_ROMAN_ITEM_START = re.compile(
    r'^\s*(x{0,3}(?:ix|iv|v?i{0,3}))\s*\)\s*'
    r'(?=[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç"\u201c\u201d\(])'
    r'(.{5,})$',
    re.IGNORECASE,
)

_ROMAN_MAP = {
    'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8,
    'ix': 9, 'x': 10, 'xi': 11, 'xii': 12, 'xiii': 13, 'xiv': 14, 'xv': 15,
    'xvi': 16, 'xvii': 17, 'xviii': 18, 'xix': 19, 'xx': 20,
    'xxi': 21, 'xxii': 22, 'xxiii': 23, 'xxiv': 24, 'xxv': 25,
    'xxvi': 26, 'xxvii': 27, 'xxviii': 28, 'xxix': 29, 'xxx': 30,
}


def _roman_to_int(s: str) -> int:
    """Converte romano minúsculo (i..xxx) para inteiro. Retorna 0 se inválido."""
    return _ROMAN_MAP.get(s.lower().strip(), 0)


# Sub-item: a) b) etc
_SUB_ITEM = re.compile(r'^\s*([a-zA-Z])\s*[\.\)]\s+(.+)$')

# Linhas de ruído (fls, URL, assinatura, etc)
_SKIP_LINE = re.compile(
    r'^\s*$'
    r'|^\s*Fls\.?\s*:?\s*\d'
    r'|^\s*N[úu]mero\s+do\s+(?:processo|documento)'
    r'|^\s*https?://'
    r'|^\s*Assinado\s+eletronicamente\s+por'
    r'|^\s*OAB[/\s]'
    r'|^\s*Documento\s+assinado'
    r'|^\s*EXCELENT[IÍ]SSIM[OA]',
    re.IGNORECASE,
)


def _clean_lines(lines: list[str]) -> list[str]:
    """Remove linhas que são ruído conhecido."""
    return [l for l in lines if not _SKIP_LINE.match(l)]


class ItemExtractorStrategy(ABC):
    @abstractmethod
    def extract(self, lines: list[str]) -> list[RawItem]: ...


class NumberedItemExtractor(ItemExtractorStrategy):
    """Modo numerado: itens iniciam com 1. / 1) / 1- e continuação joina."""

    def extract(self, lines: list[str]) -> list[RawItem]:
        items: list[RawItem] = []
        started = False
        pending_number = ''   # quando OCR quebra número em linha separada

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            if is_end_marker(stripped):
                break

            # Número sozinho numa linha → salva e espera o texto
            if _NUMBER_ONLY.match(line):
                started = True
                pending_number = _NUMBER_ONLY.match(line).group(1)
                continue

            # Item completo
            m = _ITEM_START.match(line)
            if m:
                started = True
                pending_number = ''
                items.append(RawItem(numero=m.group(1), texto=m.group(2).strip()))
                continue

            if not started:
                continue  # intro lines antes do primeiro item

            # Número pendente + texto na linha atual → consolidar
            if pending_number and len(stripped) > 10 and not re.match(r'^[a-zA-Z]{1,3}$', stripped):
                items.append(RawItem(numero=pending_number, texto=stripped))
                pending_number = ''
                continue

            # Sub-item a), b)...
            sub_m = _SUB_ITEM.match(line)
            if sub_m and items:
                items[-1].sub_items.append(stripped)
                items[-1].texto += ' ' + stripped
                continue

            # Continuação simples da linha anterior
            if items:
                items[-1].texto += ' ' + stripped

        return items


class RomanItemExtractor(ItemExtractorStrategy):
    """Modo numeração romana: itens iniciam com i), ii), iii), etc.

    Comum em petições com formatação mais elaborada (escritórios que usam
    numeração romana para sub-tópicos legais). Converte o romano para
    arábico preservando a ordem.
    """

    def extract(self, lines: list[str]) -> list[RawItem]:
        items: list[RawItem] = []
        started = False

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            if is_end_marker(stripped):
                break

            m = _ROMAN_ITEM_START.match(line)
            if m:
                started = True
                roman = m.group(1).lower()
                num = _roman_to_int(roman)
                if num > 0:
                    items.append(RawItem(numero=str(num), texto=m.group(2).strip()))
                continue

            if not started:
                continue

            # Sub-item a), b)...
            sub_m = _SUB_ITEM.match(line)
            if sub_m and items:
                items[-1].sub_items.append(stripped)
                items[-1].texto += ' ' + stripped
                continue

            # Continuação simples da linha anterior
            if items:
                items[-1].texto += ' ' + stripped

        return items


class UnnumberedItemExtractor(ItemExtractorStrategy):
    """Modo sem numeração: cada parágrafo (separado por linha vazia) é um item."""

    def extract(self, lines: list[str]) -> list[RawItem]:
        items: list[RawItem] = []
        current: list[str] = []

        def _flush():
            if not current:
                return
            texto = ' '.join(current).strip()
            if len(texto) > 15 and not is_noise(texto):
                items.append(RawItem(numero=str(len(items) + 1), texto=texto))
            current.clear()

        for line in lines:
            stripped = line.strip()
            if not stripped:
                _flush()
                continue
            current.append(stripped)
        _flush()

        return items


def _has_numbered_items(lines: list[str]) -> bool:
    """Look-ahead: existe alguma linha com _ITEM_START match?"""
    return any(_ITEM_START.match(l) for l in lines)


def _has_roman_items(lines: list[str]) -> bool:
    """Look-ahead: existe alguma linha com _ROMAN_ITEM_START match?

    Requer pelo menos 2 matches para evitar falso positivo em "v)" isolado.
    """
    count = 0
    for l in lines:
        if _ROMAN_ITEM_START.match(l):
            count += 1
            if count >= 2:
                return True
    return False


def extract_items(body_text: str) -> list[RawItem]:
    """Extrai items de um bloco de texto. Detecta modo e delega.

    Precedência: Numbered (1., 2., 3.) → Roman (i), ii), iii)) → Unnumbered (parágrafos).
    Numerado arábico tem precedência porque pode coincidentalmente ter letras
    (ex: "5. v) Queira..."); processos de escritórios formais costumam usar
    romano puro sem mistura.
    """
    if not body_text:
        return []

    lines = _clean_lines(body_text.splitlines())
    if _has_numbered_items(lines):
        extractor: ItemExtractorStrategy = NumberedItemExtractor()
    elif _has_roman_items(lines):
        extractor = RomanItemExtractor()
    else:
        extractor = UnnumberedItemExtractor()
    items = extractor.extract(lines)

    # Limpeza final: colapsa whitespace, filtra items curtos/ruído
    cleaned: list[RawItem] = []
    for it in items:
        it.texto = re.sub(r'\s+', ' ', it.texto).strip()
        if len(it.texto) > 15 and not is_noise(it.texto):
            cleaned.append(it)
    return cleaned
