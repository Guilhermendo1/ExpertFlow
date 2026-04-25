#!/usr/bin/env python3
"""
SmartFlow — Learning Loop: aprendizado contínuo com correções do usuário.

Detecta quando o usuário corrigiu dados no Supabase, analisa o padrão da
correção, gera regex candidatos, valida contra outros processos do mesmo
TRT e atualiza o TRT Profile.

Ciclo: Extração → Correção do Usuário → Detecção → Análise → Pattern → Validação → Profile

Uso:
    python learning_loop.py                    # Rodar ciclo completo para todos os TRTs
    python learning_loop.py --trt TRT2         # Apenas TRT2
    python learning_loop.py --dry-run          # Apenas detectar, sem aplicar
"""

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


from database.supabase_client import (
    _get, get_all_processos, get_corrections,
    save_extraction_correction, mark_correction_applied,
    get_trt_profile, upsert_trt_profile,
)
from extrator.trt_profiler import extract_trt_code, load_profile, save_profile


# ============================================================
# CAMPOS COMPARÁVEIS (extração vs Supabase)
# ============================================================

# Campos comparáveis por fase
# Formato: field_key: (chave no results.json, chave no Supabase)

# Fase 1-2: Extração — alinhado com selfhealing.COMPARE_FIELDS (18 campos)
#
# IMPORTANTE: campos em tabelas satélites NÃO estão aqui — precisam de join:
#   - reclamada / cnpj           → tabela `empresas`
#   - assistentes_tecnicos       → tabela `assistentes_tecnicos`
#   - advogados                  → tabela `advogados`
#   - quesitos                   → tabela `quesitos` (fase 3, abaixo)
#   - honorarios                 → tabela `honorarios` (fase 7, abaixo)
COMPARE_FIELDS_EXTRACAO = {
    # Identificação
    "numero":          ("Número do Processo", "numero_processo"),
    "vara":            ("Vara", "vara"),
    "juiz":            ("Juiz", "juiz"),
    "data_autuacao":   ("Data de Autuação", "data_autuacao"),
    # Partes (reclamante direto; reclamada vai para tabela empresas)
    "reclamante":      ("Reclamante", "reclamante_nome"),
    # Vínculo trabalhista
    "cargo":           ("Cargo", "cargo"),
    "cargo_2":         ("Cargo 2", "cargo_2"),
    "cargo_3":         ("Cargo 3", "cargo_3"),
    "data_admissao":   ("Data de Admissão", "data_admissao"),
    "data_demissao":   ("Data de Demissão", "data_demissao"),
    # Localização
    "cidade":          ("Cidade", "cidade"),
    "endereco":        ("Endereço para Perícia", "endereco_pericia"),
    # Objeto da perícia
    "pedido":          ("Pedido (Ata de Audiência)", "pedido"),
    "insalubridade":   ("Insalubridade", "insalubridade"),
    "periculosidade":  ("Periculosidade", "periculosidade"),
    "valor_causa":     ("Valor da Causa", "valor_causa"),
    # Audiência
    "data_audiencia":  ("Data da Audiência de Instrução", "data_audiencia_instrucao"),
    # Contatos
    "emails":          ("Emails", "emails"),
}

# Fase 7: Honorários (tabela honorarios, vinculado por processo_id)
COMPARE_FIELDS_HONORARIOS = {
    "honorarios_valor":     ("Honorários", "valor_arbitrado"),
    "honorarios_pagador":   ("Pagador Honorários", "pagador"),
    "honorarios_resultado": ("Resultado Perícia", "resultado_pericia"),
}

# Fase 3: Quesitos (tabela quesitos, vinculado por processo_id)
COMPARE_FIELDS_QUESITOS = {
    "quesitos_reclamante": ("Quesitos Reclamante", "quesitos_reclamante"),
    "quesitos_reclamada":  ("Quesitos Reclamada", "quesitos_reclamada"),
}

# Consolidado (retrocompatível)
COMPARE_FIELDS = {**COMPARE_FIELDS_EXTRACAO}


# ============================================================
# DETECÇÃO DE CORREÇÕES
# ============================================================

def _normalize(s):
    """Normaliza texto para comparação."""
    if not s:
        return ""
    return re.sub(r'\s+', ' ', str(s).strip().lower())


def _normalize_cargo(c):
    """Normaliza cargo para comparação: remove acentos, abreviações, case, sufixos."""
    if not c:
        return ""
    import unicodedata as _ud
    c = str(c).strip().lower()
    # Remover aspas e caracteres especiais
    c = c.replace('"', '').replace('"', '').replace('"', '').replace("'", '')
    # Remover acentos
    c = _ud.normalize('NFD', c)
    c = ''.join(ch for ch in c if _ud.category(ch) != 'Mn')
    # Expandir abreviações comuns
    c = re.sub(r'\baux\.?\b', 'auxiliar', c)
    c = re.sub(r'\btec\.?\b', 'tecnico', c)
    c = re.sub(r'\bop\.?\b', 'operador', c)
    c = re.sub(r'\badm\.?\b', 'administrativo', c)
    c = re.sub(r'\bprev\.?\b', 'prevencao', c)
    c = re.sub(r'\bsrviços\b', 'servicos', c)  # typo comum
    c = re.sub(r'\bjr\.?\b', 'junior', c)
    c = re.sub(r'\bsr\.?\b', 'senior', c)
    c = re.sub(r'\bpl\.?\b', 'pleno', c)
    # Remover sufixos de nível (I, II, III, A, B, C)
    c = re.sub(r'\s+[ivx]+$', '', c)
    c = re.sub(r'\s+[abc]$', '', c)
    c = re.sub(r'\s+\d+$', '', c)
    # Remover "na reclamada", "pela primeira reclamada", etc.
    c = re.sub(r'\s+(?:na|pela|pela\s+primeira)\s+reclamada.*', '', c)
    # Normalizar gênero (operadora→operador, chapeira→chapeiro)
    c = re.sub(r'(\w)ora\b', r'\1or', c)   # operadora→operador
    c = re.sub(r'(\w)eira\b', r'\1eiro', c) # chapeira→chapeiro
    c = re.sub(r'(\w)aria\b', r'\1ario', c) # escriturária→escriturário
    c = re.sub(r'(\w)ica\b', r'\1ico', c)   # técnica→técnico
    # Normalizar preposições e artigos
    c = re.sub(r'\s+de\s+', ' ', c)
    c = re.sub(r'\s+do\s+', ' ', c)
    c = re.sub(r'\s+da\s+', ' ', c)
    c = re.sub(r'\s+dos\s+', ' ', c)
    c = re.sub(r'\s+das\s+', ' ', c)
    c = re.sub(r'\s+e\s+', ' ', c)
    c = re.sub(r'\s+na\s+', ' ', c)
    c = re.sub(r'\s+no\s+', ' ', c)
    c = re.sub(r'[/\-]+', ' ', c)
    c = re.sub(r'\s+', ' ', c).strip()
    return c


def _parse_agents_set(s):
    """Converte string de agentes em set normalizado para comparação."""
    if not s:
        return set()
    s = str(s)
    # Normalizar separadores
    s = re.sub(r'\s*[\|;+]\s*', '|', s)
    s = re.sub(r'\s+e\s+', '|', s)
    s = re.sub(r'\s*,\s*', '|', s)
    parts = [p.strip().lower() for p in s.split('|') if p.strip()]
    # Normalizar nomes
    norm = set()
    for p in parts:
        p = re.sub(r'^agentes?\s+', '', p)
        p = re.sub(r'químicos?$', 'químico', p)
        p = re.sub(r'biológicos?$', 'biológico', p)
        p = re.sub(r'biológico\s+m[aá]ximo', 'biológico', p)
        p = re.sub(r'biologico', 'biológico', p)
        p = re.sub(r'quimico', 'químico', p)
        p = re.sub(r'químicos?\s*\([^)]*\)', 'químico', p)  # "Químico (semolin...)" → "químico"
        p = re.sub(r'ruídos?', 'ruído', p)
        p = re.sub(r'ruido', 'ruído', p)
        p = re.sub(r'radiações?\s+', 'radiação ', p)
        p = re.sub(r'radiação\s+ionizante', 'radiação ionizante', p)
        p = re.sub(r'^radiação$', 'radiação ionizante', p)  # "radiação" sem qualificador → ionizante
        p = re.sub(r'óleos?/graxas?', 'óleos/graxas', p)
        p = re.sub(r'\bóleo\s+mineral\b', 'óleos/graxas', p)
        p = re.sub(r'\bóleo\b', 'óleos/graxas', p)
        p = re.sub(r'\bgraxa\b', 'óleos/graxas', p)
        p = re.sub(r'\bpó\b', 'poeira', p)
        p = re.sub(r'\bmateriais$', 'materiais radioativos', p)  # "materiais" solto → radioativos
        # Remover parênteses com conteúdo descritivo (ex: "óleos/graxas)")
        p = re.sub(r'\)$', '', p).strip()
        if p and len(p) > 1:
            norm.add(p)
    return norm


def _normalize_date(d):
    """Normaliza data para YYYY-MM-DD para comparação justa."""
    if not d:
        return ''
    d = str(d).strip()
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', d)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r'^(\d{2})[./\-](\d{2})[./\-](\d{4})', d)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return d


def detect_corrections(results_data, supabase_processos):
    """Compara extração vs Supabase e detecta onde o usuário corrigiu.

    Uma correção é quando:
    - O extrator produziu valor X (ou vazio)
    - O Supabase tem valor Y (diferente de X)
    - O processo tem metadata de extração (não é upload Excel)

    Returns:
        list of dicts: [{numero_processo, trt_code, campo, valor_extraido, valor_corrigido}]
    """
    # Indexar Supabase por número
    sup_index = {}
    for p in supabase_processos:
        num = p.get("numero_processo", "")
        if num:
            sup_index[num] = p

    # Indexar extração por número
    ext_index = {}
    for r in results_data:
        num = r.get("Número do Processo", "")
        if num:
            ext_index[num] = r

    corrections = []

    for num, sup in sup_index.items():
        ext = ext_index.get(num)
        if not ext:
            continue  # Sem dados de extração para comparar

        trt_code = extract_trt_code(num) or "UNKNOWN"

        for field_key, (ext_key, sup_key) in COMPARE_FIELDS.items():
            ext_val = str(ext.get(ext_key, "") or "").strip()
            sup_val = str(sup.get(sup_key, "") or "").strip()

            if not sup_val:
                continue  # Supabase vazio — sem correção

            # Normalizar para comparação
            # Datas: normalizar formato antes de comparar (DD/MM/YYYY ↔ YYYY-MM-DD)
            # Inclui TODOS os campos de data do COMPARE_FIELDS_EXTRACAO.
            if field_key in ("data_admissao", "data_demissao",
                              "data_autuacao", "data_audiencia"):
                ext_norm = _normalize_date(ext_val)
                sup_norm = _normalize_date(sup_val)
                if ext_norm == sup_norm:
                    continue  # Mesma data, formato diferente
                # Continua para registrar como correção real

            # Agentes: normalizar separadores e nomes antes de comparar
            elif field_key in ("insalubridade", "periculosidade"):
                ext_set = _parse_agents_set(ext_val)
                sup_set = _parse_agents_set(sup_val)
                if ext_set == sup_set:
                    continue  # Mesmos agentes, separador diferente

            # Cargo: normalizar abreviações e acentos
            elif field_key in ("cargo", "cargo_2", "cargo_3"):
                ext_norm = _normalize_cargo(ext_val)
                sup_norm = _normalize_cargo(sup_val)
                if ext_norm == sup_norm:
                    continue

            # Valor da causa: comparar como número
            elif field_key == "valor_causa":
                try:
                    import re as _re
                    def _v(s):
                        s = _re.sub(r'[R$\s]', '', str(s or ''))
                        s = s.replace('.', '').replace(',', '.') if ',' in s and '.' in s else s.replace(',', '.')
                        return round(float(s), 2) if s else None
                    if _v(ext_val) == _v(sup_val):
                        continue
                except (ValueError, TypeError):
                    pass

            # Emails: comparar como conjunto
            elif field_key == "emails":
                import re as _re
                def _emset(s):
                    return {e.lower().strip() for e in _re.split(r'[;,\s]+', str(s or '')) if '@' in e}
                if _emset(ext_val) == _emset(sup_val):
                    continue

            # Número do processo: ignora pontuação
            elif field_key == "numero":
                import re as _re
                if _re.sub(r'[^\d]', '', str(ext_val or '')) == _re.sub(r'[^\d]', '', str(sup_val or '')):
                    continue

            # Vara: normalização forte (idem selfhealing)
            elif field_key == "vara":
                import re as _re
                def _nv(s):
                    s = _normalize(s)
                    s = _re.sub(r'[ªa]\s*vara\s+do\s+trabalho', 'vt', s)
                    s = _re.sub(r'[ªa]\s*vt', 'vt', s)
                    return s
                if _nv(ext_val) == _nv(sup_val):
                    continue

            else:
                ext_norm = _normalize(ext_val)
                sup_norm = _normalize(sup_val)

                if ext_norm == sup_norm:
                    continue  # Valores iguais
                if ext_norm and sup_norm in ext_norm:
                    continue  # Supabase é substring
                if ext_norm and ext_norm in sup_norm:
                    continue  # Parcial

            # Correção detectada — incluir contexto (Vara + Juiz)
            correction = {
                "numero_processo": num,
                "trt_code": trt_code,
                "campo": field_key,
                "valor_extraido": ext_val,
                "valor_corrigido": sup_val,
            }
            # Adicionar vara/juiz do Supabase
            vara = sup.get("vara", "")
            juiz = sup.get("juiz", "")
            if vara:
                correction["vara"] = vara
            if juiz:
                correction["juiz"] = juiz
            corrections.append(correction)

    return corrections


def detect_corrections_honorarios(results_data, supabase_honorarios):
    """Detecta correções em honorários (valor, pagador, resultado).

    Args:
        results_data: lista de results.json (com campos Honorários, Pagador, Resultado)
        supabase_honorarios: lista de dicts da tabela honorarios (processo_id, valor_arbitrado, etc.)

    Returns:
        list of correction dicts
    """
    # Indexar honorários por numero_processo
    hon_index = {}
    for h in supabase_honorarios:
        pid = h.get("processo_id", "")
        if pid:
            hon_index[pid] = h

    # Indexar extrações por número
    ext_index = {}
    for r in results_data:
        num = r.get("Número do Processo", "")
        if num:
            ext_index[num] = r

    corrections = []

    # Buscar processos que têm honorários no Supabase
    for pid, hon in hon_index.items():
        # Precisamos do numero_processo — buscar via processo_id
        # Por enquanto, usar os results que já têm o campo
        pass

    # Comparar campos de honorários dos results vs Supabase
    for num, ext in ext_index.items():
        ext_valor = ext.get("Honorários")
        ext_pagador = ext.get("Pagador Honorários", "")
        ext_resultado = ext.get("Resultado Perícia", "")

        if not ext_valor and not ext_pagador:
            continue  # Sem dados de honorários extraídos

        # Buscar correspondente no Supabase (via processos com honorarios)
        # Simplificação: comparar com o que está no processo
        procs = _get(f"processos?numero_processo=eq.{num}&select=id,honorarios,status_honorarios") or []
        if not procs:
            continue
        proc = procs[0]
        sup_valor = proc.get("honorarios")

        if ext_valor and sup_valor and float(ext_valor) != float(sup_valor):
            corrections.append({
                "numero_processo": num,
                "trt_code": extract_trt_code(num) or "UNKNOWN",
                "campo": "honorarios_valor",
                "valor_extraido": str(ext_valor),
                "valor_corrigido": str(sup_valor),
                "vara": proc.get("vara", ""),
            })

    return corrections


def detect_corrections_all(results_data, supabase_processos):
    """Detecta correções em TODAS as fases (extração + honorários).

    Returns:
        list of all corrections across all phases
    """
    # Fase 1-2: Extração
    corrections = detect_corrections(results_data, supabase_processos)

    # Fase 7: Honorários
    try:
        hon_corrections = detect_corrections_honorarios(results_data, [])
        corrections.extend(hon_corrections)
    except Exception:
        pass

    return corrections


# ============================================================
# GERAÇÃO DE PATTERNS
# ============================================================

def generate_pattern_for_correction(valor_corrigido, campo, pdf_text=None):
    """Tenta gerar regex que capturaria o valor correto no texto do PDF.

    Busca o valor corrigido no texto e extrai o contexto ao redor
    para criar um pattern reutilizável.
    """
    if not pdf_text or not valor_corrigido:
        return None

    # Escapar valor para busca literal
    escaped = re.escape(valor_corrigido)

    # Buscar no texto (case-insensitive)
    m = re.search(escaped, pdf_text, re.IGNORECASE)
    if not m:
        # Tentar busca fuzzy (palavras do valor)
        words = valor_corrigido.split()
        if len(words) >= 2:
            fuzzy_pat = r'\b' + r'\s+'.join(re.escape(w) for w in words) + r'\b'
            m = re.search(fuzzy_pat, pdf_text, re.IGNORECASE)

    if not m:
        return None

    # Extrair contexto (100 chars antes e depois)
    start = max(0, m.start() - 100)
    end = min(len(pdf_text), m.end() + 100)
    context = pdf_text[start:end]

    # Detectar padrão de contexto
    # Ex: "cargo de VALOR" → gera pattern r'cargo\s+de\s+([^\n,;]{3,60})'
    before = pdf_text[start:m.start()].strip()
    before_words = before.split()[-3:]  # Últimas 3 palavras antes

    pattern = None
    if before_words:
        prefix = r'\s+'.join(re.escape(w) for w in before_words)
        if campo in ("cargo", "cidade", "pedido"):
            pattern = f'{prefix}\\s+([^\\n,;]{{3,60}})'
        elif campo in ("data_admissao", "data_demissao"):
            pattern = f'{prefix}\\s+(\\d{{2}}[./]\\d{{2}}[./]\\d{{4}})'
        else:
            pattern = f'{prefix}\\s+([^\\n]{{5,120}})'

    return pattern


# ============================================================
# VALIDAÇÃO DE PATTERNS
# ============================================================

def validate_pattern(pattern, campo, trt_code, pdf_texts):
    """Testa um pattern contra textos de outros processos do mesmo TRT.

    Returns:
        float: taxa de sucesso (0.0 a 1.0)
    """
    if not pattern or not pdf_texts:
        return 0.0

    hits = 0
    total = 0
    compiled = re.compile(pattern, re.IGNORECASE)

    for text in pdf_texts:
        total += 1
        if compiled.search(text):
            hits += 1

    return hits / total if total > 0 else 0.0


# ============================================================
# APLICAR APRENDIZADO
# ============================================================

def apply_corrections_to_profile(corrections, trt_code, pdf_texts=None):
    """Analisa correções, gera patterns e atualiza o TRT Profile.

    Estratégia de escopo do pattern:
      1. Agrupa correções por (campo, vara_key).
      2. Se a concentração em 1 vara específica é alta (>60% das correções
         do campo vêm da mesma vara E >=3 correções), gera um pattern
         vara-scoped e salva em `vara_overrides[vara_key][campo]`.
      3. Caso contrário, salva em `learned_patterns[campo]` (TRT-global).

    Args:
        corrections: lista de correções (com opcional 'vara')
        trt_code: código do TRT
        pdf_texts: textos dos PDFs para validação

    Returns:
        dict: resumo do aprendizado (learned_global + vara_overrides)
    """
    from trt_profiler import normalizar_vara

    profile = load_profile(trt_code) or {
        "trt": trt_code,
        "patterns": {},
        "learned_patterns": {},
        "vara_overrides": {},
        "confidence": 0.0,
        "samples_analyzed": 0,
        "corrections_applied": 0,
    }

    learned = profile.get("learned_patterns", {})
    vara_overrides = profile.get("vara_overrides", {})
    applied_global = 0
    applied_vara = 0
    patterns_generated = 0

    # Agrupar correções por campo e calcular concentração por vara
    by_campo = defaultdict(list)
    for c in corrections:
        by_campo[c["campo"]].append(c)

    for campo, campo_corrections in by_campo.items():
        total = len(campo_corrections)
        # Distribuição por vara
        by_vara = defaultdict(list)
        for c in campo_corrections:
            vara_key = normalizar_vara(c.get("vara", ""))
            by_vara[vara_key].append(c)

        # Concentração: vara com >=60% E >=3 correções do campo → vara-scoped
        top_vara = max(by_vara.items(), key=lambda x: len(x[1])) if by_vara else (None, [])
        top_vara_key, top_vara_corrs = top_vara
        concentration = (len(top_vara_corrs) / total) if total > 0 else 0

        vara_scoped = (
            top_vara_key
            and top_vara_key != "default"
            and len(top_vara_corrs) >= 3
            and concentration >= 0.60
        )

        scope_label = f"vara={top_vara_key}" if vara_scoped else "TRT-global"
        print(f"  📝 {campo}: {total} correções → escopo: {scope_label}")

        # Gera pattern da correção mais frequente
        corrs_to_use = top_vara_corrs if vara_scoped else campo_corrections

        for corr in corrs_to_use:
            pattern = None
            if pdf_texts:
                pattern = generate_pattern_for_correction(
                    corr["valor_corrigido"], campo,
                    pdf_texts.get(corr["numero_processo"], ""),
                )

            if pattern:
                patterns_generated += 1
                validation_rate = 0.0
                if pdf_texts:
                    other_texts = [t for n, t in pdf_texts.items()
                                   if n != corr["numero_processo"]]
                    validation_rate = validate_pattern(
                        pattern, campo, trt_code, other_texts[:10]
                    )

                if validation_rate >= 0.3:
                    pattern_entry = {
                        "pattern": pattern,
                        "source": corr["numero_processo"],
                        "validation_rate": round(validation_rate, 2),
                        "exemplo": corr["valor_corrigido"][:60],
                    }
                    if vara_scoped:
                        vara_entry = vara_overrides.setdefault(top_vara_key, {"overrides": {}})
                        vara_entry.setdefault("overrides", {}).setdefault(campo, []).append(pattern_entry)
                        applied_vara += 1
                        print(f"    ✓ Vara-scoped pattern ({top_vara_key}, validação {validation_rate:.0%})")
                    else:
                        learned.setdefault(campo, []).append(pattern_entry)
                        applied_global += 1
                        print(f"    ✓ TRT-global pattern (validação {validation_rate:.0%})")
                else:
                    print(f"    ⚠ Validação baixa ({validation_rate:.0%})")

            # Registrar correção no Supabase
            save_extraction_correction(
                numero_processo=corr["numero_processo"],
                trt_code=trt_code,
                campo=campo,
                valor_extraido=corr["valor_extraido"],
                valor_corrigido=corr["valor_corrigido"],
                pattern_gerado=pattern,
            )

    # Persistir
    profile["learned_patterns"] = learned
    profile["vara_overrides"] = vara_overrides
    total_applied = applied_global + applied_vara
    profile["corrections_applied"] = profile.get("corrections_applied", 0) + total_applied

    # Recalcular confidence
    if profile.get("samples_analyzed", 0) > 0:
        correction_ratio = len(corrections) / profile["samples_analyzed"]
        profile["confidence"] = max(0.1, min(0.95,
            profile.get("confidence", 0.5) * (1 - correction_ratio * 0.5)
            + total_applied * 0.02
        ))

    save_profile(trt_code, profile)

    return {
        "trt_code": trt_code,
        "corrections_detected": len(corrections),
        "patterns_generated": patterns_generated,
        "patterns_applied_global": applied_global,
        "patterns_applied_vara": applied_vara,
        "vara_overrides_count": sum(
            len(v.get("overrides", {})) for v in vara_overrides.values()
        ),
        "confidence": profile["confidence"],
    }


# ============================================================
# CICLO COMPLETO
# ============================================================

def run_learning(trt_filter=None, dry_run=False):
    """Executa ciclo completo de aprendizado.

    1. Carrega dados de extração e do Supabase
    2. Detecta correções do usuário
    3. Gera e valida patterns
    4. Atualiza TRT Profiles
    """
    print("\n🧠 SmartFlow Learning Loop — Iniciando...")
    print("=" * 60)

    # Carregar resultados de extração
    results_path = Path(__file__).resolve().parent / "Dados" / "json" / "results.json"
    if not results_path.exists():
        print(f"❌ Arquivo não encontrado: {results_path}")
        return None

    with open(results_path, 'r', encoding='utf-8') as f:
        results_data = json.load(f)
    print(f"📄 {len(results_data)} processos extraídos")

    # Carregar dados do Supabase
    print("🌐 Buscando dados do Supabase...")
    supabase_processos = get_all_processos(limit=2000)
    print(f"🗃️  {len(supabase_processos)} processos no Supabase")

    # Detectar correções
    print("\n🔍 Detectando correções do usuário...")
    all_corrections = detect_corrections(results_data, supabase_processos)

    if not all_corrections:
        print("  ✅ Nenhuma correção detectada — extração alinhada com Supabase")
        return {"total_corrections": 0}

    # Agrupar por TRT
    by_trt = defaultdict(list)
    for c in all_corrections:
        by_trt[c["trt_code"]].append(c)

    print(f"\n📊 {len(all_corrections)} correções detectadas em {len(by_trt)} TRTs:")
    for trt, corrs in sorted(by_trt.items()):
        campos = Counter(c["campo"] for c in corrs)
        print(f"  {trt}: {len(corrs)} correções — {dict(campos)}")

    if dry_run:
        print("\n⏸ Dry-run: nenhuma alteração aplicada")
        return {"total_corrections": len(all_corrections), "by_trt": {k: len(v) for k, v in by_trt.items()}}

    # Carregar PDF texts para gerar e validar patterns
    print("\n📂 Carregando textos para geração de patterns...")
    txt_dir = Path(__file__).resolve().parent / "Dados" / "txt"
    pdf_texts = {}
    if txt_dir.exists():
        # Mapeia numero_processo -> texto. Tolerante a sufixos -1, -2.
        for c in all_corrections:
            num = c.get("numero_processo", "")
            if not num or num in pdf_texts:
                continue
            # Tentar nome exato primeiro
            for candidate in [
                f"Processo_{num}.txt",
                f"Processo_{num}-1.txt",
                f"Processo_{num}-2.txt",
            ]:
                p = txt_dir / candidate
                if p.exists():
                    try:
                        pdf_texts[num] = p.read_text(errors='ignore')
                        break
                    except OSError:
                        pass
        print(f"  {len(pdf_texts)} textos carregados (de {len(all_corrections)} correções)")
    else:
        print(f"  ⚠ Diretório {txt_dir} não existe — patterns não serão gerados")

    # Aplicar aprendizado por TRT
    print("\n📚 Aplicando aprendizado...")
    results = {}
    for trt_code, trt_corrections in sorted(by_trt.items()):
        if trt_filter and trt_code != trt_filter:
            continue
        print(f"\n── {trt_code} ({len(trt_corrections)} correções) ──")
        result = apply_corrections_to_profile(
            trt_corrections, trt_code, pdf_texts=pdf_texts
        )
        results[trt_code] = result

    # Resumo
    total_applied = sum(r.get("patterns_applied", 0) for r in results.values())
    print(f"\n{'=' * 60}")
    print(f"✅ Learning Loop concluído")
    print(f"   Correções detectadas: {len(all_corrections)}")
    print(f"   Patterns aplicados:   {total_applied}")
    print(f"   TRTs atualizados:     {len(results)}")

    return {
        "total_corrections": len(all_corrections),
        "total_patterns_applied": total_applied,
        "by_trt": results,
    }


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    trt_filter = None
    dry_run = "--dry-run" in sys.argv

    for arg in sys.argv[1:]:
        if arg == "--trt" and sys.argv.index(arg) + 1 < len(sys.argv):
            trt_filter = sys.argv[sys.argv.index(arg) + 1]
        elif arg.startswith("TRT"):
            trt_filter = arg

    run_learning(trt_filter=trt_filter, dry_run=dry_run)
