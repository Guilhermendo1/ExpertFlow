"""Aprendizado contínuo — correções de extração e few-shot examples."""
from __future__ import annotations

from ._http import _get, _post, _patch


def save_extraction_correction(numero_processo, trt_code, campo,
                                valor_extraido, valor_corrigido,
                                pattern_gerado=None, vara=None, juiz=None):
    """Registra uma correção de extração para aprendizado (com contexto Vara/Juiz)."""
    record = {
        "numero_processo": numero_processo,
        "trt_code": trt_code,
        "campo": campo,
        "valor_extraido": valor_extraido,
        "valor_corrigido": valor_corrigido,
    }
    if pattern_gerado:
        record["pattern_gerado"] = pattern_gerado
    if vara:
        record["vara"] = vara
    if juiz:
        record["juiz"] = juiz
    return _post("extraction_corrections", record)


def get_corrections(trt_code=None, campo=None, applied=None, limit=100):
    """Busca correções de extração com filtros opcionais."""
    path = "extraction_corrections?order=created_at.desc"
    if trt_code:
        path += f"&trt_code=eq.{trt_code}"
    if campo:
        path += f"&campo=eq.{campo}"
    if applied is not None:
        path += f"&applied_to_profile=eq.{str(applied).lower()}"
    path += f"&limit={limit}"
    return _get(path)


def mark_correction_applied(correction_id):
    """Marca uma correção como aplicada ao profile."""
    return _patch(f"extraction_corrections?id=eq.{correction_id}",
                  {"applied_to_profile": True})


def get_examples_for_campo(campo, trt_code=None, limit=3):
    """Busca few-shot examples para um campo (correcoes validadas como example).

    Returns:
        list of dicts: [{valor_extraido, valor_corrigido, numero_processo}]
    """
    path = (f"extraction_corrections?campo=eq.{campo}"
            f"&usado_como_example=eq.true"
            f"&order=created_at.desc&limit={limit}")
    if trt_code:
        path += f"&trt_code=eq.{trt_code}"
    return _get(path)


def mark_as_example(correction_id):
    """Marca uma correcao como few-shot example para o LLM."""
    return _patch(f"extraction_corrections?id=eq.{correction_id}",
                  {"usado_como_example": True})


def get_all_corrections_for_processo(numero_processo):
    """Busca todas as correcoes ja registradas para um processo."""
    return _get(f"extraction_corrections?numero_processo=eq.{numero_processo}")
