#!/usr/bin/env python3
"""Vara Monitor — vigilância contínua de qualidade de extração por vara.

Missão:
  1. Detectar NOVAS varas assim que aparecem
  2. Normalizar nomes duplicados ("89ª de SP" == "89ª Vara do Trabalho de SP")
  3. Calcular taxa de erro por vara (via extraction_corrections + campos vazios)
  4. Sugerir varas candidatas a extractor especializado (score priorizado)
  5. Gerar skeleton de novo extractor a partir dos padrões observados

CLI:
  python3 extrator/vara_monitor.py --report
      → Lista todas as varas com stats (volume, erro, candidato a extractor)

  python3 extrator/vara_monitor.py --candidates
      → Só varas que precisam de extractor (score > threshold)

  python3 extrator/vara_monitor.py --skeleton "89ª Vara"
      → Gera extrator/extractors/vara_89.py (template)

  python3 extrator/vara_monitor.py --normalize
      → Dry-run de normalização de nomes duplicados no Supabase

  python3 extrator/vara_monitor.py --apply-normalize
      → Aplica a normalização de fato
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

try:
    from config import get_logger
    log = get_logger("vara_monitor")
except ImportError:
    log = logging.getLogger("smartflow.vara_monitor")

from database.supabase_client import _get, _patch


# ============================================================
# 1. NORMALIZAÇÃO
# ============================================================

def _strip_accents(s: str) -> str:
    """Remove acentos para comparação."""
    nfkd = unicodedata.normalize('NFKD', s or '')
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


def _vara_signature(nome: str) -> str:
    """Extrai assinatura canônica de uma vara para dedupe.

    Exemplos:
      "89ª Vara do Trabalho de São Paulo" → "89_saopaulo"
      "89ª de São Paulo"                  → "89_saopaulo"
      "89ª de SP"                         → "89_sp"
      "AJUDE 4.0"                         → "ajude_4_0"
      "Ajude 4.0"                         → "ajude_4_0"
      "1º Núcleo de Justiça 4.0"          → "1nucleo_4_0"
    """
    if not nome:
        return ''
    s = _strip_accents(nome.strip().lower())
    # Extrair número da vara se houver
    num_match = re.match(r'^(\d+)[ºa°]?', s)
    num = num_match.group(1) if num_match else ''

    # Detectar "4.0" (núcleo virtual)
    is_4_0 = '4.0' in s or '4,0' in s

    # Detectar AJUDE
    if 'ajude' in s:
        return 'ajude_4_0' if is_4_0 else 'ajude'

    # Detectar núcleo
    if 'nucleo' in s:
        suffix = '_4_0' if is_4_0 else ''
        return f'{num}nucleo{suffix}' if num else f'nucleo{suffix}'

    # Detectar cidade (keywords comuns)
    cidade = ''
    for c in ['sao paulo', ' sp', 'santos', 'cajamar', 'itapevi', 'diadema',
              'osasco', 'guarulhos', 'mogi', 'campinas']:
        if c in s:
            cidade = c.replace(' ', '').replace('sp', 'saopaulo' if ' sp' in s else 'sp')
            break

    # Detectar se é vara do trabalho (default assumption em TRT)
    if num and cidade:
        return f'{num}_{cidade}'
    if num:
        return num
    if cidade:
        return cidade

    # Fallback: primeiros 3 tokens
    tokens = re.findall(r'\w+', s)[:3]
    return '_'.join(tokens)


def normalizar_nome_vara(nome: str) -> str:
    """Retorna versão canônica do nome da vara (formato display).

    Exemplos:
      "89ª de SP"                         → "89ª Vara do Trabalho de São Paulo"
      "89ª Vara do Trabalho de São Paulo" → idem (no-op)
      "AJUDE 4.0"                         → "AJUDE 4.0" (canonical)
      "Ajude 4.0"                         → "AJUDE 4.0"
    """
    if not nome:
        return ''
    sig = _vara_signature(nome)

    # Regras de expansão para formato canônico
    if sig == 'ajude_4_0':
        return 'AJUDE 4.0'
    if sig == 'ajude':
        return 'AJUDE'

    # "1nucleo_4_0" → "1º Núcleo de Justiça 4.0"
    m = re.match(r'^(\d+)nucleo(?:_4_0)?$', sig)
    if m:
        suffix = ' 4.0' if sig.endswith('_4_0') else ''
        return f'{m.group(1)}º Núcleo de Justiça{suffix}'

    # "89_saopaulo" → "89ª Vara do Trabalho de São Paulo"
    m = re.match(r'^(\d+)_(\w+)$', sig)
    if m:
        num = m.group(1)
        cidade_key = m.group(2)
        cidade_map = {
            'saopaulo': 'São Paulo', 'sp': 'São Paulo',
            'santos': 'Santos', 'cajamar': 'Cajamar',
            'itapevi': 'Itapevi', 'diadema': 'Diadema',
            'osasco': 'Osasco', 'guarulhos': 'Guarulhos',
            'mogi': 'Mogi das Cruzes', 'campinas': 'Campinas',
        }
        cidade = cidade_map.get(cidade_key, cidade_key.title())
        return f'{num}ª Vara do Trabalho de {cidade}'

    # Caso default — devolve o original com title case
    return nome.strip()


# ============================================================
# 2. DETECÇÃO DE VARAS E ESTATÍSTICAS
# ============================================================

def listar_varas_com_stats(limit: int = 2000) -> list[dict]:
    """Retorna lista de varas com estatísticas agregadas.

    Usa view SQL `vara_stats` para performance (aplicada via migration
    2026-04-23-vara-stats-view.sql). Se a view não existir, faz fallback
    para agregação client-side.

    Returns:
        Lista de dicts com: vara, signature, nome_canonico, total_processos,
        total_correcoes, taxa_erro_pct, campos_problematicos (top 3), score.
    """
    # Tentar view SQL primeiro (muito mais rápida)
    try:
        rows = _get(f'vara_stats?select=*&order=score.desc&limit={limit}')
        results = []
        for r in rows:
            vara = r.get('vara')
            if not vara:
                continue
            sig = _vara_signature(vara)
            canon = normalizar_nome_vara(vara)
            campos = r.get('campos_problematicos') or []
            results.append({
                'vara': vara,
                'signature': sig,
                'nome_canonico': canon,
                'divergente': vara != canon,
                'total_processos': r.get('total_processos', 0),
                'total_correcoes': r.get('total_correcoes', 0),
                'taxa_erro_pct': float(r.get('taxa_erro_pct') or 0),
                'campos_problematicos': campos,
                'score': float(r.get('score') or 0),
            })
        return results
    except Exception as e:
        log.info("View vara_stats indisponível, usando fallback client-side: %s", e)
        return _listar_varas_client_side(limit)


def _listar_varas_client_side(limit: int = 2000) -> list[dict]:
    """Fallback: agregação client-side (mais lenta mas não requer view SQL)."""
    import math

    procs = _get(f'processos?select=numero_processo,vara&limit={limit}')
    varas_count = Counter(p.get('vara') or 'NULL' for p in procs)

    corrs = _get('extraction_corrections?select=vara,campo&limit=1000')
    corrs_por_vara = Counter(c.get('vara') or 'NULL' for c in corrs)
    campos_por_vara = defaultdict(Counter)
    for c in corrs:
        campos_por_vara[c.get('vara')][c.get('campo')] += 1

    results = []
    for vara, total in varas_count.items():
        if vara == 'NULL' or total == 0:
            continue

        erros = corrs_por_vara.get(vara, 0)
        taxa = (erros / total * 100) if total > 0 else 0
        top_campos = [c for c, _ in campos_por_vara[vara].most_common(3)]
        sig = _vara_signature(vara)
        canon = normalizar_nome_vara(vara)
        score = taxa * math.log(max(total, 2))

        results.append({
            'vara': vara,
            'signature': sig,
            'nome_canonico': canon,
            'divergente': vara != canon,
            'total_processos': total,
            'total_correcoes': erros,
            'taxa_erro_pct': round(taxa, 1),
            'campos_problematicos': top_campos,
            'score': round(score, 2),
        })

    return sorted(results, key=lambda r: -r['score'])


def detectar_duplicatas() -> dict:
    """Agrupa varas por signature para detectar duplicatas.

    Returns:
        dict {signature: [vara1, vara2, ...]} — só com signatures que têm >1 vara
    """
    procs = _get('processos?select=vara&limit=2000')
    varas = set(p.get('vara') for p in procs if p.get('vara'))

    groups = defaultdict(list)
    for v in varas:
        groups[_vara_signature(v)].append(v)

    return {sig: sorted(vs) for sig, vs in groups.items() if len(vs) > 1}


# ============================================================
# 3. CANDIDATOS A EXTRACTOR ESPECIALIZADO
# ============================================================

# Thresholds para considerar vara "candidata"
MIN_VOLUME = 10       # Precisa de pelo menos 10 processos
MIN_TAXA_ERRO = 5.0   # Taxa de erro >= 5%
MIN_SCORE = 15.0      # Score combinado


def listar_candidatos_extractor(
    stats: Optional[list[dict]] = None,
    min_volume: int = MIN_VOLUME,
    min_taxa: float = MIN_TAXA_ERRO,
    min_score: float = MIN_SCORE,
) -> list[dict]:
    """Filtra varas que precisam de extractor especializado.

    Critério: volume >= min_volume E (taxa >= min_taxa OU score >= min_score)
    """
    if stats is None:
        stats = listar_varas_com_stats()

    # Checar quais varas já têm extractor especializado
    existing = _varas_com_extractor()

    candidatos = []
    for s in stats:
        if s['signature'] in existing:
            continue  # já temos extractor
        if s['total_processos'] < min_volume:
            continue
        if s['taxa_erro_pct'] < min_taxa and s['score'] < min_score:
            continue
        candidatos.append(s)

    return candidatos


def _varas_com_extractor() -> set[str]:
    """Lista signatures de varas que já têm extractor especializado."""
    ext_dir = Path(__file__).parent / 'extractors'
    if not ext_dir.exists():
        return set()

    known = set()
    for f in ext_dir.glob('vara_*.py'):
        # vara_4_0.py → signature "ajude_4_0" etc
        name = f.stem.replace('vara_', '').replace('_', '_')
        # Mapeia arquivo → signatures conhecidas
        if name == '4_0':
            known.update({'ajude_4_0', '1nucleo_4_0'})
    return known


# ============================================================
# 4. SKELETON GENERATOR
# ============================================================

def gerar_skeleton_extractor(vara_nome: str, output_path: Optional[Path] = None) -> str:
    """Gera skeleton de novo extractor baseado em vara.

    Retorna conteúdo do arquivo (também escreve se output_path definido).
    """
    sig = _vara_signature(vara_nome)
    canon = normalizar_nome_vara(vara_nome)

    # Coleta processos dessa vara para pegar padrões reais
    import urllib.parse
    vara_enc = urllib.parse.quote(vara_nome, safe='')
    amostras = _get(
        f'processos?vara=eq.{vara_enc}&select=numero_processo&limit=5'
    )
    nums = [a.get('numero_processo') for a in amostras if a.get('numero_processo')]

    # Coleta correções para saber quais campos são problemáticos
    corrs = _get(
        f'extraction_corrections?vara=eq.{vara_enc}'
        f'&select=campo,valor_corrigido&limit=20'
    )
    campos_corrigidos = Counter(c.get('campo') for c in corrs)

    modulo_name = f'vara_{sig}'
    classe_base = sig.replace('_', '').replace('4', '4').title()

    template = f'''"""Extrator especializado para vara: {canon}

Auto-gerado por vara_monitor.py em {_now_str()}
Baseado em {len(amostras)} amostras e {len(corrs)} correções observadas.

Contexto:
  Signature canônica: {sig!r}
  Campos problemáticos na extração genérica: {dict(campos_corrigidos)}
  Amostras: {nums[:3]}

INSTRUÇÕES PARA DEV:
  1. Ler 2-3 PDFs dessa vara para identificar o formato único
  2. Criar regex patterns específicos abaixo
  3. Implementar extract_*() para cada campo problemático
  4. Testar com: python3 extrator/vara_monitor.py --test {modulo_name}
  5. Integrar em extract_final.py seguindo o padrão de vara_4_0.py
"""
from __future__ import annotations

import re

from ._helpers import clean


# ─── Detecção ───────────────────────────────────────────────────────────────

_RE_VARA = re.compile(
    r'{canon}',  # TODO: refinar pattern de detecção
    re.IGNORECASE,
)


def is_{sig}(text: str) -> bool:
    """Detecta se é processo da vara {canon}."""
    return bool(_RE_VARA.search(text or ''))


# ─── Extração ───────────────────────────────────────────────────────────────

# TODO: adicionar regex específicos aqui baseado em análise dos PDFs
_RE_EXEMPLO = re.compile(r'...')


def extract_{sig}(text: str) -> dict:
    """Extrai metadados específicos da vara {canon}."""
    result = {{
        'is_{sig}': False,
    }}
    if not is_{sig}(text):
        return result

    result['is_{sig}'] = True
    # TODO: implementar extração dos campos problemáticos:
{_campos_todo_list(campos_corrigidos)}
    return result


def merge_{sig}_into_result(result: dict, text: str) -> dict:
    """Aplica correções ao result dict, só preenchendo gaps."""
    meta = extract_{sig}(text)
    if not meta.get('is_{sig}'):
        return result

    # TODO: implementar merges para cada campo problemático
    # Exemplo (seguir padrão de vara_4_0.py):
    # if not result.get('Juiz') and meta.get('juiz'):
    #     result['Juiz'] = meta['juiz']

    return result
'''

    if output_path:
        Path(output_path).write_text(template, encoding='utf-8')
        log.info('Skeleton escrito: %s', output_path)

    return template


def _campos_todo_list(campos: Counter) -> str:
    """Gera lista de TODOs para cada campo problemático."""
    if not campos:
        return '    # (nenhum campo específico — analisar PDFs para descobrir)'
    lines = []
    for campo, n in campos.most_common():
        lines.append(f'    # [ ] {campo!r} (corrigido {n}x pelos peritos)')
    return '\n'.join(lines)


def _now_str() -> str:
    from datetime import datetime
    return datetime.now().strftime('%Y-%m-%d')


# ============================================================
# 5. RELATÓRIOS
# ============================================================

def print_report(stats: list[dict]) -> None:
    """Imprime relatório tabular no terminal."""
    if not stats:
        print('Nenhuma vara encontrada.')
        return

    print(f'═══ VARAS ({len(stats)}) ═══')
    print()
    print(f'  {"Vara":<45s} {"Vol":>5s} {"Erros":>6s} {"Taxa":>6s} {"Score":>7s}  Canon')
    print(f'  {"-"*45} {"-"*5} {"-"*6} {"-"*6} {"-"*7}  {"-"*20}')
    for s in stats:
        vara = s['vara'][:44]
        canon_marker = '✓' if not s['divergente'] else f'→ {s["nome_canonico"][:30]}'
        print(
            f'  {vara:<45s} {s["total_processos"]:>5d} '
            f'{s["total_correcoes"]:>6d} {s["taxa_erro_pct"]:>5.1f}% '
            f'{s["score"]:>7.1f}  {canon_marker}'
        )


def print_candidatos(candidatos: list[dict]) -> None:
    """Imprime candidatos a extractor especializado."""
    if not candidatos:
        print('🎉 Nenhuma vara precisa de extractor especializado no momento.')
        return

    print(f'═══ CANDIDATOS A EXTRACTOR ESPECIALIZADO ({len(candidatos)}) ═══')
    print()
    for i, c in enumerate(candidatos, 1):
        print(f'  {i}. {c["vara"]}')
        print(f'     Vol: {c["total_processos"]} | Erros: {c["total_correcoes"]} ({c["taxa_erro_pct"]}%) | Score: {c["score"]}')
        print(f'     Campos problemáticos: {c["campos_problematicos"]}')
        print(f'     → python3 extrator/vara_monitor.py --skeleton {c["vara"]!r}')
        print()


def print_duplicatas(dups: dict) -> None:
    """Imprime duplicatas detectadas por signature."""
    if not dups:
        print('🎉 Nenhuma duplicata detectada.')
        return

    print(f'═══ DUPLICATAS DETECTADAS ({len(dups)} grupos) ═══')
    print()
    for sig, varas in dups.items():
        canon = normalizar_nome_vara(varas[0])
        print(f'  Signature: {sig}')
        print(f'  Canônico: {canon}')
        for v in varas:
            marker = '✓' if v == canon else '→'
            print(f'    {marker} {v}')
        print()


# ============================================================
# 6. NORMALIZAÇÃO IN-PLACE (apply/dry-run)
# ============================================================

def apply_normalizacao(dry_run: bool = True) -> dict:
    """Aplica normalização de nomes de vara no Supabase.

    Args:
        dry_run: se True, apenas simula (não modifica DB)

    Returns:
        dict com stats: {candidatos, atualizados, erros}
    """
    dups = detectar_duplicatas()
    stats = {'grupos': len(dups), 'atualizados': 0, 'erros': 0, 'operacoes': []}

    for sig, varas in dups.items():
        canon = normalizar_nome_vara(varas[0])
        for v in varas:
            if v == canon:
                continue
            op = f'UPDATE processos SET vara = {canon!r} WHERE vara = {v!r}'
            stats['operacoes'].append(op)
            if not dry_run:
                try:
                    # PostgREST: fetch IDs first, then patch
                    import urllib.parse
                    encoded_v = urllib.parse.quote(v, safe='')
                    _patch(f'processos?vara=eq.{encoded_v}', {'vara': canon})
                    stats['atualizados'] += 1
                    log.info('Normalizado: %r → %r', v, canon)
                except Exception as e:
                    stats['erros'] += 1
                    log.warning('Falha ao normalizar %r: %s', v, e)

    return stats


# ============================================================
# CLI
# ============================================================

def main() -> None:
    parser = argparse.ArgumentParser(description='Vara Monitor — vigilância de varas')
    parser.add_argument('--report', action='store_true', help='Relatório completo')
    parser.add_argument('--candidates', action='store_true', help='Só varas candidatas a extractor')
    parser.add_argument('--duplicates', action='store_true', help='Detectar duplicatas')
    parser.add_argument('--skeleton', type=str, metavar='VARA',
                        help='Gerar skeleton de extractor para uma vara')
    parser.add_argument('--normalize', action='store_true',
                        help='Dry-run de normalização de duplicatas')
    parser.add_argument('--apply-normalize', action='store_true',
                        help='Aplicar normalização de duplicatas no DB')
    parser.add_argument('--json', action='store_true', help='Output em JSON')

    args = parser.parse_args()

    if args.report:
        stats = listar_varas_com_stats()
        if args.json:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            print_report(stats)

    elif args.candidates:
        cands = listar_candidatos_extractor()
        if args.json:
            print(json.dumps(cands, ensure_ascii=False, indent=2))
        else:
            print_candidatos(cands)

    elif args.duplicates:
        dups = detectar_duplicatas()
        if args.json:
            print(json.dumps(dups, ensure_ascii=False, indent=2))
        else:
            print_duplicatas(dups)

    elif args.skeleton:
        sig = _vara_signature(args.skeleton)
        output = Path(__file__).parent / 'extractors' / f'vara_{sig}.py'
        if output.exists():
            print(f'❌ Arquivo já existe: {output}')
            print(f'   Apague primeiro se quiser regenerar.')
            sys.exit(1)
        gerar_skeleton_extractor(args.skeleton, output_path=output)
        print(f'✓ Skeleton criado: {output}')
        print(f'  Próximos passos:')
        print(f'  1. Analisar 2-3 PDFs da vara {args.skeleton!r}')
        print(f'  2. Implementar os TODOs no arquivo')
        print(f'  3. Integrar em extract_final.py (seguir padrão de vara_4_0.py)')

    elif args.normalize:
        stats = apply_normalizacao(dry_run=True)
        print(f'═══ DRY-RUN DE NORMALIZAÇÃO ═══')
        print(f'Grupos de duplicatas: {stats["grupos"]}')
        print(f'Operações previstas: {len(stats["operacoes"])}')
        for op in stats['operacoes']:
            print(f'  {op}')
        print()
        print(f'Para aplicar: --apply-normalize')

    elif args.apply_normalize:
        stats = apply_normalizacao(dry_run=False)
        print(f'═══ NORMALIZAÇÃO APLICADA ═══')
        print(f'Atualizados: {stats["atualizados"]}')
        print(f'Erros: {stats["erros"]}')

    else:
        parser.print_help()


if __name__ == '__main__':
    main()
