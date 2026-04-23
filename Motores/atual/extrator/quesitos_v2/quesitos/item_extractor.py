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


def extract_items(body_text: str) -> list[RawItem]:
    """Extrai items de um bloco de texto. Detecta modo e delega."""
    if not body_text:
        return []

    lines = _clean_lines(body_text.splitlines())
    extractor: ItemExtractorStrategy = (
        NumberedItemExtractor() if _has_numbered_items(lines)
        else UnnumberedItemExtractor()
    )
    items = extractor.extract(lines)

    # Limpeza final: colapsa whitespace, filtra items curtos/ruído
    cleaned: list[RawItem] = []
    for it in items:
        it.texto = re.sub(r'\s+', ' ', it.texto).strip()
        if len(it.texto) > 15 and not is_noise(it.texto):
            cleaned.append(it)
    return cleaned
