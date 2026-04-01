#!/usr/bin/env python3
"""
SmartFlow — Ciclo de Aprendizado Continuo.

Execucao diaria: detecta correcoes do perito no Supabase,
gera regex aprendidos (Tier 1) e few-shot examples (Tier 2).

Uso:
    python3 ciclo_aprendizado.py              # Ciclo completo
    python3 ciclo_aprendizado.py --dry-run    # Apenas detectar, sem aplicar
"""

import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# Paths
_SCRIPT_DIR = Path(__file__).resolve().parent
_EXTRATOR_DIR = _SCRIPT_DIR.parent / "extrator"
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent.parent
_TXT_DIR = _EXTRATOR_DIR / "Dados" / "txt"
_RESULTS_PATH = _EXTRATOR_DIR / "Dados" / "json" / "results.json"

sys.path.insert(0, str(_SCRIPT_DIR))
sys.path.insert(0, str(_EXTRATOR_DIR))

from learning_loop import (
    detect_corrections,
    generate_pattern_for_correction,
    validate_pattern,
    COMPARE_FIELDS,
    _normalize,
    _normalize_cargo,
    _normalize_date,
    _parse_agents_set,
)
from trt_profiler import extract_trt_code, load_profile, save_profile


# ============================================================
# ETAPA 1: DETECTAR CORRECOES
# ============================================================

def detectar_novas_correcoes(results_data, supabase_processos, correcoes_existentes=None):
    """Detecta correcoes novas comparando extracao vs Supabase.

    Args:
        results_data: lista de dicts do results.json
        supabase_processos: lista de dicts do Supabase
        correcoes_existentes: set de (numero_processo, campo) ja registrados

    Returns:
        lista de dicts com correcoes novas
    """
    if correcoes_existentes is None:
        correcoes_existentes = set()

    # Usar detect_corrections do learning_loop (ja implementado)
    todas = detect_corrections(results_data, supabase_processos)

    # Filtrar ja registradas
    novas = []
    for c in todas:
        key = (c["numero_processo"], c["campo"])
        if key not in correcoes_existentes:
            novas.append(c)

    return novas


# ============================================================
# ETAPA 2: APRENDER
# ============================================================

def aprender_correcao(correcao, pdf_text, outros_textos=None):
    """Tenta aprender com uma correcao: Tier 1 (regex) ou Tier 2 (example).

    Args:
        correcao: dict com campo, valor_extraido, valor_corrigido
        pdf_text: texto do PDF do processo
        outros_textos: lista de textos de outros processos para validacao

    Returns:
        dict: {tier: 'regex'|'example', pattern: str|None, validation_rate: float}
    """
    campo = correcao["campo"]
    valor_corrigido = correcao["valor_corrigido"]

    # Tier 1: Tentar gerar regex
    pattern = generate_pattern_for_correction(valor_corrigido, campo, pdf_text)

    if pattern:
        # Validar contra outros textos
        rate = 0.0
        if outros_textos:
            rate = validate_pattern(pattern, campo, correcao.get("trt_code", ""), outros_textos[:10])

        if rate >= 0.6:
            return {"tier": "regex", "pattern": pattern, "validation_rate": rate}

    # Tier 2: Marcar como example para LLM
    return {"tier": "example", "pattern": None, "validation_rate": 0.0}


# ============================================================
# ETAPA 3: APLICAR
# ============================================================

def aplicar_ao_profile(trt_code, campo, pattern, source, validation_rate):
    """Adiciona um pattern aprendido ao TRT Profile."""
    profile = load_profile(trt_code) or {
        "trt": trt_code,
        "patterns": {},
        "learned_patterns": {},
        "confidence": 0.0,
        "samples_analyzed": 0,
        "corrections_applied": 0,
    }

    learned = profile.setdefault("learned_patterns", {})
    if campo not in learned:
        learned[campo] = []

    # Evitar duplicatas (mesmo source)
    existing_sources = {p.get("source") for p in learned[campo]}
    if source in existing_sources:
        return

    learned[campo].append({
        "pattern": pattern,
        "source": source,
        "validation_rate": round(validation_rate, 2),
        "learned_at": datetime.now().strftime("%Y-%m-%d"),
    })

    profile["corrections_applied"] = profile.get("corrections_applied", 0) + 1
    save_profile(trt_code, profile)


# ============================================================
# ETAPA 4: MEDIR
# ============================================================

def calcular_metricas(results_data, supabase_processos):
    """Calcula acuracia por campo comparando extracao vs Supabase.

    Returns:
        dict: {acuracia_cargo: float, acuracia_cidade: float, ...}
    """
    # Indexar por numero
    ext_idx = {r.get("Numero do Processo", r.get("Número do Processo", "")): r
               for r in results_data
               if r.get("Numero do Processo") or r.get("Número do Processo")}
    sup_idx = {p.get("numero_processo", ""): p for p in supabase_processos if p.get("numero_processo")}

    metricas = {}
    for field_key, (ext_key, sup_key) in COMPARE_FIELDS.items():
        total = 0
        acertos = 0

        for num, sup in sup_idx.items():
            ext = ext_idx.get(num)
            if not ext:
                continue

            sup_val = str(sup.get(sup_key, "") or "").strip()
            ext_val = str(ext.get(ext_key, "") or "").strip()

            if not sup_val:
                continue  # Sem valor no Supabase para comparar

            total += 1

            # Normalizar para comparacao
            if field_key in ("data_admissao", "data_demissao"):
                if _normalize_date(ext_val) == _normalize_date(sup_val):
                    acertos += 1
            elif field_key in ("insalubridade", "periculosidade"):
                if _parse_agents_set(ext_val) == _parse_agents_set(sup_val):
                    acertos += 1
            elif field_key == "cargo":
                if _normalize_cargo(ext_val) == _normalize_cargo(sup_val):
                    acertos += 1
            else:
                if _normalize(ext_val) == _normalize(sup_val):
                    acertos += 1

        metricas[f"acuracia_{field_key}"] = round(acertos / total, 2) if total > 0 else 1.0

    return metricas


# ============================================================
# ORQUESTRADOR
# ============================================================

def ciclo_diario(dry_run=False):
    """Executa o ciclo completo de aprendizado."""
    print(f"{'='*60}")
    print(f"SmartFlow — Ciclo de Aprendizado | {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*60}")

    # 1. Carregar dados
    if not _RESULTS_PATH.exists():
        print("ERRO: results.json nao encontrado")
        return

    with open(_RESULTS_PATH, encoding="utf-8") as f:
        results = json.load(f)

    try:
        from supabase_client import get_all_processos, get_corrections, save_extraction_correction
        from supabase_client import mark_correction_applied, mark_as_example
        from supabase_client import get_trt_profile, upsert_trt_profile
    except ImportError:
        print("ERRO: supabase_client nao encontrado")
        return

    supabase = get_all_processos()
    print(f"  Extracao: {len(results)} processos")
    print(f"  Supabase: {len(supabase)} processos")

    # Correcoes ja registradas
    existing_corrections = get_corrections(limit=10000)
    existing_keys = {(c["numero_processo"], c["campo"]) for c in existing_corrections}
    print(f"  Correcoes existentes: {len(existing_keys)}")

    # 2. Detectar novas correcoes
    novas = detectar_novas_correcoes(results, supabase, existing_keys)
    print(f"\n  Novas correcoes detectadas: {len(novas)}")

    if not novas:
        print("  Nenhuma correcao nova. Ciclo encerrado.")
        return

    if dry_run:
        print("\n  [DRY RUN] Correcoes detectadas:")
        for c in novas[:20]:
            print(f"    {c['numero_processo'][:25]} | {c['campo']}: '{c['valor_extraido'][:30]}' -> '{c['valor_corrigido'][:30]}'")
        return

    # 3. Aprender (por TRT)
    by_trt = defaultdict(list)
    for c in novas:
        by_trt[c["trt_code"]].append(c)

    total_patterns = 0
    total_examples = 0

    for trt_code, correcoes_trt in by_trt.items():
        print(f"\n  TRT: {trt_code} ({len(correcoes_trt)} correcoes)")

        # Carregar textos dos PDFs para validacao
        pdf_texts = {}
        for c in correcoes_trt:
            num = c["numero_processo"]
            # Buscar arquivo TXT correspondente
            for txt_file in _TXT_DIR.glob(f"*{num.split('-')[0]}*"):
                pdf_texts[num] = txt_file.read_text(encoding="utf-8", errors="ignore")
                break

        outros_textos = list(pdf_texts.values())

        for corr in correcoes_trt:
            pdf_text = pdf_texts.get(corr["numero_processo"], "")
            resultado = aprender_correcao(corr, pdf_text, outros_textos)

            # Gravar correcao no Supabase
            save_extraction_correction(
                numero_processo=corr["numero_processo"],
                trt_code=trt_code,
                campo=corr["campo"],
                valor_extraido=corr["valor_extraido"],
                valor_corrigido=corr["valor_corrigido"],
                pattern_gerado=resultado.get("pattern"),
            )

            if resultado["tier"] == "regex":
                # Tier 1: aplicar regex ao profile
                aplicar_ao_profile(
                    trt_code, corr["campo"],
                    resultado["pattern"], corr["numero_processo"],
                    resultado["validation_rate"]
                )
                total_patterns += 1
                print(f"    [REGEX] {corr['campo']}: rate={resultado['validation_rate']:.0%}")
            else:
                # Tier 2: marcar como example para LLM
                # Buscar o ID da correcao recem-criada
                recentes = get_corrections(trt_code=trt_code, campo=corr["campo"], limit=1)
                if recentes:
                    mark_as_example(recentes[0]["id"])
                total_examples += 1
                print(f"    [EXAMPLE] {corr['campo']}: para LLM few-shot")

    # 4. Medir
    metricas = calcular_metricas(results, supabase)
    metricas["total_corrections"] = len(existing_keys) + len(novas)
    metricas["total_patterns_learned"] = total_patterns
    metricas["total_llm_examples"] = total_examples
    metricas["last_run"] = datetime.now().isoformat()

    # Atualizar metricas no TRT Profile de cada TRT
    for trt_code in by_trt:
        profile = load_profile(trt_code) or {"trt": trt_code}
        profile["metrics"] = metricas
        save_profile(trt_code, profile)

    print(f"\n{'='*60}")
    print(f"  Resultado: {len(novas)} correcoes | {total_patterns} regex | {total_examples} examples")
    for k, v in metricas.items():
        if k.startswith("acuracia_"):
            campo = k.replace("acuracia_", "")
            print(f"    {campo:20s} {v:.0%}")
    print(f"{'='*60}")


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    ciclo_diario(dry_run=dry_run)
