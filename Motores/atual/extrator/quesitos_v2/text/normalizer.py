"""Normalização OCR-safe de texto extraído de PDFs PJe.

Preserva espaços entre palavras. NÃO funde "eram diluídos" nem "LAUDO TÉCNICO".
"""
import re


# Character classes compartilhados
UPPER = r'A-ZÁÉÍÓÚÂÊÔÃÕÇÀÈÌÒÙ'
LOWER = r'a-záéíóúâêôãõçàèìòù'

# Regex pré-compilados (module-level)
_HYPHEN_LINEBREAK = re.compile(r'(\w)-\n\s*(\w)')
_SPACED_UPPERCASE = re.compile(rf'(?:[{UPPER}]\s){{4,}}[{UPPER}]')
_MULTI_SPACE = re.compile(r'[ \t]+')
_MULTI_NEWLINE = re.compile(r'\n{3,}')
_LINE_SPACING = re.compile(r' *\n *')


def normalize_text(text: str) -> str:
    """Normaliza texto de PDF:
    - Une palavras hifenizadas no fim de linha ("proce-\\nsso" → "processo")
    - Une títulos espaçados ("I N S A L U B R I D A D E" → "INSALUBRIDADE")
    - Preserva TODOS os outros espaços (não funde palavras adjacentes)
    """
    if not text:
        return text
    text = _HYPHEN_LINEBREAK.sub(r'\1\2', text)
    text = _SPACED_UPPERCASE.sub(lambda m: m.group(0).replace(' ', ''), text)
    return text


def collapse_whitespace(text: str) -> str:
    """Colapsa whitespace múltiplo, preservando quebras de parágrafo."""
    if not text:
        return text
    text = _MULTI_SPACE.sub(' ', text)
    text = _LINE_SPACING.sub('\n', text)
    text = _MULTI_NEWLINE.sub('\n\n', text)
    return text.strip()
