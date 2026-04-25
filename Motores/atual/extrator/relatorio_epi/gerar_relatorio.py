"""Orchestrador do Relatório Pericial de EPIs.

Junta dados de:
  - processos (extrator)         → reclamante, cargo, admissão, demissão, agentes
  - epi_entregas (Supabase)      → entregas registradas
  - epi_correlacao.json          → matriz Agente → EPI requerido
  - analise_temporal             → cálculo de cobertura/gaps

Produz:
  - DOCX (output_docx.py)        → para anexar ao laudo
  - JSON (output_json.py)        → para integração programática

Uso programático:
    from extrator.relatorio_epi.gerar_relatorio import gerar
    relatorio = gerar('1001424-29.2025.5.02.0511')
    relatorio['conclusao_por_agente']  # dict {agente: status}
    relatorio['docx_path']             # Path do arquivo DOCX
    relatorio['json_path']             # Path do arquivo JSON

CLI:
    python3 -m extrator.relatorio_epi <NUMERO_PROCESSO> [--output docx,json]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from .analise_temporal import (
    Periodo,
    analisar_cobertura_agente,
    calcular_periodo_exposto,
    parse_date,
)
from .correlacao_epi import (
    list_supported_agents,
    list_uncovered_agents,
    parse_agentes_string,
)


def _query_supabase(numero_processo: str) -> dict:
    """Busca dados do processo + entregas no Supabase.

    Returns:
        dict com {processo, entregas} ou raises se não encontra.
    """
    from urllib.parse import quote
    from database.supabase_client import _get

    # Buscar processo (extração)
    processos = _get(
        f"processos?numero_processo=eq.{quote(numero_processo)}"
        f"&select=*&limit=1"
    )
    if not processos:
        raise ValueError(f'Processo {numero_processo} não encontrado em Supabase.processos')
    processo = processos[0]

    # Buscar entregas de EPI
    entregas = _get(
        f"epi_entregas?numero_processo=eq.{quote(numero_processo)}"
        f"&order=data_entrega"
    )

    return {'processo': processo, 'entregas': entregas or []}


def _query_results_json(numero_processo: str, results_path: Optional[Path] = None) -> dict:
    """Busca dados do processo no results.json local (fallback / standalone).

    Útil para rodar relatório SEM Supabase, usando apenas o output do extrator.
    """
    if results_path is None:
        results_path = Path(__file__).parent.parent / 'Dados' / 'json' / 'results.json'
    if not results_path.exists():
        raise FileNotFoundError(f'results.json não encontrado em {results_path}')

    data = json.loads(results_path.read_text(encoding='utf-8'))
    for r in data:
        if numero_processo in (r.get('Número do Processo') or '') or \
           numero_processo in (r.get('Arquivo') or ''):
            return {'processo': r, 'entregas': r.get('EPIs Fornecidos') or []}
    raise ValueError(f'Processo {numero_processo} não encontrado em results.json')


def _normalizar_processo_data(processo: dict) -> dict:
    """Normaliza campos do processo independente da fonte (Supabase vs results.json).

    Returns:
        dict canônico:
          {
              numero, reclamante, reclamada, cargo, perito,
              admissao, demissao, contrato_vigente,
              insalubridade: list[str], periculosidade: list[str],
              vara, trt, juiz
          }
    """
    # Mapping bilateral: chaves Supabase OU results.json
    def get_first(d, *keys, default=''):
        for k in keys:
            v = d.get(k)
            if v:
                return v
        return default

    insal_raw = get_first(processo,
                           'Insalubridade', 'insalubridade',
                           default='')
    peric_raw = get_first(processo,
                           'Periculosidade', 'periculosidade',
                           default='')

    return {
        'numero': get_first(processo, 'Número do Processo', 'numero_processo'),
        'reclamante': get_first(processo,
                                 'Reclamante', 'reclamante',
                                 'reclamante_nome'),
        'reclamada': get_first(processo,
                                'Reclamada', 'reclamada',
                                'reclamada_nome'),
        'cargo': get_first(processo, 'Cargo', 'cargo'),
        'perito': get_first(processo,
                             'Perito Responsável', 'perito_responsavel',
                             'perito_nome'),
        'admissao': get_first(processo, 'Data de Admissão', 'data_admissao'),
        'demissao': get_first(processo, 'Data de Demissão', 'data_demissao'),
        'contrato_vigente': bool(get_first(
            processo, 'Contrato Vigente', 'contrato_vigente', default=False
        )),
        'insalubridade': parse_agentes_string(insal_raw),
        'periculosidade': parse_agentes_string(peric_raw),
        'vara': get_first(processo, 'Vara', 'vara'),
        'trt': get_first(processo,
                          'Região TRT', 'regiao_trt', 'trt_codigo'),
        'juiz': get_first(processo, 'Juiz', 'juiz', 'juiz_nome'),
    }


def gerar(
    numero_processo: str,
    fonte: str = 'auto',
    output_dir: Optional[Path] = None,
    output_formats: list[str] = None,
) -> dict:
    """Gera o relatório pericial de EPI.

    Args:
        numero_processo: '1001424-29.2025.5.02.0511'
        fonte: 'supabase' | 'local' | 'auto' (tenta Supabase, fallback local)
        output_dir: diretório de saída (default: Dados/relatorios_epi/)
        output_formats: ['docx', 'json'] (default: ambos)

    Returns:
        dict com:
          - relatorio: dict completo (estrutura abaixo)
          - docx_path: Path do .docx (se 'docx' em formats)
          - json_path: Path do .json (se 'json' em formats)
    """
    output_formats = output_formats or ['docx', 'json']

    # 1. Carregar dados
    if fonte == 'local':
        data = _query_results_json(numero_processo)
    elif fonte == 'supabase':
        data = _query_supabase(numero_processo)
    else:
        try:
            data = _query_supabase(numero_processo)
        except Exception:
            data = _query_results_json(numero_processo)

    proc = _normalizar_processo_data(data['processo'])
    entregas = data['entregas']

    # 2. Calcular período exposto
    periodo = calcular_periodo_exposto(
        proc['admissao'],
        proc['demissao'],
        contrato_vigente=proc['contrato_vigente'],
    )

    # 3. Análise por agente declarado (insalubridade + periculosidade)
    agentes_todos = proc['insalubridade'] + proc['periculosidade']
    coberturas = []
    nao_correlacionados = []

    if periodo and agentes_todos:
        for ag in agentes_todos:
            cob = analisar_cobertura_agente(ag, entregas, periodo)
            if cob:
                coberturas.append(cob)
            else:
                nao_correlacionados.append(ag)

    # 4. Montar relatório consolidado
    relatorio = {
        'meta': {
            'gerado_em': datetime.now().isoformat(),
            'versao_matriz': '1.0',
        },
        'processo': proc,
        'periodo_exposto': {
            'inicio': periodo.inicio.isoformat() if periodo else None,
            'fim': periodo.fim.isoformat() if periodo else None,
            'dias': periodo.dias if periodo else 0,
        },
        'entregas': entregas,
        'coberturas_por_agente': [_serialize_cobertura(c) for c in coberturas],
        'agentes_nao_correlacionados': nao_correlacionados,
        'agentes_suportados_pela_matriz': list_supported_agents(),
        'conclusao_por_agente': {c.agente: 'VERIFICAR' for c in coberturas},
        'alertas': _coletar_alertas(entregas, coberturas, nao_correlacionados),
    }

    # 5. Output
    if output_dir is None:
        output_dir = Path(__file__).parent.parent / 'Dados' / 'relatorios_epi'
    output_dir.mkdir(parents=True, exist_ok=True)

    safe_name = proc['numero'].replace('.', '_').replace('/', '-')
    base = f'Relatorio_EPI_{safe_name}_{datetime.now().strftime("%Y%m%d_%H%M%S")}'

    result = {'relatorio': relatorio}

    if 'json' in output_formats:
        from .output_json import write_json
        json_path = output_dir / f'{base}.json'
        write_json(relatorio, json_path)
        result['json_path'] = json_path

    if 'docx' in output_formats:
        from .output_docx import write_docx
        docx_path = output_dir / f'{base}.docx'
        write_docx(relatorio, docx_path)
        result['docx_path'] = docx_path

    return result


def _serialize_cobertura(cob) -> dict:
    """Converte CoberturaAgente em dict serializável."""
    return {
        'agente': cob.agente,
        'nr': cob.nr,
        'tipo': cob.tipo,
        'periodo_exposto': {
            'inicio': cob.periodo_exposto.inicio.isoformat(),
            'fim': cob.periodo_exposto.fim.isoformat(),
            'dias': cob.periodo_exposto.dias,
        },
        'epis_requeridos': cob.epis_requeridos,
        'entregas_relevantes': [
            {
                'data_entrega': e.data_entrega.isoformat(),
                'descricao': e.descricao,
                'ca': e.ca,
                'quantidade': e.quantidade,
                'validade_dias': e.validade_dias,
                'cobre_ate': e.periodo_coberto.fim.isoformat(),
            }
            for e in cob.entregas_relevantes
        ],
        'intervalos_descobertos': [
            {
                'inicio': p.inicio.isoformat(),
                'fim': p.fim.isoformat(),
                'dias': p.dias,
            }
            for p in cob.intervalos_descobertos
        ],
        'dias_cobertos': cob.dias_total_cobertos,
        'dias_descobertos': cob.dias_total_descobertos,
        'pct_cobertura': cob.pct_cobertura,
        'observacoes': cob.observacoes,
        'status_pericial': 'VERIFICAR',  # default — perito preenche
    }


def _coletar_alertas(entregas, coberturas, nao_correlacionados) -> list[str]:
    """Alertas de qualidade gerais sobre o conjunto de dados."""
    alertas = []

    # 1. EPIs sem CA
    sem_ca = [e for e in entregas if not e.get('ca') or e.get('ca') == 'None']
    if sem_ca:
        nomes = ', '.join(set(e.get('descricao', '') for e in sem_ca[:5]))
        alertas.append(f"{len(sem_ca)} entrega(s) sem número de CA: {nomes}")

    # 2. EPIs sem assinatura
    sem_assin = [e for e in entregas
                  if e.get('assinatura') in (False, 'False', 'false', None)]
    if sem_assin:
        alertas.append(f"{len(sem_assin)} entrega(s) sem assinatura do funcionário")

    # 3. Agentes não correlacionados
    if nao_correlacionados:
        alertas.append(
            f"Agentes sem correlação na matriz (avaliação manual): "
            f"{', '.join(nao_correlacionados)}"
        )

    # 4. Cobertura crítica (<50% para algum agente)
    for cob in coberturas:
        if cob.pct_cobertura < 50:
            alertas.append(
                f"Cobertura crítica para '{cob.agente}': "
                f"apenas {cob.pct_cobertura}% do período exposto"
            )

    return alertas


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description='Gera relatório pericial de EPIs (DOCX + JSON)'
    )
    parser.add_argument('numero_processo', help="Ex: 1001424-29.2025.5.02.0511")
    parser.add_argument('--output', default='docx,json',
                        help="Formatos: docx,json (default: ambos)")
    parser.add_argument('--fonte', choices=['supabase', 'local', 'auto'],
                        default='auto')
    parser.add_argument('--output-dir', help='Diretório de saída')
    args = parser.parse_args()

    output_dir = Path(args.output_dir) if args.output_dir else None
    formats = [f.strip() for f in args.output.split(',') if f.strip()]

    try:
        result = gerar(
            args.numero_processo,
            fonte=args.fonte,
            output_dir=output_dir,
            output_formats=formats,
        )
    except Exception as e:
        print(f'ERRO: {type(e).__name__}: {e}', file=sys.stderr)
        return 1

    print(f"\n✓ Relatório gerado para {args.numero_processo}")
    if 'docx_path' in result:
        print(f"  DOCX: {result['docx_path']}")
    if 'json_path' in result:
        print(f"  JSON: {result['json_path']}")
    print(f"  Agentes analisados: {len(result['relatorio']['coberturas_por_agente'])}")
    if result['relatorio']['agentes_nao_correlacionados']:
        print(f"  Não correlacionados: {result['relatorio']['agentes_nao_correlacionados']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
