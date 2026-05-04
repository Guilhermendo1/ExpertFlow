"""Consulta a tabela `epi_catalogo` do Supabase para enriquecer dados de CA.

A `epi_catalogo` armazena dados públicos de cada CA (Certificado de
Aprovação) de EPI: descrição oficial, fabricante, validade legal, tipo.

São dados complementares ao que extraímos via OCR — usados para:
  - Mostrar fabricante na tabela de entregas
  - Alertar quando CA está VENCIDO (validade < data da entrega)
  - Validar tipo do EPI vs agente declarado

Quando catálogo NÃO tem o CA, retorna None e o relatório usa apenas
os dados conservadores da matriz estática.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Optional


def _parse_iso_date(s) -> Optional[date]:
    """Parse de string ISO ou DD/MM/YYYY."""
    if not s:
        return None
    if isinstance(s, date):
        return s
    s = str(s).strip()
    if s in ('None', '', 'null'):
        return None
    for fmt in ['%Y-%m-%d', '%d/%m/%Y', '%Y-%m-%dT%H:%M:%S']:
        try:
            return datetime.strptime(s[:10] if 'T' not in s else s, fmt).date()
        except ValueError:
            continue
    return None


def _is_empty(v) -> bool:
    return v is None or str(v).strip() in ('', 'None', 'null')


def consultar_ca(ca_number: str, hoje: Optional[date] = None) -> Optional[dict]:
    """Busca um CA no `epi_catalogo` Supabase e retorna dict normalizado.

    Args:
        ca_number: número do CA (string, sem prefixo 'CA')
        hoje: data de referência para checar validade (default: today)

    Returns:
        dict normalizado:
          {
            'ca': '36817',
            'descricao': 'Protetor Auricular tipo plug',
            'fabricante': '3M do Brasil Ltda',  # ou None
            'tipo': 'auditivo',                   # ou None
            'validade': date(2025, 8, 18),       # ou None
            'validade_status': 'valido' | 'vencido' | 'desconhecido',
            'dias_para_vencer': 90,              # ou None se sem validade
            'enriquecido': True,                 # tem fabricante OU validade
          }
        ou None se CA não está no catálogo.
    """
    if not ca_number or str(ca_number).strip() in ('', 'None'):
        return None

    ca_clean = str(ca_number).strip()
    if not ca_clean.replace('CA', '').replace(' ', '').isdigit():
        return None
    ca_clean = ca_clean.replace('CA', '').replace(' ', '')

    try:
        from urllib.parse import quote
        from database.supabase_client import _get
        rows = _get(f'epi_catalogo?ca=eq.{quote(ca_clean)}&limit=1')
    except Exception:
        return None

    if not rows:
        return None
    row = rows[0]

    # Normalização
    validade = _parse_iso_date(row.get('validade'))
    hoje = hoje or date.today()

    if validade is None:
        validade_status = 'desconhecido'
        dias_para_vencer = None
    elif validade < hoje:
        validade_status = 'vencido'
        dias_para_vencer = (validade - hoje).days  # negativo
    else:
        validade_status = 'valido'
        dias_para_vencer = (validade - hoje).days

    fabricante = None if _is_empty(row.get('fabricante')) else row['fabricante']
    tipo = None if _is_empty(row.get('tipo')) else row['tipo']
    descricao = None if _is_empty(row.get('descricao')) else row['descricao']

    return {
        'ca': ca_clean,
        'descricao': descricao,
        'fabricante': fabricante,
        'tipo': tipo,
        'validade': validade,
        'validade_status': validade_status,
        'dias_para_vencer': dias_para_vencer,
        'enriquecido': bool(fabricante or validade),
        'fonte': row.get('fonte'),
    }


def consultar_cas_em_lote(ca_numbers: list, hoje: Optional[date] = None) -> dict:
    """Versão batch: busca múltiplos CAs em uma única consulta.

    Returns:
        dict {ca_number: dict_consultar_ca | None}
    """
    if not ca_numbers:
        return {}

    # Limpar e deduplicar
    cas_clean = []
    for ca in ca_numbers:
        if not ca:
            continue
        c = str(ca).strip().replace('CA', '').replace(' ', '')
        if c and c.isdigit():
            cas_clean.append(c)
    cas_clean = list(set(cas_clean))

    if not cas_clean:
        return {}

    try:
        from urllib.parse import quote
        from database.supabase_client import _get
        in_clause = ','.join(quote(c) for c in cas_clean)
        rows = _get(f'epi_catalogo?ca=in.({in_clause})&select=*&limit=200')
    except Exception:
        rows = None

    rows = rows or []
    by_ca = {r['ca']: r for r in rows}
    hoje = hoje or date.today()

    result = {}
    for ca in cas_clean:
        if ca not in by_ca:
            result[ca] = None
            continue
        # Reutiliza lógica de consultar_ca (sem refazer query)
        row = by_ca[ca]
        validade = _parse_iso_date(row.get('validade'))
        if validade is None:
            validade_status = 'desconhecido'
            dias_para_vencer = None
        elif validade < hoje:
            validade_status = 'vencido'
            dias_para_vencer = (validade - hoje).days
        else:
            validade_status = 'valido'
            dias_para_vencer = (validade - hoje).days

        fabricante = None if _is_empty(row.get('fabricante')) else row['fabricante']
        tipo = None if _is_empty(row.get('tipo')) else row['tipo']
        descricao = None if _is_empty(row.get('descricao')) else row['descricao']

        result[ca] = {
            'ca': ca,
            'descricao': descricao,
            'fabricante': fabricante,
            'tipo': tipo,
            'validade': validade,
            'validade_status': validade_status,
            'dias_para_vencer': dias_para_vencer,
            'enriquecido': bool(fabricante or validade),
            'fonte': row.get('fonte'),
        }
    return result


def listar_cas_incompletos(ca_numbers: list) -> list:
    """Retorna lista de CAs que estão no catálogo mas SEM fabricante OU validade.

    Útil para o gatilho de enriquecimento automático.
    """
    catalogo = consultar_cas_em_lote(ca_numbers)
    incompletos = []
    for ca, info in catalogo.items():
        if info is None:
            # CA nem está no catálogo → também incompleto (precisa crawler)
            incompletos.append(ca)
        elif not info['enriquecido']:
            incompletos.append(ca)
    return incompletos
