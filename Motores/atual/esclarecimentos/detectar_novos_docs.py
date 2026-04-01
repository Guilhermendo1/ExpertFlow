#!/usr/bin/env python3
"""Detecta documentos novos no processo comparando doc_ids do SUMÁRIO."""
import re


def detectar_docs_novos(ids_atuais: set, ids_processados: set) -> set:
    return ids_atuais - ids_processados


_PATTERNS_POS_LAUDO = [
    re.compile(r'impugna[çc][ãa]o', re.IGNORECASE),
    re.compile(r'esclarecimento', re.IGNORECASE),
    re.compile(r'manifesta[çc][ãa]o\s+sobre\s+(?:o\s+)?laudo', re.IGNORECASE),
    re.compile(r'quesitos?\s+complementar', re.IGNORECASE),
    re.compile(r'quesitos?\s+suplementar', re.IGNORECASE),
    re.compile(r'parecer\s+t[ée]cnico', re.IGNORECASE),
    re.compile(r'laudo\s+(?:do\s+)?assistente', re.IGNORECASE),
    re.compile(r'senten[çc]a', re.IGNORECASE),
]


def _classificar_doc(desc: str) -> str:
    desc_lower = desc.lower()
    if "impugna" in desc_lower: return "impugnacao"
    if "esclarecimento" in desc_lower: return "esclarecimento"
    if "manifesta" in desc_lower: return "manifestacao"
    if "senten" in desc_lower: return "sentenca"
    if "parecer" in desc_lower: return "parecer_assistente"
    return "outro"


def filtrar_pos_laudo(novos_ids: set, id_map: dict) -> list[dict]:
    resultado = []
    for doc_id in novos_ids:
        info = id_map.get(doc_id, {})
        desc = info.get("desc", "")
        for pat in _PATTERNS_POS_LAUDO:
            if pat.search(desc):
                resultado.append({"doc_id": doc_id, "tipo": _classificar_doc(desc), "descricao": desc})
                break
        else:
            resultado.append({"doc_id": doc_id, "tipo": "outro", "descricao": desc})
    return resultado
