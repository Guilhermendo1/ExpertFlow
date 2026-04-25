"""Quality Report — visibilidade de erros do extrator no dataset local.

Lê Dados/json/results.json e gera relatório estruturado:
  1. Resumo geral (taxa de cobertura, alertas, contratos vigentes)
  2. Cobertura por TRT (TRT2 vs TRT15 vs ...)
  3. Cobertura por Vara (top 15)
  4. Campos críticos vazios (ranking)
  5. Top 20 processos com mais campos faltando (LISTA PARA REVISÃO)
  6. Anomalias detectadas (valores suspeitos por heurística)

Ao contrário do vara_monitor.py (que lê Supabase produção), este script lê
o dataset LOCAL — útil pós-batch para ver imediatamente o que foi extraído.

Uso:
    cd Motores/atual
    PYTHONPATH=. python3 -m extrator.scripts.quality_report
    PYTHONPATH=. python3 -m extrator.scripts.quality_report --md > report.md
    PYTHONPATH=. python3 -m extrator.scripts.quality_report --vara "AJUDE 4.0"
    PYTHONPATH=. python3 -m extrator.scripts.quality_report --trt TRT15
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

CRITICAL = [
    'Reclamante', 'Reclamada', 'CNPJ Reclamada', 'Cargo',
    'Data de Admissão', 'Data de Demissão', 'Pedido (Ata de Audiência)',
    'Endereço para Perícia', 'Cidade', 'Data da Audiência de Instrução',
    'Insalubridade',
]

OPTIONAL = [
    'Periculosidade', 'Quesitos Reclamante', 'Quesitos Reclamada',
    'Email Reclamante', 'Telefones', 'Juiz', 'Honorários',
    'Data da Sentença', 'Sentença Encontrada',
]


def _is_empty(v) -> bool:
    if v is None:
        return True
    if isinstance(v, list):
        return not v
    if isinstance(v, bool):
        return False  # False é valor válido (ex: Sentença Encontrada)
    return not str(v).strip()


def _norm_vara(v: str) -> str:
    """Trunca + agrupa varas similares (sem normalizar acentos para detectar OCR)."""
    if not v:
        return '(sem vara)'
    return v[:45].strip()


def _norm_trt(t: str) -> str:
    if not t:
        return '(sem TRT)'
    s = str(t).strip()
    if not s.startswith('TRT'):
        return f'TRT{s}'
    return s


def _detectar_anomalias(r: dict) -> list[str]:
    """Heurísticas que detectam valores suspeitos (não vazios, mas potencialmente errados)."""
    issues = []

    # 1. Reclamante muito curto ou maiúsculo demais
    recl = r.get('Reclamante') or ''
    if recl:
        if len(recl) < 5:
            issues.append(f'Reclamante muito curto: {recl!r}')
        elif recl.upper() == recl and len(recl.split()) < 2:
            issues.append(f'Reclamante apenas 1 palavra MAIÚSCULA: {recl!r}')

    # 2. Cargo suspeito (palavras genéricas / muito longo)
    cargo = (r.get('Cargo') or '').strip()
    if cargo:
        if len(cargo) > 80:
            issues.append(f'Cargo muito longo ({len(cargo)} chars): {cargo[:50]!r}')
        elif cargo.lower() in {'reclamante', 'autora', 'autor', 'empregado', 'empregada'}:
            issues.append(f'Cargo genérico: {cargo!r}')

    # 3. Vara com OCR suspeito (caracteres "ej", "ad", "do j" no meio)
    vara = r.get('Vara') or ''
    if re.search(r'\b(ej|do d|d o)\b', vara, re.IGNORECASE):
        issues.append(f'Vara com OCR suspeito: {vara!r}')

    # 4. Endereço muito curto ou só números
    end = r.get('Endereço para Perícia') or ''
    if end and len(end) < 15:
        issues.append(f'Endereço muito curto: {end!r}')

    # 5. Cidade igual a estado (UF)
    cidade = r.get('Cidade') or ''
    if cidade and re.match(r'^[A-Z]{2}$', cidade.strip()):
        issues.append(f'Cidade parece UF: {cidade!r}')

    # 6. Datas no futuro (>2 anos do hoje)
    from datetime import datetime, timedelta
    threshold = datetime.now() + timedelta(days=730)
    for k in ['Data de Admissão', 'Data de Demissão', 'Data de Autuação']:
        v = r.get(k) or ''
        if v:
            try:
                d = datetime.strptime(v, '%d/%m/%Y')
                if d > threshold:
                    issues.append(f'{k} muito no futuro: {v}')
            except ValueError:
                issues.append(f'{k} mal formatada: {v!r}')

    # 7. Pedido sem agentes correspondentes
    pedido = (r.get('Pedido (Ata de Audiência)') or '').lower()
    insal = r.get('Insalubridade') or ''
    peric = r.get('Periculosidade') or ''
    if 'insalubridade' in pedido and not insal:
        issues.append('Pedido inclui Insalubridade mas campo de agentes vazio')
    if 'periculosidade' in pedido and not peric:
        issues.append('Pedido inclui Periculosidade mas campo de agentes vazio')

    return issues


def gerar_relatorio(
    data: list[dict],
    filter_vara: Optional[str] = None,
    filter_trt: Optional[str] = None,
    markdown: bool = False,
) -> str:
    """Gera relatório em texto plain ou markdown."""
    lines = []
    H1 = '# ' if markdown else ''
    H2 = '## ' if markdown else ''
    BOLD = '**' if markdown else ''
    CODE = '`' if markdown else ''
    BR = '\n' if markdown else '\n'

    # Filtros
    if filter_vara:
        data = [r for r in data if filter_vara.lower() in (_norm_vara(r.get('Vara')) or '').lower()]
    if filter_trt:
        data = [r for r in data if _norm_trt(r.get('Região TRT')) == filter_trt]

    if not data:
        return 'Nenhum processo após aplicar filtros.'

    n = len(data)

    # === 1. Resumo geral ===
    lines.append(f'{H1}Quality Report — {n} processos')
    lines.append('')

    empty = Counter()
    for r in data:
        for f in CRITICAL:
            if _is_empty(r.get(f)):
                empty[f] += 1
    vigentes = sum(1 for r in data if r.get('Contrato Vigente'))
    bugs_dem = sum(1 for r in data
                   if _is_empty(r.get('Data de Demissão')) and not r.get('Contrato Vigente'))
    alerts = sum(1 for r in data if r.get('alertas_validacao'))

    lines.append(f'{H2}Resumo')
    lines.append('')
    lines.append(f'  Contratos vigentes (sem demissão = OK): {BOLD}{vigentes}{BOLD}')
    lines.append(f'  Bugs reais de Data Demissão: {BOLD}{bugs_dem}{BOLD}')
    lines.append(f'  Alertas de validação: {BOLD}{alerts}{BOLD}')
    lines.append('')

    # === 2. Por TRT ===
    by_trt = defaultdict(list)
    for r in data:
        by_trt[_norm_trt(r.get('Região TRT'))].append(r)

    lines.append(f'{H2}Cobertura por TRT')
    lines.append('')
    for trt, rs in sorted(by_trt.items(), key=lambda x: -len(x[1])):
        empty_trt = Counter()
        for r in rs:
            for f in CRITICAL:
                if _is_empty(r.get(f)):
                    empty_trt[f] += 1
        avg_empty = sum(empty_trt.values()) / max(len(rs), 1)
        worst = ', '.join(f'{f}({n})' for f, n in empty_trt.most_common(3))
        lines.append(f'  {trt:8s}  {len(rs):3d} processos  avg vazios: {avg_empty:.1f}  pior: {worst}')
    lines.append('')

    # === 3. Por Vara (top 15) ===
    by_vara = defaultdict(list)
    for r in data:
        by_vara[_norm_vara(r.get('Vara'))].append(r)

    lines.append(f'{H2}Top 15 varas por volume')
    lines.append('')
    if markdown:
        lines.append('| Vara | Processos | % Cobertura | Pior campo |')
        lines.append('|---|---:|---:|---|')
    for vara, rs in sorted(by_vara.items(), key=lambda x: -len(x[1]))[:15]:
        empty_v = Counter()
        for r in rs:
            for f in CRITICAL:
                if _is_empty(r.get(f)):
                    empty_v[f] += 1
        total_cells = len(rs) * len(CRITICAL)
        coverage_pct = 100 * (1 - sum(empty_v.values()) / max(total_cells, 1))
        worst_field, worst_count = empty_v.most_common(1)[0] if empty_v else ('—', 0)
        if markdown:
            lines.append(f'| {vara} | {len(rs)} | {coverage_pct:.1f}% | {worst_field} ({worst_count}) |')
        else:
            lines.append(f'  {vara:45s}  {len(rs):3d}  {coverage_pct:5.1f}%  pior: {worst_field}({worst_count})')
    lines.append('')

    # === 4. Campos críticos vazios ===
    lines.append(f'{H2}Campos críticos vazios')
    lines.append('')
    for f, count in empty.most_common():
        pct = count * 100 / n
        lines.append(f'  {f:40s}  {count:3d}/{n}  ({pct:4.1f}%)')
    lines.append('')

    # === 5. Top 20 processos com mais campos faltando ===
    process_missing = []
    for r in data:
        missing = [f for f in CRITICAL if _is_empty(r.get(f))]
        if not r.get('Contrato Vigente'):
            # contrato vigente justifica falta de demissão; só conta se NÃO vigente
            pass
        else:
            missing = [m for m in missing if m != 'Data de Demissão']
        if missing:
            process_missing.append((len(missing), r.get('Arquivo', '?'), missing))
    process_missing.sort(reverse=True)

    lines.append(f'{H2}Top 20 processos com mais campos faltando (revisar)')
    lines.append('')
    if markdown:
        lines.append('| # | Arquivo | Campos faltando |')
        lines.append('|---:|---|---|')
    for i, (n_miss, arq, missing) in enumerate(process_missing[:20], 1):
        miss_str = ', '.join(missing[:5])
        if len(missing) > 5:
            miss_str += f' (+{len(missing)-5})'
        if markdown:
            lines.append(f'| {n_miss} | {CODE}{arq}{CODE} | {miss_str} |')
        else:
            lines.append(f'  {n_miss}× {arq[:55]}: {miss_str}')
    lines.append('')

    # === 6. Anomalias ===
    all_anomalies = []
    for r in data:
        issues = _detectar_anomalias(r)
        if issues:
            all_anomalies.append((r.get('Arquivo', '?'), issues))

    lines.append(f'{H2}Anomalias detectadas (valores suspeitos)')
    lines.append('')
    if not all_anomalies:
        lines.append('  Nenhuma anomalia detectada.')
    else:
        lines.append(f'  {len(all_anomalies)} processos com pelo menos 1 anomalia:')
        for arq, issues in all_anomalies[:30]:
            lines.append(f'  {CODE}{arq[:55]}{CODE}')
            for it in issues:
                lines.append(f'    - {it}')
        if len(all_anomalies) > 30:
            lines.append(f'  ... + {len(all_anomalies) - 30} processos com anomalias')
    lines.append('')

    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description='Quality report do extrator')
    parser.add_argument('--md', action='store_true', help='Output em markdown')
    parser.add_argument('--vara', help='Filtrar por vara (substring)')
    parser.add_argument('--trt', help='Filtrar por TRT (ex: TRT2, TRT15)')
    parser.add_argument('--results', default='extrator/Dados/json/results.json',
                        help='Path para results.json')
    args = parser.parse_args()

    results_path = Path(args.results)
    if not results_path.exists():
        # tentar relativo a este script
        results_path = Path(__file__).parent.parent / 'Dados' / 'json' / 'results.json'
        if not results_path.exists():
            print(f'ERRO: results.json não encontrado em {args.results}')
            return 1

    data = json.loads(results_path.read_text(encoding='utf-8'))
    report = gerar_relatorio(
        data,
        filter_vara=args.vara,
        filter_trt=args.trt,
        markdown=args.md,
    )
    print(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
