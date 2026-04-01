#!/usr/bin/env python3
"""Extrai perguntas de esclarecimento das impugnações ao laudo pericial."""
import re


def _detectar_parte(texto: str) -> str:
    texto_lower = texto[:2000].lower()
    rda = sum(1 for x in ["reclamada", "empresa", "réu", "contestação"] if x in texto_lower)
    rte = sum(1 for x in ["reclamante", "autor", "obreiro"] if x in texto_lower)
    if rda > rte: return "reclamada"
    if rte > rda: return "reclamante"
    return "reclamada"


def extrair_perguntas_esclarecimentos(texto: str, parte: str = None) -> list[dict]:
    if not parte:
        parte = _detectar_parte(texto)
    perguntas = []
    _ITEM = re.compile(r'^\s*(?:\d{1,3}\s*[\.\)\-:]|[a-z]\))\s+(.+)', re.IGNORECASE | re.MULTILINE)
    for m in _ITEM.finditer(texto):
        pergunta_text = m.group(1).strip()
        if len(pergunta_text) < 15:
            continue
        pos_end = m.end()
        continuation = ""
        remaining = texto[pos_end:]
        for line in remaining.split("\n"):
            stripped = line.strip()
            if not stripped: break
            if re.match(r'^\s*(?:\d{1,3}\s*[\.\)\-:]|[a-z]\))', line): break
            continuation += " " + stripped
        pergunta_full = (pergunta_text + continuation).strip()
        if pergunta_full.endswith("?") or len(pergunta_full) > 30:
            perguntas.append({"pergunta": pergunta_full, "parte": parte})
    return perguntas
