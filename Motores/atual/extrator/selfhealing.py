#!/usr/bin/env python3
"""
SmartFlow — Self-Healing: rotina de auto-otimização contínua do extrator.

Compara resultados extraídos vs dados validados no Supabase,
detecta padrões de erro, gera relatórios e sugere atualizações.

Uso:
    python selfhealing.py                  # Compara results.json vs Supabase
    python selfhealing.py --verbose        # Mostra detalhes de cada divergência
    python selfhealing.py --suggest        # Gera sugestões de atualização
    python selfhealing.py --history        # Mostra evolução de acurácia
"""

import json
import os
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

# ── Paths ──
_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent.parent  # SmartFlow - Claude Code/
_DADOS_DIR = _PROJECT_ROOT / 'Dados'
_QUALITY_DIR = _DADOS_DIR / 'quality'
_RESULTS_PATH = _DADOS_DIR / 'json' / 'results.json'

# Adicionar database ao path para importar supabase_client
sys.path.insert(0, str(_SCRIPT_DIR.parent / 'database'))
from supabase_client import get_all_processos, get_processo


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def _normalize_text(s):
    """Normaliza texto para comparação: lowercase, sem acentos extras, strip."""
    if not s:
        return ''
    s = str(s).strip().lower()
    s = re.sub(r'\s+', ' ', s)
    return s


def _normalize_agent(name):
    """Normaliza nomes de agentes para comparação."""
    AGENT_ALIASES = {
        'agentes químicos': 'químico',
        'agentes biológicos': 'biológico',
        'químicos': 'químico',
        'biológicos': 'biológico',
        'biologico': 'biológico',
        'quimico': 'químico',
        'biológico máximo': 'biológico',
        'radiações não ionizantes': 'radiação não ionizante',
        'radiações ionizantes': 'radiação ionizante',
        'radiação ionizante/radioativa': 'radiação ionizante',
        'radiações ionizantes/radioativas': 'radiação ionizante',
        'segurança pessoal/patrimonial': 'segurança pessoal',
        'óleos/graxas': 'óleos/graxas',
        'inflamáveis': 'inflamável',
    }
    name_lower = _normalize_text(name)
    return AGENT_ALIASES.get(name_lower, name_lower)


def _parse_agents(agent_str):
    """Converte string pipe/vírgula/e-separated em set normalizado de agentes."""
    if not agent_str:
        return set()
    s = str(agent_str)
    # Normalizar separadores: pipe, vírgula, ponto e vírgula, " e ", " + "
    s = re.sub(r'\s*\|\s*', '|', s)
    s = re.sub(r'\s*;\s*', '|', s)
    s = re.sub(r'\s*\+\s*', '|', s)
    # " e " como separador (mas não dentro de palavras)
    s = re.sub(r'\s+e\s+', '|', s)
    # Vírgula como separador (cuidado com "Embu das Artes, SP")
    s = re.sub(r'\s*,\s*', '|', s)
    agents = [a.strip() for a in s.split('|') if a.strip()]
    return {_normalize_agent(a) for a in agents}


# ============================================================
# COMPARAÇÃO
# ============================================================

# Campos a comparar: (nome_extrator, nome_supabase)
COMPARE_FIELDS = {
    'cargo':          ('Cargo', 'cargo'),
    'insalubridade':  ('Insalubridade', 'insalubridade'),
    'periculosidade': ('Periculosidade', 'periculosidade'),
    'cidade':         ('Cidade', 'cidade'),
    'endereco':       ('Endereço para Perícia', 'endereco_pericia'),
    'data_admissao':  ('Data de Admissão', 'data_admissao'),
    'data_demissao':  ('Data de Demissão', 'data_demissao'),
}


def _normalize_date(d):
    """Normaliza data para YYYY-MM-DD para comparação justa.
    Aceita: DD/MM/YYYY, YYYY-MM-DD, DD-MM-YYYY, DD.MM.YYYY."""
    if not d:
        return ''
    d = str(d).strip()
    # Já em ISO
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', d)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # DD/MM/YYYY ou DD-MM-YYYY ou DD.MM.YYYY
    m = re.match(r'^(\d{2})[./\-](\d{2})[./\-](\d{4})', d)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return d


def _normalize_endereco(e):
    """Normaliza endereço para comparação: remove nº, complemento, CEP variações."""
    if not e:
        return ''
    e = str(e).strip().lower()
    # Remover CEP (vários formatos)
    e = re.sub(r'\s*[-–]?\s*cep\s*:?\s*\d{5}-?\d{3}', '', e)
    e = re.sub(r'\bcep\s*:?\s*\d[\d.\-]+', '', e)
    e = re.sub(r',?\s*\d{5}-?\d{3}\s*$', '', e)
    # Normalizar "nº" / "n." / "número" / "n "
    e = re.sub(r'\bn[ºo°.]?\s+', '', e)
    # "Rua Avenida" → "Av."
    e = re.sub(r'\brua\s+avenida\b', 'av', e)
    e = re.sub(r'\bavenida\b', 'av', e)
    e = re.sub(r'\bav\.?\b', 'av', e)
    e = re.sub(r'\brodovia\b', 'rod', e)
    e = re.sub(r'\brod\.?\b', 'rod', e)
    # Remover pontuação, traços e espaços extras
    e = re.sub(r'[,;.]+', ' ', e)
    e = re.sub(r'\s*[-–/]\s*', ' ', e)
    e = re.sub(r'\s+', ' ', e).strip()
    # Truncar a 50 chars para comparar só a parte principal
    return e[:50]


def compare_field(ext_val, sup_val, field_key):
    """Compara um campo extraído vs Supabase. Retorna (status, detalhes)."""
    ext_norm = _normalize_text(ext_val)
    sup_norm = _normalize_text(sup_val)

    if not ext_norm and not sup_norm:
        return 'both_empty', None
    if not sup_norm:
        return 'extra', None  # Extrator tem, Supabase não
    if not ext_norm:
        return 'missing', None  # Supabase tem, extrator não

    # Comparação especial para datas (formato DD/MM/YYYY vs YYYY-MM-DD)
    if field_key in ('data_admissao', 'data_demissao'):
        ext_date = _normalize_date(ext_val)
        sup_date = _normalize_date(sup_val)
        if ext_date == sup_date:
            return 'match', None
        if ext_date and sup_date:
            return 'error', None
        return 'missing' if not ext_date else 'extra', None

    # Comparação especial para agentes (pipe/vírgula/e-separated)
    if field_key in ('insalubridade', 'periculosidade'):
        ext_set = _parse_agents(ext_val)
        sup_set = _parse_agents(sup_val)
        if ext_set == sup_set:
            return 'match', None
        overlap = ext_set & sup_set
        if overlap:
            return 'partial', {
                'extrator_extra': ext_set - sup_set,
                'supabase_extra': sup_set - ext_set,
                'common': overlap,
            }
        return 'error', {
            'extrator': ext_set,
            'supabase': sup_set,
        }

    # Comparação especial para endereço (normalizar formatação)
    if field_key == 'endereco':
        ext_end = _normalize_endereco(ext_val)
        sup_end = _normalize_endereco(sup_val)
        if ext_end == sup_end:
            return 'match', None
        # Comparar primeiras palavras (rua + número) — formatação varia
        ext_words = ext_end.split()[:4]
        sup_words = sup_end.split()[:4]
        if ext_words and sup_words and ext_words[:2] == sup_words[:2]:
            return 'partial', None

    # Comparação de texto genérica
    if ext_norm == sup_norm:
        return 'match', None
    if ext_norm in sup_norm or sup_norm in ext_norm:
        return 'partial', None
    return 'error', None


def compare_processo(extracted, supabase_data):
    """Compara todos os campos de um processo. Retorna lista de divergências."""
    divergencias = []
    for field_key, (ext_key, sup_key) in COMPARE_FIELDS.items():
        ext_val = extracted.get(ext_key, '') or ''
        sup_val = supabase_data.get(sup_key, '') or ''

        status, details = compare_field(ext_val, sup_val, field_key)

        if status in ('error', 'partial', 'missing'):
            divergencias.append({
                'campo': field_key,
                'extrator': str(ext_val),
                'supabase': str(sup_val),
                'tipo': status,
                'detalhes': details,
            })

    return divergencias


# ============================================================
# ANÁLISE DE PADRÕES
# ============================================================

def detect_patterns(all_divergencias):
    """Agrupa divergências e detecta padrões recorrentes."""
    patterns = {
        'bad_cargo_words_candidates': Counter(),
        'alias_candidates': {},       # bairro → cidade correta
        'false_positive_agents': Counter(),
        'missing_agents': Counter(),
        'cargo_errors': [],           # lista de (extrator, supabase) para análise
        'field_error_counts': Counter(),
    }

    for div in all_divergencias:
        patterns['field_error_counts'][div['campo']] += 1

        if div['campo'] == 'cargo' and div['tipo'] == 'error':
            ext = div['extrator'].strip()
            sup = div['supabase'].strip()
            patterns['cargo_errors'].append((ext, sup))
            # Palavras do cargo errado → candidatas a BAD_CARGO_WORDS
            for word in ext.lower().split():
                if len(word) > 2:  # Ignorar preposições
                    patterns['bad_cargo_words_candidates'][word] += 1

        elif div['campo'] == 'cidade' and div['tipo'] == 'error':
            ext = div['extrator'].strip()
            sup = div['supabase'].strip()
            if ext and sup:
                patterns['alias_candidates'][ext] = sup

        elif div['campo'] in ('insalubridade', 'periculosidade'):
            if div['detalhes']:
                if 'extrator_extra' in div['detalhes']:
                    for fp in div['detalhes']['extrator_extra']:
                        patterns['false_positive_agents'][fp] += 1
                if 'supabase_extra' in div['detalhes']:
                    for fn in div['detalhes']['supabase_extra']:
                        patterns['missing_agents'][fn] += 1
                elif 'extrator' in div['detalhes']:
                    for fp in div['detalhes']['extrator']:
                        patterns['false_positive_agents'][fp] += 1
                    for fn in div['detalhes']['supabase']:
                        patterns['missing_agents'][fn] += 1

    return patterns


# ============================================================
# RELATÓRIO
# ============================================================

def generate_report(results_data, supabase_processos, verbose=False):
    """Gera relatório completo de qualidade."""
    # Indexar Supabase por número do processo
    sup_index = {}
    for p in supabase_processos:
        num = p.get('numero_processo', '')
        if num:
            sup_index[num] = p

    # Comparar cada processo
    all_divergencias = []
    stats = {
        'total_processos': 0,
        'processos_comparados': 0,
        'processos_sem_match': 0,
        'total_campos': 0,
        'match': 0,
        'partial': 0,
        'error': 0,
        'missing': 0,
        'extra': 0,
    }

    for ext in results_data:
        num = ext.get('Número do Processo', '')
        if not num:
            continue
        stats['total_processos'] += 1

        sup = sup_index.get(num)
        if not sup:
            stats['processos_sem_match'] += 1
            continue

        stats['processos_comparados'] += 1

        for field_key, (ext_key, sup_key) in COMPARE_FIELDS.items():
            ext_val = ext.get(ext_key, '') or ''
            sup_val = sup.get(sup_key, '') or ''

            if not ext_val and not sup_val:
                continue  # Ambos vazios, não conta

            stats['total_campos'] += 1
            status, details = compare_field(ext_val, sup_val, field_key)
            stats[status] = stats.get(status, 0) + 1

            if status in ('error', 'partial', 'missing'):
                div = {
                    'processo': num,
                    'campo': field_key,
                    'extrator': str(ext_val),
                    'supabase': str(sup_val),
                    'tipo': status,
                    'detalhes': details,
                }
                all_divergencias.append(div)

                if verbose:
                    emoji = '❌' if status == 'error' else '⚠️' if status == 'partial' else '📭'
                    print(f"  {emoji} [{num[:20]}] {field_key}: "
                          f"'{ext_val[:40]}' vs '{sup_val[:40]}'")

    # Métricas
    total_comparable = stats['match'] + stats['partial'] + stats['error'] + stats['missing']
    accuracy_exact = (stats['match'] / total_comparable * 100) if total_comparable else 0
    accuracy_partial = ((stats['match'] + stats['partial']) / total_comparable * 100) if total_comparable else 0

    # Detectar padrões
    patterns = detect_patterns(all_divergencias)

    report = {
        'timestamp': datetime.now().isoformat(),
        'stats': stats,
        'accuracy_exact': round(accuracy_exact, 1),
        'accuracy_with_partial': round(accuracy_partial, 1),
        'total_comparable_fields': total_comparable,
        'divergencias': all_divergencias,
        'patterns': {
            'field_error_counts': dict(patterns['field_error_counts']),
            'bad_cargo_words_candidates': dict(patterns['bad_cargo_words_candidates'].most_common(20)),
            'alias_candidates': patterns['alias_candidates'],
            'false_positive_agents': dict(patterns['false_positive_agents'].most_common(10)),
            'missing_agents': dict(patterns['missing_agents'].most_common(10)),
            'cargo_errors': patterns['cargo_errors'][:20],
        },
    }

    return report


def generate_suggestions(patterns):
    """Gera sugestões acionáveis baseadas nos padrões detectados."""
    suggestions = []

    # BAD_CARGO_WORDS: palavras com >= 2 ocorrências em cargos errados
    bad_words = patterns.get('bad_cargo_words_candidates', {})
    for word, count in sorted(bad_words.items(), key=lambda x: -x[1]):
        if count >= 2:
            suggestions.append({
                'tipo': 'BAD_CARGO_WORDS',
                'acao': 'adicionar',
                'valor': word,
                'ocorrencias': count,
                'prioridade': 'alta' if count >= 3 else 'média',
            })

    # _ALIAS: bairros detectados como cidade
    alias_cands = patterns.get('alias_candidates', {})
    for bairro, cidade in alias_cands.items():
        suggestions.append({
            'tipo': '_ALIAS',
            'acao': 'adicionar',
            'valor': f'{bairro} → {cidade}',
            'ocorrencias': 1,
            'prioridade': 'média',
        })

    # Agentes falso positivo recorrentes
    fp_agents = patterns.get('false_positive_agents', {})
    for agent, count in sorted(fp_agents.items(), key=lambda x: -x[1]):
        if count >= 2:
            suggestions.append({
                'tipo': 'FILTRO_AGENTE',
                'acao': 'restringir',
                'valor': agent,
                'ocorrencias': count,
                'prioridade': 'alta' if count >= 3 else 'média',
            })

    # Agentes faltando
    missing = patterns.get('missing_agents', {})
    for agent, count in sorted(missing.items(), key=lambda x: -x[1]):
        if count >= 2:
            suggestions.append({
                'tipo': 'AGENTE_FALTANDO',
                'acao': 'adicionar detecção',
                'valor': agent,
                'ocorrencias': count,
                'prioridade': 'alta' if count >= 3 else 'média',
            })

    return suggestions


# ============================================================
# HISTÓRICO
# ============================================================

def save_report(report):
    """Salva relatório e atualiza histórico de acurácia."""
    _QUALITY_DIR.mkdir(parents=True, exist_ok=True)

    # Salvar relatório completo
    date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
    report_path = _QUALITY_DIR / f'selfhealing_report_{date_str}.json'

    # Serializar sets para listas (JSON não suporta sets)
    def _serialize(obj):
        if isinstance(obj, set):
            return sorted(list(obj))
        raise TypeError(f'Object of type {type(obj)} is not JSON serializable')

    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2, default=_serialize)

    # Atualizar histórico CSV
    history_path = _QUALITY_DIR / 'accuracy_history.csv'
    write_header = not history_path.exists()
    with open(history_path, 'a', encoding='utf-8') as f:
        if write_header:
            f.write('data,processos_comparados,campos_comparados,acuracia_exata,acuracia_parcial,erros,parciais\n')
        stats = report['stats']
        f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M')},"
                f"{stats['processos_comparados']},"
                f"{report['total_comparable_fields']},"
                f"{report['accuracy_exact']},"
                f"{report['accuracy_with_partial']},"
                f"{stats.get('error', 0)},"
                f"{stats.get('partial', 0)}\n")

    print(f"\n📁 Relatório salvo: {report_path}")
    print(f"📊 Histórico atualizado: {history_path}")
    return report_path


def compare_advogados_assistentes(extracted_results, verbose=False):
    """Compara advogados/assistentes extraídos vs Supabase.
    Retorna métricas de cobertura."""
    try:
        from supabase_client import _get
    except ImportError:
        return {}

    stats = {
        'processos_com_advogados_extraidos': 0,
        'processos_com_advogados_supabase': 0,
        'advogados_extraidos': 0,
        'advogados_supabase': 0,
        'assistentes_extraidos': 0,
        'assistentes_supabase': 0,
    }

    for ext in extracted_results:
        num = ext.get('Número do Processo', '')
        if not num:
            continue

        advs = ext.get('Advogados', [])
        asts = ext.get('Assistentes Técnicos', [])

        if advs:
            stats['processos_com_advogados_extraidos'] += 1
            stats['advogados_extraidos'] += len(advs)
        stats['assistentes_extraidos'] += len(asts)

    # Contar no Supabase
    total_adv_sup = len(_get('advogados?select=id&limit=2000'))
    total_ast_sup = len(_get('assistentes_tecnicos?select=id&limit=500'))
    total_vinculos_adv = len(_get('processo_advogados?select=id&limit=5000'))
    total_vinculos_ast = len(_get('processo_assistentes?select=id&limit=500'))

    stats['advogados_supabase'] = total_adv_sup
    stats['assistentes_supabase'] = total_ast_sup
    stats['vinculos_advogados'] = total_vinculos_adv
    stats['vinculos_assistentes'] = total_vinculos_ast

    print(f"\n📋 ADVOGADOS E ASSISTENTES")
    print(f"  Advogados no catálogo:     {total_adv_sup}")
    print(f"  Vínculos advogado↔proc:    {total_vinculos_adv}")
    print(f"  Assistentes no catálogo:   {total_ast_sup}")
    print(f"  Vínculos assistente↔proc:  {total_vinculos_ast}")

    # Verificar advogados com dados completos
    com_oab = len(_get('advogados?select=id&oab=not.is.null&oab=neq.&limit=2000'))
    com_email = len(_get('advogados?select=id&email=not.is.null&email=neq.&limit=2000'))
    com_tel = len(_get('advogados?select=id&telefone=not.is.null&telefone=neq.&limit=2000'))
    print(f"  Com OAB:      {com_oab}/{total_adv_sup} ({com_oab*100//max(total_adv_sup,1)}%)")
    print(f"  Com email:    {com_email}/{total_adv_sup} ({com_email*100//max(total_adv_sup,1)}%)")
    print(f"  Com telefone: {com_tel}/{total_adv_sup} ({com_tel*100//max(total_adv_sup,1)}%)")

    return stats


def show_history():
    """Mostra evolução de acurácia ao longo do tempo."""
    history_path = _QUALITY_DIR / 'accuracy_history.csv'
    if not history_path.exists():
        print("❌ Nenhum histórico encontrado. Rode o self-healing primeiro.")
        return

    print("\n📈 Evolução de Acurácia")
    print("=" * 80)
    with open(history_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line.startswith('data'):
                print(f"{'Data':<20} {'Proc':>5} {'Campos':>7} {'Exata%':>7} {'Parcial%':>8} {'Erros':>6} {'Parc':>5}")
                print("-" * 80)
            else:
                parts = line.split(',')
                if len(parts) >= 7:
                    print(f"{parts[0]:<20} {parts[1]:>5} {parts[2]:>7} {parts[3]:>7} {parts[4]:>8} {parts[5]:>6} {parts[6]:>5}")


# ============================================================
# MAIN — run_selfhealing()
# ============================================================

def run_selfhealing(extracted_results=None, dry_run=True, verbose=False,
                     min_hours=48, auto_mode=False):
    """
    Executa o ciclo completo de self-healing.

    Args:
        extracted_results: lista de dicts extraídos (ou None para carregar de results.json)
        dry_run: se True, só sugere; se False, aplicaria atualizações
        verbose: mostrar detalhes de cada divergência
        min_hours: mínimo de horas desde a extração para considerar (default: 48h)
        auto_mode: se True, filtra apenas processos com min_hours+ desde criação

    Returns:
        dict com relatório completo
    """
    print("\n🔄 SmartFlow Self-Healing — Iniciando análise...")
    print("=" * 60)

    # 1. Carregar dados extraídos
    if extracted_results is None:
        if not _RESULTS_PATH.exists():
            print(f"❌ Arquivo de resultados não encontrado: {_RESULTS_PATH}")
            return None
        with open(_RESULTS_PATH, 'r', encoding='utf-8') as f:
            extracted_results = json.load(f)
    print(f"📄 {len(extracted_results)} processos extraídos carregados")

    # Filtro de maturidade: apenas processos com 48h+ no Supabase
    # (dá tempo ao perito para revisar e corrigir)
    if auto_mode and min_hours > 0:
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) - timedelta(hours=min_hours)
        cutoff_iso = cutoff.strftime('%Y-%m-%dT%H:%M:%S')
        try:
            mature = _get(f"processos?select=numero_processo&created_at=lt.{cutoff_iso}&limit=5000")
            mature_nums = {p['numero_processo'] for p in mature}
            before = len(extracted_results)
            extracted_results = [r for r in extracted_results
                                 if r.get('Número do Processo', '') in mature_nums]
            filtered = before - len(extracted_results)
            if filtered:
                print(f"⏳ Filtro {min_hours}h: {filtered} processos recentes ignorados "
                      f"(aguardando revisão do perito)")
        except Exception:
            pass  # Se falhar, processar todos

    if not extracted_results:
        print("  Nenhum processo maduro para análise. Aguardar revisão do perito.")
        return None

    # 2. Buscar dados validados do Supabase
    print("🌐 Buscando dados do Supabase...")
    supabase_processos = get_all_processos(limit=2000)
    print(f"🗃️  {len(supabase_processos)} processos no Supabase")

    # 3. Comparar e gerar relatório
    print("\n🔍 Comparando campos...")
    report = generate_report(extracted_results, supabase_processos, verbose=verbose)

    # 4. Mostrar resumo
    stats = report['stats']
    print(f"\n{'=' * 60}")
    print(f"📊 RESUMO DE QUALIDADE")
    print(f"{'=' * 60}")
    print(f"  Processos extraídos:   {stats['total_processos']}")
    print(f"  Processos comparados:  {stats['processos_comparados']}")
    print(f"  Sem match no Supabase: {stats['processos_sem_match']}")
    print(f"  Campos comparados:     {report['total_comparable_fields']}")
    print(f"  ✅ Corretos:           {stats.get('match', 0)}")
    print(f"  ⚠️  Parciais:           {stats.get('partial', 0)}")
    print(f"  ❌ Erros:              {stats.get('error', 0)}")
    print(f"  📭 Faltando:           {stats.get('missing', 0)}")
    print(f"  📊 Acurácia exata:     {report['accuracy_exact']}%")
    print(f"  📊 Acurácia parcial:   {report['accuracy_with_partial']}%")

    # 5. Erros por campo
    field_counts = report['patterns']['field_error_counts']
    if field_counts:
        print(f"\n📋 Erros por campo:")
        for field, count in sorted(field_counts.items(), key=lambda x: -x[1]):
            print(f"     {field}: {count}")

    # 6. Sugestões
    suggestions = generate_suggestions(report['patterns'])
    if suggestions:
        print(f"\n💡 SUGESTÕES DE MELHORIA ({len(suggestions)}):")
        print("-" * 60)
        for s in suggestions:
            prio_emoji = '🔴' if s['prioridade'] == 'alta' else '🟡'
            print(f"  {prio_emoji} [{s['tipo']}] {s['acao']}: {s['valor']} ({s['ocorrencias']}x)")

    # 7. Comparar advogados/assistentes
    adv_stats = compare_advogados_assistentes(extracted_results, verbose=verbose)
    report['advogados_assistentes'] = adv_stats

    # 8. Salvar relatório
    report['suggestions'] = suggestions
    report_path = save_report(report)

    # 9. Learning Loop: aplicar aprendizado com correções detectadas
    try:
        from learning_loop import run_learning
        print("\n🧠 Iniciando Learning Loop...")
        learning_result = run_learning(dry_run=dry_run)
        if learning_result:
            report['learning'] = learning_result
    except ImportError:
        pass  # learning_loop.py não disponível
    except Exception as e:
        print(f"  ⚠ Learning Loop falhou: {e}")

    return report


# ============================================================
# CLI
# ============================================================

if __name__ == '__main__':
    verbose = '--verbose' in sys.argv or '-v' in sys.argv
    suggest = '--suggest' in sys.argv or '-s' in sys.argv
    history = '--history' in sys.argv or '-H' in sys.argv
    auto = '--auto' in sys.argv

    if history:
        show_history()
    else:
        report = run_selfhealing(
            verbose=verbose,
            auto_mode=auto,
            dry_run=not auto,  # --auto aplica learning loop automaticamente
        )
        if report and suggest:
            print("\n\n📝 Sugestões detalhadas salvas no relatório JSON.")
