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
import logging
import os
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("selfhealing")
except ImportError:
    log = logging.getLogger("smartflow.selfhealing")

# ── Paths ──
_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent.parent  # SmartFlow - Claude Code/
_DADOS_DIR = _PROJECT_ROOT / 'Dados'
_QUALITY_DIR = _DADOS_DIR / 'quality'
_RESULTS_PATH = _DADOS_DIR / 'json' / 'results.json'

from database.supabase_client import get_all_processos, get_processo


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
# Expandido de 7 → 18 campos (2026-04-07): inclui todos os campos
# que existem diretamente na tabela `processos` do Supabase.
#
# Campos em tabelas satélites (NÃO comparados aqui — precisam join):
#   - reclamada / cnpj           → tabela `empresas` + junction
#   - assistentes_tecnicos       → tabela `assistentes_tecnicos`
#   - advogados                  → tabela `advogados`
#   - quesitos                   → tabela `quesitos` (processo_id)
#   - honorarios                 → tabela `honorarios` (processo_id)
COMPARE_FIELDS = {
    # — Identificação
    'numero':          ('Número do Processo', 'numero_processo'),
    'vara':            ('Vara', 'vara'),
    'juiz':            ('Juiz', 'juiz'),
    'data_autuacao':   ('Data de Autuação', 'data_autuacao'),
    # — Partes (reclamante direto; reclamada vai para empresas)
    'reclamante':      ('Reclamante', 'reclamante_nome'),
    # — Vínculo trabalhista
    'cargo':           ('Cargo', 'cargo'),
    'cargo_2':         ('Cargo 2', 'cargo_2'),
    'cargo_3':         ('Cargo 3', 'cargo_3'),
    'data_admissao':   ('Data de Admissão', 'data_admissao'),
    'data_demissao':   ('Data de Demissão', 'data_demissao'),
    # — Localização
    'cidade':          ('Cidade', 'cidade'),
    'endereco':        ('Endereço para Perícia', 'endereco_pericia'),
    # — Objeto da perícia
    'pedido':          ('Pedido (Ata de Audiência)', 'pedido'),
    'insalubridade':   ('Insalubridade', 'insalubridade'),
    'periculosidade':  ('Periculosidade', 'periculosidade'),
    'valor_causa':     ('Valor da Causa', 'valor_causa'),
    # — Audiência
    'data_audiencia':  ('Data da Audiência de Instrução', 'data_audiencia_instrucao'),
    # — Contatos
    'emails':          ('Emails', 'emails'),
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


def _normalize_valor_causa(v):
    """Normaliza valor da causa para comparação: extrai apenas dígitos e ponto decimal.

    Aceita: "R$ 58.000,00", "58000.00", "58000", "R$58000,00".
    Retorna: float ou None.
    """
    if v is None or v == '':
        return None
    s = str(v).strip()
    # Remove símbolos de moeda e espaços
    s = re.sub(r'[R$\s]', '', s)
    if not s:
        return None
    # Formato brasileiro: "58.000,00" → "58000.00"
    if ',' in s and '.' in s:
        # Ponto é separador de milhares, vírgula é decimal
        s = s.replace('.', '').replace(',', '.')
    elif ',' in s:
        s = s.replace(',', '.')
    try:
        return round(float(s), 2)
    except (ValueError, TypeError):
        return None


def _normalize_emails(e):
    """Normaliza lista de emails para comparação como conjunto.

    Aceita: "a@x.com; b@y.com", "a@x.com, b@y.com", "a@x.com".
    Retorna: set[str] em lowercase.
    """
    if not e:
        return set()
    s = str(e).strip()
    # Split por ; , ou whitespace
    emails = re.split(r'[;,\s]+', s)
    return {em.lower().strip() for em in emails if '@' in em}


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
    if field_key in ('data_admissao', 'data_demissao', 'data_autuacao', 'data_audiencia'):
        ext_date = _normalize_date(ext_val)
        sup_date = _normalize_date(sup_val)
        if ext_date == sup_date:
            return 'match', None
        if ext_date and sup_date:
            return 'error', None
        return 'missing' if not ext_date else 'extra', None

    # Comparação especial para valor_causa (normalizar moeda)
    if field_key == 'valor_causa':
        ext_v = _normalize_valor_causa(ext_val)
        sup_v = _normalize_valor_causa(sup_val)
        if ext_v is None and sup_v is None:
            return 'both_empty', None
        if ext_v is None:
            return 'missing', None
        if sup_v is None:
            return 'extra', None
        # Tolerância de 1 centavo para diferenças de arredondamento
        if abs(ext_v - sup_v) < 0.01:
            return 'match', None
        return 'error', {'extrator': ext_v, 'supabase': sup_v}

    # Comparação especial para emails (como conjunto, ordem não importa)
    if field_key == 'emails':
        ext_set = _normalize_emails(ext_val)
        sup_set = _normalize_emails(sup_val)
        if not ext_set and not sup_set:
            return 'both_empty', None
        if not ext_set:
            return 'missing', None
        if not sup_set:
            return 'extra', None
        if ext_set == sup_set:
            return 'match', None
        overlap = ext_set & sup_set
        if overlap:
            return 'partial', {
                'extrator_extra': ext_set - sup_set,
                'supabase_extra': sup_set - ext_set,
                'common': overlap,
            }
        return 'error', {'extrator': ext_set, 'supabase': sup_set}

    # Comparação especial para número do processo (ignora formatação)
    if field_key == 'numero':
        ext_clean = re.sub(r'[^\d]', '', str(ext_val or ''))
        sup_clean = re.sub(r'[^\d]', '', str(sup_val or ''))
        return ('match', None) if ext_clean == sup_clean else ('error', None)

    # Comparação especial para vara (normalização forte: "1ª VT" == "1a Vara")
    if field_key == 'vara':
        def _norm_vara(s):
            s = _normalize_text(s)
            s = re.sub(r'[ªa]\s*vara\s+do\s+trabalho', 'vt', s)
            s = re.sub(r'[ªa]\s*vt', 'vt', s)
            s = re.sub(r'vara\s+do\s+trabalho\s+de\s+', 'vt de ', s)
            return s
        if _norm_vara(ext_val) == _norm_vara(sup_val):
            return 'match', None
        if _norm_vara(ext_val) in _norm_vara(sup_val) or _norm_vara(sup_val) in _norm_vara(ext_val):
            return 'partial', None
        return 'error', None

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

def compute_vara_metrics(
    results_data: list,
    supabase_processos: list,
    trt_code: str = '',
) -> dict:
    """Calcula acurácia por (Vara dentro de um TRT).

    Agrupa processos por vara normalizada e calcula acurácia de cada campo.
    Útil para detectar varas outliers (acurácia muito abaixo do TRT base).

    Returns:
        dict: {
            'trt_code': 'TRT2',
            'baseline': {campo: acuracia},   # acurácia média do TRT inteiro
            'per_vara': {
                'vara_key': {
                    'samples': int,
                    'acuracia': {campo: float},
                    'outliers': [{campo, trt_baseline, vara_acc, delta}]
                }
            }
        }
    """
    from extrator.trt_profiler import normalizar_vara, extract_trt_code

    # Filtra por TRT se especificado
    sup_by_num = {p['numero_processo']: p for p in supabase_processos}

    # Agrupa processos por vara
    varas_stats: dict = {}
    baseline_stats: dict = {k: Counter() for k in COMPARE_FIELDS}

    for r in results_data:
        num = r.get('Número do Processo', '')
        if trt_code and extract_trt_code(num) != trt_code:
            continue
        if num not in sup_by_num:
            continue
        sp = sup_by_num[num]
        vara_raw = r.get('Vara', '') or sp.get('vara', '')
        vara_key = normalizar_vara(vara_raw)
        if vara_key == 'default':
            continue

        vara_entry = varas_stats.setdefault(vara_key, {
            'samples': 0,
            'stats': {k: Counter() for k in COMPARE_FIELDS},
        })
        vara_entry['samples'] += 1

        for field_key, (ext_key, sup_key) in COMPARE_FIELDS.items():
            status, _ = compare_field(r.get(ext_key, ''), sp.get(sup_key, ''), field_key)
            vara_entry['stats'][field_key][status] += 1
            baseline_stats[field_key][status] += 1

    # Calcula acurácias
    def _calc_acc(counter: Counter) -> float:
        m = counter.get('match', 0)
        comp = m + counter.get('partial', 0) + counter.get('error', 0) + counter.get('missing', 0)
        return (m / comp) if comp > 0 else 0.0

    baseline_acc = {k: _calc_acc(c) for k, c in baseline_stats.items()}

    per_vara_result = {}
    for vara_key, entry in varas_stats.items():
        vara_acc = {k: _calc_acc(c) for k, c in entry['stats'].items()}
        # Outliers: campo com acurácia 5pp+ abaixo do baseline do TRT
        outliers = []
        for field_key, acc in vara_acc.items():
            base = baseline_acc.get(field_key, 0)
            # Só conta outlier se o TRT baseline tem >90% (campo considerado "bom" no geral)
            if base >= 0.90 and acc < base - 0.05 and entry['samples'] >= 3:
                comp = sum(entry['stats'][field_key].get(x, 0)
                           for x in ('match','partial','error','missing'))
                if comp >= 3:
                    outliers.append({
                        'campo': field_key,
                        'trt_baseline': round(base, 3),
                        'vara_acc': round(acc, 3),
                        'delta': round(acc - base, 3),
                        'samples': comp,
                    })

        per_vara_result[vara_key] = {
            'samples': entry['samples'],
            'acuracia': {k: round(v, 3) for k, v in vara_acc.items()},
            'outliers': outliers,
        }

    return {
        'trt_code': trt_code or 'ALL',
        'baseline': {k: round(v, 3) for k, v in baseline_acc.items()},
        'per_vara': per_vara_result,
    }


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


# ============================================================
# HONORÁRIOS — comparação da tabela satélite
# ============================================================

# Campos de honorarios: (nome_extrator, nome_supabase)
COMPARE_FIELDS_HONORARIOS = {
    'sentenca_encontrada':    ('Sentença Encontrada', None),  # só indicador
    'data_sentenca':          ('Data da Sentença', 'data_sentenca'),
    'valor_arbitrado':        ('Honorários', 'valor_arbitrado'),
    'pagador':                ('Pagador Honorários', 'pagador'),
    'resultado_pericia':      ('Resultado Perícia', 'resultado_pericia'),
    'data_previsao_pagamento': ('Data Previsão Pagamento', 'data_previsao_pagamento'),
}


def _normalize_valor_honorario(v):
    """Normaliza valor de honorário (float/str) para float."""
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v).strip()
    s = re.sub(r'[R$\s]', '', s)
    if not s:
        return None
    if ',' in s and '.' in s:
        s = s.replace('.', '').replace(',', '.')
    elif ',' in s:
        s = s.replace(',', '.')
    try:
        return round(float(s), 2)
    except (ValueError, TypeError):
        return None


def compare_honorario_field(ext_val, sup_val, field_key):
    """Compara um campo de honorário extraído vs Supabase."""
    # Normalização vazia
    ext_empty = ext_val is None or ext_val == '' or ext_val is False
    sup_empty = sup_val is None or sup_val == ''

    if ext_empty and sup_empty:
        return 'both_empty', None
    if sup_empty:
        return 'extra', None
    if ext_empty:
        return 'missing', None

    if field_key == 'valor_arbitrado':
        ext_v = _normalize_valor_honorario(ext_val)
        sup_v = _normalize_valor_honorario(sup_val)
        if ext_v is None and sup_v is None:
            return 'both_empty', None
        if ext_v is None:
            return 'missing', None
        if sup_v is None:
            return 'extra', None
        if abs(ext_v - sup_v) < 0.01:
            return 'match', None
        return 'error', {'extrator': ext_v, 'supabase': sup_v}

    if field_key in ('data_sentenca', 'data_previsao_pagamento'):
        ext_d = _normalize_date(ext_val)
        sup_d = _normalize_date(sup_val)
        if ext_d == sup_d:
            return 'match', None
        return 'error', {'extrator': ext_d, 'supabase': sup_d}

    # pagador, resultado_pericia — comparação de string exata (case-insensitive)
    ext_s = str(ext_val).strip().lower()
    sup_s = str(sup_val).strip().lower()
    if ext_s == sup_s:
        return 'match', None
    return 'error', {'extrator': ext_s, 'supabase': sup_s}


def compare_honorarios(extracted_results, verbose=False):
    """Compara honorários extraídos vs tabela `honorarios` do Supabase.

    Processa apenas registros em que pelo menos um dos lados tem sentença.

    Nota sobre maturidade (48h): esta função NÃO filtra por idade. Quem filtra
    é `run_selfhealing(auto_mode=True, min_hours=48)` que remove processos
    recentes ANTES de chamar esta função (feedback_selfhealing_48h — dá tempo
    para o perito revisar o laudo antes do selfhealing apontar divergências).

    Returns:
        dict com métricas e lista de divergências.
    """
    try:
        from database.supabase_client import _get, get_processo
    except ImportError:
        return {}

    stats = {
        'processos_avaliados': 0,
        'com_sentenca_extrator': 0,
        'com_sentenca_supabase': 0,
        'divergencias': 0,
        'match_total': 0,
        'processos_sem_supabase': 0,
    }
    divergencias = []

    for ext in extracted_results:
        num = ext.get('Número do Processo', '')
        if not num:
            continue

        if ext.get('Sentença Encontrada'):
            stats['com_sentenca_extrator'] += 1

        # Buscar processo no Supabase + honorario
        try:
            processo = get_processo(num)
            if not processo:
                stats['processos_sem_supabase'] += 1
                continue
            sup_hon = _get(f"honorarios?processo_id=eq.{processo['id']}")
            sup_hon = sup_hon[0] if sup_hon else {}
        except Exception:
            continue

        if sup_hon:
            stats['com_sentenca_supabase'] += 1

        # Só comparar se algum lado tem dado
        if not ext.get('Sentença Encontrada') and not sup_hon:
            continue

        stats['processos_avaliados'] += 1

        for field_key, (ext_key, sup_key) in COMPARE_FIELDS_HONORARIOS.items():
            if sup_key is None:
                continue  # campos só-indicadores
            ext_val = ext.get(ext_key)
            sup_val = sup_hon.get(sup_key) if sup_hon else None

            status, details = compare_honorario_field(ext_val, sup_val, field_key)

            if status == 'match':
                stats['match_total'] += 1
            elif status in ('error', 'missing'):
                stats['divergencias'] += 1
                div = {
                    'processo': num,
                    'campo': field_key,
                    'extrator': ext_val,
                    'supabase': sup_val,
                    'tipo': status,
                    'detalhes': details,
                }
                divergencias.append(div)
                if verbose:
                    print(f"  ⚠️  [{num[:20]}] honor.{field_key}: "
                          f"{str(ext_val)[:30]!r} vs {str(sup_val)[:30]!r}")

    stats['divergencias_list'] = divergencias
    return stats


def compare_advogados_assistentes(extracted_results, verbose=False):
    """Compara advogados/assistentes extraídos vs Supabase.
    Retorna métricas de cobertura."""
    try:
        from database.supabase_client import _get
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

    # 7.5 Comparar honorários (tabela satélite)
    print(f"\n💰 Comparando honorários (sentença + valor + pagador)...")
    hon_stats = compare_honorarios(extracted_results, verbose=verbose)
    report['honorarios'] = hon_stats
    if hon_stats:
        print(f"  Processos avaliados:        {hon_stats.get('processos_avaliados', 0)}")
        print(f"  Sentenças no extrator:      {hon_stats.get('com_sentenca_extrator', 0)}")
        print(f"  Sentenças no Supabase:      {hon_stats.get('com_sentenca_supabase', 0)}")
        print(f"  Campos batendo:             {hon_stats.get('match_total', 0)}")
        print(f"  Divergências:               {hon_stats.get('divergencias', 0)}")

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

    # 10. Vara Monitor: detectar duplicatas + candidatos a extractor
    try:
        from extrator.vara_monitor import (
            listar_varas_com_stats, listar_candidatos_extractor,
            detectar_duplicatas, print_candidatos, print_duplicatas,
        )
        print("\n🏛️  Vara Monitor — qualidade por vara...")

        # Duplicatas (nomes variantes)
        dups = detectar_duplicatas()
        if dups:
            print(f"  ⚠ {len(dups)} grupo(s) de varas duplicadas detectadas")
            print(f"    → rode: python3 extrator/vara_monitor.py --normalize")
            report['vara_monitor_duplicatas'] = {
                sig: vs for sig, vs in dups.items()
            }

        # Candidatos a extractor especializado
        stats = listar_varas_com_stats()
        cands = listar_candidatos_extractor(stats=stats)
        if cands:
            print(f"  ⚠ {len(cands)} vara(s) candidata(s) a extractor especializado:")
            for c in cands[:3]:
                print(f"    • {c['vara']} (vol={c['total_processos']}, erro={c['taxa_erro_pct']}%, score={c['score']})")
            print(f"    → rode: python3 extrator/vara_monitor.py --candidates")
            report['vara_monitor_candidatos'] = cands[:10]
        else:
            print(f"  ✓ Nenhuma vara precisa de extractor especializado")

        report['vara_monitor_stats'] = stats[:20]  # top 20 para relatório
    except Exception as e:
        print(f"  ⚠ Vara Monitor falhou: {e}")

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
