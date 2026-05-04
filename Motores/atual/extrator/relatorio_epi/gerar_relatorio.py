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
from .catalogo_consulta import consultar_cas_em_lote, listar_cas_incompletos
from .correlacao_epi import (
    list_supported_agents,
    list_uncovered_agents,
    parse_agentes_string,
)
from .supabase_persistence import save_relatorio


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


def _enriquecer_cas_lazy(entregas: list, log_callback=None) -> dict:
    """Gatilho automático demand-driven: enriquece CAs incompletos via crawler.

    Para cada CA das entregas que está no catálogo SEM fabricante/validade
    (ou nem está no catálogo), chama o crawler do consultaca.com.

    NÃO bloqueia se o crawler falhar — apenas registra falha e continua
    com dados existentes.

    Args:
        entregas: lista de dicts com 'ca'
        log_callback: função opcional para reportar progresso

    Returns:
        dict {ca: {success: bool, dados: dict|None, erro: str|None}}
    """
    cas = [str(e.get('ca') or '').replace('CA', '').replace(' ', '').strip()
            for e in entregas]
    cas = [c for c in cas if c and c.isdigit()]

    if not cas:
        return {}

    incompletos = listar_cas_incompletos(cas)
    if not incompletos:
        if log_callback:
            log_callback(f"Todos os {len(cas)} CA(s) já enriquecidos no catálogo")
        return {}

    if log_callback:
        log_callback(f"Enriquecendo {len(incompletos)} CA(s) via crawler...")

    # Importação lazy do crawler (evita dependência circular se crawler falhar)
    try:
        from agente_pesquisa.crawler import crawl_ca
        from urllib.parse import quote
        from database.supabase_client import _get, _patch, _post
    except ImportError as e:
        if log_callback:
            log_callback(f"Crawler indisponível ({e}); pulando enriquecimento")
        return {}

    resultados = {}
    for ca in incompletos:
        try:
            data = crawl_ca(ca)
            if not data or len(data) <= 2:
                resultados[ca] = {'success': False, 'erro': 'sem_dados', 'dados': None}
                continue

            # Validar e normalizar dados
            update = {'fonte': 'consultaca'}
            if data.get('validade'):
                try:
                    d, m, y = data['validade'].split('/')
                    update['validade'] = f'{y}-{m}-{d}'
                except (ValueError, AttributeError):
                    pass
            # Filtrar lixo de fabricante/tipo (regex pega texto promocional)
            for campo in ['fabricante', 'tipo']:
                v = (data.get(campo) or '').strip()
                if v and len(v) < 200 and not any(c in v for c in ['<', '>', '$']):
                    update[campo] = v

            # Atualizar (UPDATE se já existe; INSERT se novo)
            existing = _get(f"epi_catalogo?ca=eq.{quote(ca)}&select=ca&limit=1")
            if existing:
                _patch(f"epi_catalogo?ca=eq.{quote(ca)}", update)
            else:
                update['ca'] = ca
                update['descricao'] = data.get('descricao') or ''
                _post('epi_catalogo', [update])

            resultados[ca] = {'success': True, 'dados': update, 'erro': None}
        except Exception as e:
            resultados[ca] = {'success': False, 'erro': str(e)[:80], 'dados': None}

    if log_callback:
        ok = sum(1 for r in resultados.values() if r['success'])
        log_callback(f"Enriquecimento: {ok}/{len(incompletos)} CA(s) atualizados")

    return resultados


def gerar(
    numero_processo: str,
    fonte: str = 'auto',
    output_dir: Optional[Path] = None,
    output_formats: list[str] = None,
    enriquecer: bool = True,
    persistir: bool = True,
) -> dict:
    """Gera o relatório pericial de EPI.

    Args:
        numero_processo: '1001424-29.2025.5.02.0511'
        fonte: 'supabase' | 'local' | 'auto' (tenta Supabase, fallback local)
        output_dir: diretório de saída (default: Dados/relatorios_epi/)
        output_formats: ['docx', 'json'] (default: ambos)
        enriquecer: se True (default), dispara enriquecimento lazy de CAs
                    incompletos via crawler do consultaca.com antes de gerar
                    o relatório (Nível 2 — gatilho automático demand-driven).
        persistir: se True (default), grava registro em relatorios_epi
                   (Supabase) e tenta upload dos arquivos para Storage.
                   Falhas não interrompem geração local.

    Returns:
        dict com:
          - relatorio: dict completo
          - docx_path: Path do .docx
          - json_path: Path do .json
          - enriquecimento: dict {ca: success|erro} se enriquecer=True
          - relatorio_id: UUID do registro em Supabase (se persistir=True)
    """
    import time
    _t_start = time.time()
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

    # 1b. Gatilho automático: enriquecer CAs incompletos via crawler
    enriquecimento = {}
    if enriquecer and entregas:
        msgs = []
        enriquecimento = _enriquecer_cas_lazy(
            entregas,
            log_callback=lambda m: msgs.append(m),
        )
        for m in msgs:
            print(f'  → {m}')

    # 1c. Buscar dados enriquecidos do catálogo (após enriquecimento)
    cas_unicos = list({str(e.get('ca') or '').replace('CA', '').replace(' ', '').strip()
                        for e in entregas if e.get('ca')})
    cas_unicos = [c for c in cas_unicos if c and c.isdigit()]
    enriched_cas = consultar_cas_em_lote(cas_unicos) if cas_unicos else {}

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

    # 4. Detectar alertas de CA vencido
    cas_vencidos = []
    for ca, info in enriched_cas.items():
        if info and info['validade_status'] == 'vencido':
            dias_vencido = abs(info.get('dias_para_vencer') or 0)
            cas_vencidos.append({
                'ca': ca,
                'descricao': info.get('descricao'),
                'validade': info['validade'].isoformat() if info.get('validade') else None,
                'dias_vencido': dias_vencido,
            })

    # 5. Montar relatório consolidado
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
        'enriched_cas': {k: _serialize_ca_info(v) for k, v in enriched_cas.items() if v},
        'cas_vencidos': cas_vencidos,
        'coberturas_por_agente': [_serialize_cobertura(c) for c in coberturas],
        'agentes_nao_correlacionados': nao_correlacionados,
        'agentes_suportados_pela_matriz': list_supported_agents(),
        'conclusao_por_agente': {c.agente: 'VERIFICAR' for c in coberturas},
        'alertas': _coletar_alertas(entregas, coberturas, nao_correlacionados,
                                     cas_vencidos),
    }

    # 5. Output
    if output_dir is None:
        output_dir = Path(__file__).parent.parent / 'Dados' / 'relatorios_epi'
    output_dir.mkdir(parents=True, exist_ok=True)

    safe_name = proc['numero'].replace('.', '_').replace('/', '-')
    base = f'Relatorio_EPI_{safe_name}_{datetime.now().strftime("%Y%m%d_%H%M%S")}'

    result = {'relatorio': relatorio, 'enriquecimento': enriquecimento}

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

    # 6. Persistir em Supabase (registro + upload Storage best-effort)
    if persistir:
        duration_ms = int((time.time() - _t_start) * 1000)
        try:
            relatorio_id = save_relatorio(
                relatorio,
                docx_path=result.get('docx_path'),
                json_path=result.get('json_path'),
                duration_ms=duration_ms,
                cost_usd=0,  # zero hoje (regex+crawler grátis); LLM se houver
                enriquecimento=enriquecimento,
            )
            if relatorio_id:
                result['relatorio_id'] = relatorio_id
                relatorio['meta']['relatorio_id'] = relatorio_id
        except Exception as e:
            print(f'  ⚠ Falha ao persistir em Supabase: {e}')

    return result


def _serialize_ca_info(info: dict) -> dict:
    """Serializa dict do catalogo_consulta para JSON-friendly."""
    if not info:
        return {}
    return {
        **info,
        'validade': info['validade'].isoformat() if info.get('validade') else None,
    }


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


def _coletar_alertas(entregas, coberturas, nao_correlacionados,
                      cas_vencidos=None) -> list[str]:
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

    # 5. CAs vencidos (validade legal expirou — EPI legalmente irregular)
    for cv in (cas_vencidos or []):
        alertas.append(
            f"⚠ CA {cv['ca']} VENCIDO há {cv['dias_vencido']} dias "
            f"(validade: {cv['validade']}) — EPI legalmente irregular"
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
    parser.add_argument('--no-enrich', action='store_true',
                        help='Pula enriquecimento de CAs via crawler '
                             '(útil para testes ou quando offline)')
    parser.add_argument('--no-persist', action='store_true',
                        help='Pula persistência em Supabase (relatorios_epi). '
                             'Útil para testes locais.')
    args = parser.parse_args()

    output_dir = Path(args.output_dir) if args.output_dir else None
    formats = [f.strip() for f in args.output.split(',') if f.strip()]

    try:
        result = gerar(
            args.numero_processo,
            fonte=args.fonte,
            output_dir=output_dir,
            output_formats=formats,
            enriquecer=not args.no_enrich,
            persistir=not args.no_persist,
        )
    except Exception as e:
        print(f'ERRO: {type(e).__name__}: {e}', file=sys.stderr)
        return 1

    print(f"\n✓ Relatório gerado para {args.numero_processo}")
    if 'docx_path' in result:
        print(f"  DOCX: {result['docx_path']}")
    if 'json_path' in result:
        print(f"  JSON: {result['json_path']}")
    if 'relatorio_id' in result:
        print(f"  Supabase ID: {result['relatorio_id']}")
    print(f"  Agentes analisados: {len(result['relatorio']['coberturas_por_agente'])}")
    if result['relatorio']['agentes_nao_correlacionados']:
        print(f"  Não correlacionados: {result['relatorio']['agentes_nao_correlacionados']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
