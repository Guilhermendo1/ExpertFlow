"""Segmenter: fatia o texto completo do PDF em segmentos por documento PJe.

Cada documento PJe tem assinatura(s) no fim de cada página no formato:
  Formato A: "Assinado eletronicamente por: NAME - Juntado em: DATE - ID"
  Formato B: "Documento assinado eletronicamente por NAME, em DATE, às TIME - ID"

Docs longos têm várias assinaturas (uma por página). O conteúdo do doc vai do
FIM da última assinatura do doc ANTERIOR até o FIM da última assinatura deste.
"""
import re

from .models import PJeDocument


# Aceita ambos formatos de assinatura PJe
_SIG_LINE = re.compile(
    r'(?:Documento\s+)?[Aa]ssinado\s+eletronicamente\s+por:?\s*(.+?)'
    r'(?:'
    r'\s*-\s*Juntado\s+em:\s*\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}'
    r'|,\s*em\s+\d{2}/\d{2}/\d{4}\s*,?\s*[àa]s\s*\d{2}:\d{2}:\d{2}'
    r')'
    r'\s*-\s*([0-9a-f]{6,8})',
    re.IGNORECASE,
)


def _all_signatures(full_text: str) -> list[tuple[int, str, int, str]]:
    """Retorna lista de (pos, doc_id, line_end, signer) ordenada por posição."""
    sigs = []
    for m in _SIG_LINE.finditer(full_text):
        pos = m.start()
        doc_id = m.group(2).lower()
        signer = m.group(1).strip()
        line_end = full_text.find('\n', pos)
        if line_end < 0:
            line_end = len(full_text)
        sigs.append((pos, doc_id, line_end, signer))
    sigs.sort(key=lambda x: x[0])
    return sigs


def segment_documents(full_text: str, docs: list[PJeDocument]) -> list[PJeDocument]:
    """Popula `text`, `signer` e `position` de cada doc baseado nas assinaturas."""
    if not full_text or not docs:
        return docs

    all_sigs = _all_signatures(full_text)
    if not all_sigs:
        return docs

    # Index: doc_id → (primeira posição, última linha de sig, signer)
    by_id: dict[str, dict] = {}
    for pos, doc_id, line_end, signer in all_sigs:
        entry = by_id.setdefault(doc_id, {'first_pos': pos, 'last_end': line_end, 'signer': signer})
        entry['last_end'] = max(entry['last_end'], line_end)

    for doc in docs:
        doc_id = doc.id.lower()
        entry = by_id.get(doc_id)
        if not entry:
            doc.text = ''
            doc.signer = ''
            doc.position = (0, 0)
            continue

        first_sig_pos = entry['first_pos']
        last_sig_end = entry['last_end']

        # Encontra o fim da última assinatura de OUTRO doc antes desta
        prev_end = 0
        for pos, did, line_end, _sig in all_sigs:
            if pos >= first_sig_pos:
                break
            if did != doc_id and line_end + 1 > prev_end:
                prev_end = line_end + 1

        end_pos = last_sig_end + 1
        doc.text = full_text[prev_end:end_pos]
        doc.signer = entry['signer']
        doc.position = (prev_end, end_pos)

    return docs
