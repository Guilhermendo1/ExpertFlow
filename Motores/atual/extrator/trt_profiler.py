#!/usr/bin/env python3
"""
SmartFlow — TRT Profiler: análise automática de documentos por região.

Quando chega um PDF de um TRT desconhecido, analisa a estrutura do documento,
detecta padrões de formatação e gera um perfil de extração reutilizável.

Uso:
    python trt_profiler.py TRT15              # Gerar profile para TRT15 a partir dos PDFs
    python trt_profiler.py --list             # Listar profiles existentes
    python trt_profiler.py TRT2 --refresh     # Reanalizar TRT2
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from database.supabase_client import get_trt_profile, upsert_trt_profile, _get


# ============================================================
# DETECÇÃO DE TRT
# ============================================================

def extract_trt_code(numero_processo):
    """Extrai código TRT do número do processo (formato CNJ)."""
    m = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}', str(numero_processo))
    if m:
        return f"TRT{int(m.group(1))}"
    return None


# ============================================================
# ANÁLISE DE ESTRUTURA DO DOCUMENTO
# ============================================================

# Patterns conhecidos de seções por tipo de documento judicial
_SECTION_PATTERNS = {
    "ata": [
        r'ATA\s+DE\s+AUDI[ÊE]NCIA',
        r'TERMO\s+DE\s+AUDI[ÊE]NCIA',
        r'ATA\s+(?:DA\s+)?AUDI[ÊE]NCIA\s+DE\s+INSTRU[ÇC][ÃA]O',
    ],
    "peticao": [
        r'PETI[ÇC][ÃA]O\s+INICIAL',
        r'EXORDIAL',
        r'RECLAMA[ÇC][ÃA]O\s+TRABALHISTA',
    ],
    "ctps": [
        r'CARTEIRA\s+DE\s+TRABALHO',
        r'CTPS\s+DIGITAL',
        r'Admiss[ãa]o:\s+T[ée]rmino:\s+Fun[çc][ãa]o:',
    ],
    "ppp": [
        r'PERFIL\s+PROFISSIOGR[AÁ]FICO',
        r'PPP\s*[-–]',
        r'LTCAT',
        r'LAUDO\s+T[ÉE]CNICO\s+DAS?\s+CONDI[ÇC][ÕO]ES',
    ],
    "despacho": [
        r'DESPACHO',
        r'DECIS[ÃA]O',
        r'INTIMA[ÇC][ÃA]O',
    ],
    "contestacao": [
        r'CONTESTA[ÇC][ÃA]O',
        r'DEFESA',
    ],
}

# Patterns para campos-chave que variam entre TRTs
_FIELD_DETECTION_PATTERNS = {
    "reclamante": [
        (r'RECLAMANTE[:\s]+([A-ZÀ-Ú][A-ZÀ-Ú\s]{3,60})', "RECLAMANTE:"),
        (r'AUTOR[:\s]+([A-ZÀ-Ú][A-ZÀ-Ú\s]{3,60})', "AUTOR:"),
        (r'REQUERENTE[:\s]+([A-ZÀ-Ú][A-ZÀ-Ú\s]{3,60})', "REQUERENTE:"),
    ],
    "reclamada": [
        (r'RECLAMAD[AO][:\s]+([A-ZÀ-Ú][^\n]{3,80})', "RECLAMADA:"),
        (r'R[ÉE][:\s]+([A-ZÀ-Ú][^\n]{3,80})', "RÉ:"),
        (r'REQUERID[AO][:\s]+([A-ZÀ-Ú][^\n]{3,80})', "REQUERIDA:"),
    ],
    "endereco_pericia": [
        (r'comparecer\s+(?:na|no|em|ao)\s+endere[çc]o\s*:?\s*([^\n]{10,120})', "comparecer no endereço"),
        (r'per[ií]cia\s+(?:ser[aá]\s+)?realizada\s+(?:na|no|em)\s+([^\n]{10,120})', "perícia realizada em"),
        (r'local\s+da\s+per[ií]cia\s*:?\s*([^\n]{10,120})', "local da perícia:"),
        (r'endere[çc]o\s+para\s+(?:a\s+)?per[ií]cia\s*:?\s*([^\n]{10,120})', "endereço para perícia:"),
    ],
    "pedido": [
        (r'(?:pedido|objeto)\s+(?:de\s+)?(?:per[ií]cia\s+de\s+)?(insalubridade\s+e\s+periculosidade)', "INS+PER"),
        (r'(?:pedido|objeto)\s+(?:de\s+)?(?:per[ií]cia\s+de\s+)?(periculosidade)', "PER"),
        (r'(?:pedido|objeto)\s+(?:de\s+)?(?:per[ií]cia\s+de\s+)?(insalubridade)', "INS"),
    ],
    "vara": [
        (r'(\d{1,2}[ªaº]\s+Vara\s+do\s+Trabalho\s+de\s+[A-ZÀ-Ú][a-zà-ú\s]+)', "Nª Vara de X"),
        (r'(\d{1,2}[ªaº]\s+(?:Vara|VT)\s+(?:de|do)\s+[A-ZÀ-Ú][^\n]{3,40})', "Nª VT de X"),
        (r'(N[úu]cleo\s+de\s+Justi[çc]a\s+[^\n]{3,40})', "Núcleo de Justiça"),
    ],
}


def detect_sections(text):
    """Identifica quais seções estão presentes no texto do PDF."""
    found = {}
    text_upper = text[:50000]  # Limitar scan

    for section_name, patterns in _SECTION_PATTERNS.items():
        for pat in patterns:
            m = re.search(pat, text_upper, re.IGNORECASE)
            if m:
                found[section_name] = {
                    "pattern": pat,
                    "position": m.start(),
                    "match": m.group(0)[:60],
                }
                break

    return found


def detect_field_patterns(text):
    """Detecta quais patterns de campo funcionam neste texto."""
    found = {}

    for field_name, patterns in _FIELD_DETECTION_PATTERNS.items():
        for pat, label in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                found[field_name] = {
                    "pattern": pat,
                    "label": label,
                    "match": m.group(1)[:60] if m.lastindex else m.group(0)[:60],
                }
                break

    return found


def analyze_document(text, trt_code=None):
    """Analisa um documento e retorna estrutura detectada."""
    sections = detect_sections(text)
    fields = detect_field_patterns(text)

    return {
        "trt": trt_code,
        "sections": sections,
        "fields": fields,
        "text_length": len(text),
    }


# ============================================================
# GERAÇÃO DE PROFILE
# ============================================================

def generate_profile(analyses, trt_code):
    """Gera um TRT Profile a partir de múltiplas análises de documentos."""
    # Contar quais patterns aparecem mais
    section_counts = Counter()
    field_pattern_counts = {}
    vara_counts = Counter()

    for analysis in analyses:
        for sec_name in analysis.get("sections", {}):
            section_counts[sec_name] += 1

        for field_name, field_data in analysis.get("fields", {}).items():
            if field_name not in field_pattern_counts:
                field_pattern_counts[field_name] = Counter()
            field_pattern_counts[field_name][field_data["pattern"]] += 1

            if field_name == "vara" and field_data.get("match"):
                vara_counts[field_data["match"]] += 1

    # Selecionar patterns mais frequentes
    best_patterns = {}
    for field_name, pat_counts in field_pattern_counts.items():
        best_pat, count = pat_counts.most_common(1)[0]
        best_patterns[field_name] = best_pat

    # Determinar em quais seções cada campo aparece
    field_positions = {}
    for analysis in analyses:
        sections = analysis.get("sections", {})
        fields = analysis.get("fields", {})
        sec_positions = sorted(sections.items(), key=lambda x: x[1].get("position", 0))

        for field_name, field_data in fields.items():
            # Placeholder — em versão futura, calcular posição relativa
            if field_name not in field_positions:
                field_positions[field_name] = Counter()
            # Associar campo à seção mais próxima antes dele
            for sec_name, sec_data in sec_positions:
                field_positions[field_name][sec_name] += 1

    profile = {
        "trt": trt_code,
        "varas_conhecidas": [v for v, _ in vara_counts.most_common(20)],
        "patterns": best_patterns,
        "sections_detected": dict(section_counts),
        "field_positions": {
            k: dict(v.most_common(3)) for k, v in field_positions.items()
        },
        "learned_patterns": {},
        "confidence": min(len(analyses) / 20.0, 0.9),  # Até 0.9, precisa de validação
        "samples_analyzed": len(analyses),
        "corrections_applied": 0,
    }

    return profile


def normalizar_vara(vara_raw: str) -> str:
    """Normaliza nome da Vara para key consistente de agrupamento.

    Objetivo: produzir a MESMA key para variações da mesma vara:
      - "89ª Vara do Trabalho de São Paulo"  ─┐
      - "89ª de São Paulo"                    ├─→ "89a Vara Sao Paulo"
      - "89ª VT de São Paulo"                 ─┘

      - "1º Núcleo de Justiça"                ─→ "1o Nucleo"
      - "1º Núcleo de Justiça 4.0"            ─→ "1o Nucleo 4.0"
      - "AJUDE 4.0" / "Ajude 4.0"             ─→ "AJUDE 4.0"
    """
    if not vara_raw:
        return "default"
    vara = vara_raw.strip()

    # Rejeita raws suspeitos (texto longo = audiência colada como vara)
    if len(vara) > 120:
        return "default"

    # AJUDE 4.0
    if re.search(r'AJUDE', vara, re.IGNORECASE):
        return "AJUDE 4.0"

    # Núcleo 4.0
    m = re.match(r'(\d+)[ºo°]?\s*N[uú]cleo.*4\.0', vara, re.IGNORECASE)
    if m:
        return f"{m.group(1)}o Nucleo 4.0"

    # Núcleo (sem 4.0)
    m = re.match(r'(\d+)[ºo°]?\s*N[uú]cleo', vara, re.IGNORECASE)
    if m:
        return f"{m.group(1)}o Nucleo"

    # Nª [Vara|VT] [do Trabalho] [de Cidade]
    # Aceita formato curto "Nª de Cidade" (sem "Vara"/"VT" literal).
    # Exclui "Nª Região/Turma/Seção" (não são varas).
    m = re.match(r'(\d+)[ªaº]', vara)
    if m:
        num = m.group(1)
        # Filtro: rejeitar "2ª Região", "5ª Turma", "3ª Seção"
        if re.match(rf'^\s*{num}[ªaº]\s*(?:Regi[ãa]o|Turma|Se[çc][ãa]o)',
                    vara, re.IGNORECASE):
            pass  # cai para fallbacks abaixo
        else:
            cidade = _extract_cidade_from_vara(vara)
            key = f"{num}a Vara"
            if cidade:
                key += f" {cidade}"
            return key

    # Vara do Trabalho de Cidade (sem número)
    m = re.match(r'Vara\s+do\s+Trabalho\s+de\s+(.+)', vara, re.IGNORECASE)
    if m:
        cidade = _clean_cidade(m.group(1).strip())
        return f"Vara {cidade[:30]}"

    return vara[:30]


def _extract_cidade_from_vara(vara_raw: str) -> str:
    """Extrai nome da cidade do texto da vara. Retorna '' se não achar."""
    # "...de São Paulo" ou "...de São Paulo - SP" ou "...de Cajamar/SP"
    m = re.search(
        r'de\s+([A-ZÀ-Ú][A-Za-zÀ-úà-ü]+(?:\s+(?:de\s+|da\s+|do\s+|dos\s+|das\s+|e\s+)?[A-ZÀ-Ú]?[A-Za-zÀ-úà-ü]+)*)',
        vara_raw,
    )
    if not m:
        return ''
    return _clean_cidade(m.group(1).strip())


def _clean_cidade(cidade: str) -> str:
    """Normaliza string de cidade: remove sufixos (UF), acentos irrelevantes, espaços."""
    # Remove sufixos tipo "- SP", "/SP", ", SP"
    cidade = re.sub(r'\s*[\-,/]\s*[A-Z]{2}\s*$', '', cidade)
    # Remove "do Trabalho" se colar
    cidade = re.sub(r'\s+do\s+Trabalho.*$', '', cidade, flags=re.IGNORECASE)
    # Remove espaços múltiplos
    cidade = re.sub(r'\s+', ' ', cidade).strip()
    # Sem acentos na key, mas preserva title case
    import unicodedata
    nfd = unicodedata.normalize('NFD', cidade)
    cidade = ''.join(c for c in nfd if unicodedata.category(c) != 'Mn')
    return cidade


def register_vara_seen(trt_code: str, vara_raw: str) -> bool:
    """Registra que uma vara foi vista num processo do TRT.

    Operação leve: carrega o profile, adiciona a vara em `varas_conhecidas`
    (se ainda não estiver) e salva. Não regenera patterns nem confidence.

    Returns:
        True se uma nova vara foi adicionada, False se já conhecida.
    """
    if not trt_code or not vara_raw:
        return False

    vara_key = normalizar_vara(vara_raw)
    if vara_key == "default":
        return False

    profile = load_profile(trt_code) or {
        "trt": trt_code,
        "varas_conhecidas": [],
        "patterns": {},
        "learned_patterns": {},
        "vara_overrides": {},
        "context_patterns": {},
        "confidence": 0.0,
        "samples_analyzed": 0,
        "corrections_applied": 0,
    }

    varas = set(profile.get("varas_conhecidas", []))
    if vara_key in varas:
        return False

    varas.add(vara_key)
    profile["varas_conhecidas"] = sorted(varas)
    save_profile(trt_code, profile)
    return True


def load_extraction_config(trt_code: str, vara_nome: str = "") -> dict:
    """Carrega config de extração: TRT base + Vara overrides.

    Returns:
        dict com patterns, learned_patterns, overrides, context_patterns
    """
    profile = load_profile(trt_code)
    if not profile:
        return {}

    config = {
        "patterns": profile.get("patterns", {}),
        "learned_patterns": profile.get("learned_patterns", {}),
        "overrides": {},
        "context_patterns": {},
        "vara": normalizar_vara(vara_nome),
    }

    # Aplicar vara overrides
    vara_key = config["vara"]
    vara_data = profile.get("vara_overrides", {}).get(vara_key, {})
    if vara_data.get("overrides"):
        config["overrides"] = vara_data["overrides"]

    # Carregar context patterns para esta vara
    for campo, patterns in profile.get("context_patterns", {}).items():
        for p in patterns:
            ctx = p.get("context", {})
            ctx_vara = normalizar_vara(ctx.get("vara", ""))
            if not ctx_vara or ctx_vara == "default" or ctx_vara == vara_key:
                config["context_patterns"].setdefault(campo, []).append(p)

    return config


def load_profile(trt_code, cache={}):
    """Carrega TRT profile do Supabase com cache local."""
    if trt_code in cache:
        return cache[trt_code]

    data = get_trt_profile(trt_code)
    if data:
        profile = data.get("profile", {})
        cache[trt_code] = profile
        return profile

    return None


def save_profile(trt_code, profile):
    """Salva TRT profile no Supabase."""
    upsert_trt_profile(
        trt_code=trt_code,
        profile=profile,
        confidence=profile.get("confidence", 0.0),
        samples=profile.get("samples_analyzed", 0),
        corrections=profile.get("corrections_applied", 0),
    )
    # Invalidar cache
    load_profile.__defaults__[0].pop(trt_code, None)


def analyze_and_save(texts, trt_code):
    """Analisa textos de PDFs e salva/atualiza profile do TRT."""
    analyses = [analyze_document(t, trt_code) for t in texts]
    profile = generate_profile(analyses, trt_code)

    # Merge com profile existente se houver
    existing = load_profile(trt_code)
    if existing:
        # Manter learned_patterns do existente
        profile["learned_patterns"] = existing.get("learned_patterns", {})
        profile["corrections_applied"] = existing.get("corrections_applied", 0)
        profile["samples_analyzed"] += existing.get("samples_analyzed", 0)
        # Merge varas
        existing_varas = set(existing.get("varas_conhecidas", []))
        new_varas = set(profile.get("varas_conhecidas", []))
        profile["varas_conhecidas"] = sorted(existing_varas | new_varas)

    save_profile(trt_code, profile)
    print(f"  ✓ TRT Profile '{trt_code}' salvo ({profile['samples_analyzed']} amostras, "
          f"confidence={profile['confidence']:.2f})")
    return profile


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    if "--list" in sys.argv:
        profiles = _get("trt_profiles?select=trt_code,confidence,samples_analyzed,corrections_applied&order=trt_code")
        print("\nTRT Profiles:")
        print(f"  {'TRT':<10} {'Conf':>6} {'Amostras':>9} {'Correções':>10}")
        print("  " + "-" * 40)
        for p in profiles:
            print(f"  {p['trt_code']:<10} {p['confidence']:>6.2f} {p['samples_analyzed']:>9} {p['corrections_applied']:>10}")
    elif len(sys.argv) >= 2 and sys.argv[1].startswith("TRT"):
        trt_code = sys.argv[1]
        print(f"\nAnalisando {trt_code}...")
        profile = load_profile(trt_code)
        if profile:
            print(json.dumps(profile, indent=2, ensure_ascii=False))
        else:
            print(f"  Profile não encontrado para {trt_code}")
    else:
        print("Uso: python trt_profiler.py [TRT_CODE|--list]")
