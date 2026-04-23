"""Block detector: encontra headers de bloco dentro do texto de um documento.

Um bloco é uma seção nomeada (ex: "QUESITOS INSALUBRIDADE") que agrupa itens.
Um documento pode ter múltiplos blocos.
"""
from dataclasses import dataclass

from ..rules.block_headers import BLOCK_HEADER_RULES


@dataclass
class HeaderMatch:
    """Um header encontrado no texto com sua posição."""
    text: str               # texto do header (ex: "QUESITOS INSALUBRIDADE")
    start: int              # offset no texto original
    end: int                # offset do fim do header (início do corpo)
    rule_name: str          # debug: qual rule bateu


def find_headers(doc_text: str) -> list[HeaderMatch]:
    """Encontra todos os headers de bloco no texto, em ordem de posição."""
    if not doc_text:
        return []

    matches: list[HeaderMatch] = []
    for rule in BLOCK_HEADER_RULES:
        for m in rule.pattern.finditer(doc_text):
            header_text = m.group(0).strip()
            if not _is_standalone_header(doc_text, m.start()):
                continue
            matches.append(HeaderMatch(
                text=header_text,
                start=m.start(),
                end=m.end(),
                rule_name=rule.name,
            ))

    # Ordena por posição e remove duplicatas sobrepostas
    matches.sort(key=lambda h: h.start)
    return _dedupe_overlaps(matches)


def _is_standalone_header(doc_text: str, pos: int) -> bool:
    """Verifica se o header está numa linha isolada (não é continuação de frase)."""
    # Olha 100 chars antes
    before = doc_text[max(0, pos - 100):pos]
    last_line = before.rsplit('\n', 1)[-1] if '\n' in before else before
    # Se há texto na mesma linha antes do header → não é standalone
    return not last_line.strip()


def _dedupe_overlaps(matches: list[HeaderMatch]) -> list[HeaderMatch]:
    """Remove headers que começam exatamente no mesmo ponto (múltiplas rules batem)."""
    if not matches:
        return matches
    out = [matches[0]]
    for m in matches[1:]:
        if m.start != out[-1].start:
            out.append(m)
    return out


def split_into_blocks(doc_text: str) -> list[tuple[str, str]]:
    """Divide o texto do documento em blocos (header, body).

    Se não houver nenhum header, retorna um único bloco com header='' e body=doc_text.
    """
    headers = find_headers(doc_text)
    if not headers:
        return [('', doc_text)]

    blocks: list[tuple[str, str]] = []
    for i, h in enumerate(headers):
        body_start = h.end
        body_end = headers[i + 1].start if i + 1 < len(headers) else len(doc_text)
        blocks.append((h.text, doc_text[body_start:body_end]))
    return blocks
