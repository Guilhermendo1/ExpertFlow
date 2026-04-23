"""Perfis de extração por TRT (aprendizado contínuo)."""
from __future__ import annotations

import json

from ._http import _get, _post, _patch


def get_trt_profile(trt_code):
    """Carrega o perfil de extração de um TRT."""
    data = _get(f"trt_profiles?trt_code=eq.{trt_code}&limit=1")
    if data:
        profile = data[0].get("profile", {})
        if isinstance(profile, str):
            profile = json.loads(profile)
        return {**data[0], "profile": profile}
    return None


def upsert_trt_profile(trt_code, profile, confidence=None, samples=None, corrections=None):
    """Cria ou atualiza perfil de extração de um TRT."""
    existing = get_trt_profile(trt_code)
    record = {
        "trt_code": trt_code,
        "profile": json.dumps(profile, ensure_ascii=False),
    }
    if confidence is not None:
        record["confidence"] = confidence
    if samples is not None:
        record["samples_analyzed"] = samples
    if corrections is not None:
        record["corrections_applied"] = corrections

    if existing:
        return _patch(f"trt_profiles?trt_code=eq.{trt_code}", record)
    else:
        return _post("trt_profiles", record)
