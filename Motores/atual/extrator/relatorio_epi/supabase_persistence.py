"""Persistência do Relatório de EPI no Supabase.

Salva cada geração na tabela `relatorios_epi` (auditoria + faturamento +
histórico) e tenta enviar os arquivos DOCX/JSON para o bucket de Storage
'relatorios-epi' (best-effort — se falhar, mantém só localmente).

Funções públicas:
  - save_relatorio(relatorio, docx_path, json_path, duration_ms, ...) → uuid
  - upload_to_storage(file_path, storage_path) → True/False (best-effort)
  - list_relatorios(numero_processo=None, perito_id=None, limit=50) → list
  - get_relatorio(relatorio_id) → dict
  - update_status(relatorio_id, status, conclusao=None) → bool

Princípio de robustez: TUDO é best-effort. Se Supabase está fora ou tabela
não existe, retorna None/False mas NÃO interrompe a geração do relatório.
A geração local sempre conclui.
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote

log = logging.getLogger('smartflow.relatorio_epi')


def save_relatorio(
    relatorio: dict,
    docx_path: Optional[Path] = None,
    json_path: Optional[Path] = None,
    duration_ms: int = 0,
    cost_usd: float = 0,
    enriquecimento: Optional[dict] = None,
) -> Optional[str]:
    """Insere registro em `relatorios_epi`. Retorna UUID ou None se falhou.

    Args:
        relatorio: dict completo retornado por gerar_relatorio.gerar()
        docx_path, json_path: caminhos locais dos arquivos gerados
        duration_ms: tempo total de geração
        cost_usd: custo estimado (LLM + crawler)
        enriquecimento: dict com resultado do crawler {ca: {success, erro}}
    """
    try:
        from database.supabase_client import _get, _post
    except ImportError:
        log.warning('Supabase client indisponível — pulando save_relatorio')
        return None

    proc = relatorio.get('processo') or {}
    periodo = relatorio.get('periodo_exposto') or {}

    # Buscar processo_id (FK)
    processo_id = None
    numero = proc.get('numero')
    if numero:
        try:
            rows = _get(
                f'processos?numero_processo=eq.{quote(numero)}'
                f'&select=id&limit=1'
            )
            if rows:
                processo_id = rows[0]['id']
        except Exception as e:
            log.warning(f'Falha ao buscar processo_id: {e}')

    # Cobertura compacta para JSONB (queryable)
    cobertura_compact = {}
    for cob in relatorio.get('coberturas_por_agente', []):
        cobertura_compact[cob['agente']] = {
            'pct': cob['pct_cobertura'],
            'dias_cobertos': cob['dias_cobertos'],
            'dias_descobertos': cob['dias_descobertos'],
            'intervalos': cob.get('intervalos_descobertos', []),
            'tipo': cob['tipo'],
            'nr': cob['nr'],
        }

    # Enriquecimento count
    enriq_count = sum(
        1 for r in (enriquecimento or {}).values() if r.get('success')
    )

    record = {
        'processo_id': processo_id,
        'numero_processo': numero,
        'perito_nome': proc.get('perito') or None,
        'periodo_inicio': periodo.get('inicio'),
        'periodo_fim': periodo.get('fim'),
        'periodo_dias': periodo.get('dias') or 0,
        'contrato_vigente': bool(proc.get('contrato_vigente')),
        'agentes_declarados': {
            'insalubridade': proc.get('insalubridade') or [],
            'periculosidade': proc.get('periculosidade') or [],
        },
        'agentes_analisados': [
            c['agente'] for c in relatorio.get('coberturas_por_agente', [])
        ],
        'agentes_nao_correlacionados': relatorio.get(
            'agentes_nao_correlacionados', []
        ),
        'cobertura_por_agente': cobertura_compact,
        'total_entregas': len(relatorio.get('entregas') or []),
        'total_cas': len(relatorio.get('enriched_cas') or {}),
        'cas_vencidos': relatorio.get('cas_vencidos') or [],
        'alertas': relatorio.get('alertas') or [],
        'status': 'gerado',
        'docx_local_path': str(docx_path) if docx_path else None,
        'json_local_path': str(json_path) if json_path else None,
        'docx_storage_path': None,  # preenchido se upload funcionar
        'json_storage_path': None,
        'versao_matriz': (relatorio.get('meta') or {}).get('versao_matriz'),
        'duration_ms': duration_ms,
        'cost_usd': cost_usd,
        'enriquecimento_cas_count': enriq_count,
        'enriquecimento_resultado': enriquecimento or {},
    }

    try:
        result = _post('relatorios_epi', [record])
        if result and isinstance(result, list) and result:
            relatorio_id = result[0].get('id')
            log.info(f'Relatório registrado: {relatorio_id}')

            # Tentar upload dos arquivos para Storage (best-effort)
            if docx_path and Path(docx_path).exists():
                docx_storage = f'{numero}/{relatorio_id}.docx'
                if upload_to_storage(docx_path, docx_storage):
                    _update_storage_path(relatorio_id, 'docx_storage_path',
                                          docx_storage)
            if json_path and Path(json_path).exists():
                json_storage = f'{numero}/{relatorio_id}.json'
                if upload_to_storage(json_path, json_storage):
                    _update_storage_path(relatorio_id, 'json_storage_path',
                                          json_storage)

            return relatorio_id
        log.warning(f'_post retornou inesperado: {result!r}')
        return None
    except Exception as e:
        msg = str(e)
        if 'relatorios_epi' in msg and ('does not exist' in msg or '42P01' in msg
                                          or 'PGRST205' in msg):
            log.warning(
                'Tabela relatorios_epi NÃO existe — aplicar migration:\n'
                '  database/migrations/2026-04-29-relatorios-epi.sql'
            )
        else:
            log.warning(f'Falha ao salvar relatorio_epi: {e}')
        return None


def upload_to_storage(local_path, storage_path: str,
                       bucket: str = 'relatorios-epi') -> bool:
    """Faz upload de arquivo local para Supabase Storage.

    Best-effort: se bucket não existe ou falha, retorna False mas NÃO
    propaga exception.

    Args:
        local_path: caminho local do arquivo
        storage_path: path dentro do bucket (ex: '1001424-29.../uuid.docx')
        bucket: nome do bucket Supabase Storage
    """
    try:
        from database.supabase_client import _request_raw
    except ImportError:
        # Fallback: usar urllib direto
        return _upload_via_urllib(local_path, storage_path, bucket)

    return _upload_via_urllib(local_path, storage_path, bucket)


def _upload_via_urllib(local_path, storage_path: str, bucket: str) -> bool:
    """Upload via urllib (sem dep adicional)."""
    import os
    import urllib.request
    import ssl

    local_path = Path(local_path)
    if not local_path.exists():
        return False

    url_base = os.environ.get('SUPABASE_URL', '').rstrip('/')
    key = os.environ.get('SUPABASE_SERVICE_KEY') or os.environ.get('SUPABASE_KEY')
    if not url_base or not key:
        return False

    url = f'{url_base}/storage/v1/object/{bucket}/{storage_path}'
    content = local_path.read_bytes()

    # MIME type
    if str(local_path).endswith('.docx'):
        mime = ('application/vnd.openxmlformats-officedocument.'
                'wordprocessingml.document')
    elif str(local_path).endswith('.json'):
        mime = 'application/json'
    else:
        mime = 'application/octet-stream'

    req = urllib.request.Request(
        url, data=content, method='POST',
        headers={
            'Authorization': f'Bearer {key}',
            'apikey': key,                 # Storage exige ambos os headers
            'Content-Type': mime,
            'x-upsert': 'true',
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
            if resp.status in (200, 201):
                log.info(f'Upload OK: {bucket}/{storage_path}')
                return True
            return False
    except Exception as e:
        log.warning(f'Upload falhou ({bucket}/{storage_path}): {e}')
        return False


def _update_storage_path(relatorio_id: str, field: str, value: str) -> bool:
    """Atualiza um campo storage_path no registro."""
    try:
        from database.supabase_client import _patch
        _patch(f'relatorios_epi?id=eq.{relatorio_id}', {field: value})
        return True
    except Exception:
        return False


def list_relatorios(
    numero_processo: Optional[str] = None,
    perito_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
) -> list:
    """Lista relatórios gerados (para dashboard).

    Args:
        numero_processo: filtra por processo
        perito_id: filtra por perito
        status: 'gerado'|'revisado'|'arquivado'|'cancelado'
        limit: máximo de registros (default 50)
    """
    try:
        from database.supabase_client import _get
    except ImportError:
        return []

    filters = []
    if numero_processo:
        filters.append(f'numero_processo=eq.{quote(numero_processo)}')
    if perito_id:
        filters.append(f'perito_id=eq.{perito_id}')
    if status:
        filters.append(f'status=eq.{status}')

    query = '&'.join(filters) if filters else ''
    if query:
        query = '&' + query
    url = (f'relatorios_epi?select=id,numero_processo,perito_nome,'
           f'periodo_inicio,periodo_fim,total_entregas,'
           f'agentes_analisados,cas_vencidos,status,created_at'
           f'&order=created_at.desc&limit={limit}{query}')

    try:
        return _get(url) or []
    except Exception as e:
        log.warning(f'Falha ao listar relatorios_epi: {e}')
        return []


def get_relatorio(relatorio_id: str) -> Optional[dict]:
    """Busca relatório completo por ID."""
    try:
        from database.supabase_client import _get
        rows = _get(f'relatorios_epi?id=eq.{relatorio_id}&select=*&limit=1')
        return rows[0] if rows else None
    except Exception:
        return None


def update_status(
    relatorio_id: str,
    status: str,
    conclusao_pericial: Optional[str] = None,
) -> bool:
    """Atualiza status (perito muda de 'gerado' → 'revisado' → 'arquivado').

    Args:
        relatorio_id: UUID
        status: 'gerado'|'revisado'|'arquivado'|'cancelado'
        conclusao_pericial: texto da conclusão (opcional)
    """
    try:
        from database.supabase_client import _patch
    except ImportError:
        return False

    update = {'status': status}
    if conclusao_pericial is not None:
        update['conclusao_pericial'] = conclusao_pericial

    try:
        _patch(f'relatorios_epi?id=eq.{relatorio_id}', update)
        return True
    except Exception as e:
        log.warning(f'Falha ao atualizar status: {e}')
        return False
