"""Benchmark do extrator — mede tempo de process_file em processos âncora.

Ferramenta manual para detectar regressões de performance. Não roda em CI
(resultados dependem da máquina), mas pode ser rodado antes/depois de
refactors grandes para garantir que não houve degradação significativa.

Uso:
    cd Motores/atual
    PYTHONPATH=. python3 -m extrator.scripts.bench_extrator

Output: tabela com tempo por processo + média, comparado com baseline
salvo em extrator/scripts/bench_baseline.json (se existir).

Para gravar novo baseline (após otimização bem-sucedida):
    PYTHONPATH=. python3 -m extrator.scripts.bench_extrator --save

Alertas (vs baseline):
    Verde:    dentro de ±20% do baseline
    Amarelo:  20-50% mais lento (investigar)
    Vermelho: >50% mais lento (provável regressão)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Processos para bench (mesmos âncoras do golden test + 3 extras de tamanhos diversos)
BENCH_SAMPLES = [
    'Processo_0010471-24.2025.5.15.0045',    # TRT15, 33MB pdf (grande)
    'Processo_1000023-34.2024.5.02.0089',    # 89ª Vara, processo médio com contestação
    'Processo_1000051-23.2026.5.02.0221-1',  # AJUDE 4.0 (vara virtual)
    'Processo_1000042-95.2025.5.02.0221',    # Núcleo 4.0 com quesitos completos
    'Processo_1000023-34.2024.5.02.0089',    # Repetir para detectar cache
]

BASELINE_PATH = Path(__file__).parent / 'bench_baseline.json'


def _colorize(delta_pct: float) -> str:
    """Cor baseado em % de diferença vs baseline."""
    if delta_pct < 20:
        return '\033[32m'  # green
    elif delta_pct < 50:
        return '\033[33m'  # yellow
    else:
        return '\033[31m'  # red


def main() -> int:
    save_baseline = '--save' in sys.argv

    # Ajustar cwd + path
    target = Path(__file__).parent.parent.parent  # Motores/atual/
    os.chdir(target / 'extrator')  # process_file precisa estar em extrator/ para achar Dados/
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))

    from extrator.extract_final import process_file

    baseline = {}
    if BASELINE_PATH.exists():
        baseline = json.loads(BASELINE_PATH.read_text())

    print('=' * 80)
    print(f'{"Processo":<55} {"Tempo":>8} {"Baseline":>10} {"Δ":>8}')
    print('-' * 80)

    times = []
    for arq in BENCH_SAMPLES:
        t0 = time.perf_counter()
        try:
            # Silenciar logs para medir só tempo
            import logging
            logging.getLogger('smartflow.extractor').setLevel(logging.ERROR)
            _ = process_file(arq, perito_name='')
        except Exception as e:
            print(f'  {arq[:55]:<55} ERRO: {type(e).__name__}: {e}')
            continue
        dt = time.perf_counter() - t0
        times.append((arq, dt))
        base = baseline.get(arq)
        if base is None:
            base_str = '---'
            delta_str = '---'
        else:
            delta = dt - base
            delta_pct = abs(delta / base * 100)
            color = _colorize(delta_pct)
            sign = '+' if delta > 0 else ''
            base_str = f'{base:.2f}s'
            delta_str = f'{color}{sign}{delta_pct:.1f}%\033[0m'
        print(f'  {arq[:55]:<55} {dt:>6.2f}s {base_str:>10} {delta_str:>12}')

    if not times:
        print('Nenhum processo processado com sucesso.')
        return 1

    avg = sum(t for _, t in times) / len(times)
    print('-' * 80)
    print(f'  {"MÉDIA":<55} {avg:>6.2f}s  ({len(times)} amostras)')
    print('=' * 80)

    if save_baseline:
        new_baseline = {arq: dt for arq, dt in times}
        BASELINE_PATH.write_text(json.dumps(new_baseline, indent=2))
        print(f'\nBaseline salvo em {BASELINE_PATH}')
    elif not baseline:
        print(f'\nNenhum baseline encontrado.')
        print(f'Para gravar baseline: python3 -m extrator.scripts.bench_extrator --save')

    return 0


if __name__ == '__main__':
    sys.exit(main())
