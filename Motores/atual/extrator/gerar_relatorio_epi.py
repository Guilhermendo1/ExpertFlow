#!/usr/bin/env python3
"""
SmartFlow — Gerador de Relatório de EPIs para Peritos.

Gera relatório HTML/texto com EPIs extraídos, validação de CAs e alertas.
Pode ser chamado standalone ou integrado no pipeline de checklist/laudo.

Uso:
  python3 gerar_relatorio_epi.py 1001424-29.2025.5.02.0511
"""

import sys
import json
from pathlib import Path
from datetime import datetime


try:
    from config import get_logger
    log = get_logger("relatorio_epi")
except ImportError:
    import logging
    log = logging.getLogger("smartflow.relatorio_epi")

from database.supabase_client import _get
from urllib.parse import quote


def gerar_relatorio_epi(numero_processo: str) -> dict:
    """Gera relatório estruturado de EPIs para um processo.

    Returns:
        dict com: resumo, itens, alertas, validacao_cas, texto_formatado
    """
    # Buscar entregas de EPI
    entregas = _get(f"epi_entregas?numero_processo=eq.{quote(numero_processo)}&order=data_entrega")
    if not entregas:
        return {"resumo": "Nenhum EPI encontrado para este processo", "itens": [], "alertas": []}

    # Buscar catálogo de CAs para validação
    cas_unicos = list(set(e.get("ca", "") for e in entregas if e.get("ca")))
    catalogo = {}
    for ca in cas_unicos:
        if ca:
            rows = _get(f"epi_catalogo?ca=eq.{quote(ca)}&limit=1")
            if rows:
                catalogo[ca] = rows[0]

    # Montar itens do relatório
    itens = []
    alertas = []
    total_com_assinatura = 0
    total_sem_ca = 0

    for e in entregas:
        ca = e.get("ca", "")
        ca_info = catalogo.get(ca, {})

        item = {
            "descricao": e.get("descricao", ""),
            "ca": ca,
            "data_entrega": e.get("data_entrega", ""),
            "quantidade": e.get("quantidade", 1),
            "unidade": e.get("unidade", ""),
            "assinatura": e.get("assinatura", False),
            "ca_valido": bool(ca_info),
            "ca_descricao": ca_info.get("descricao", ""),
            "ca_fabricante": ca_info.get("fabricante", ""),
            "ca_validade": ca_info.get("validade", ""),
        }
        itens.append(item)

        if e.get("assinatura"):
            total_com_assinatura += 1
        if not ca:
            total_sem_ca += 1
            alertas.append(f"EPI '{e.get('descricao', '?')}' sem número de CA")
        elif not ca_info:
            alertas.append(f"CA {ca} ({e.get('descricao', '?')}) não encontrado no catálogo")
        elif ca_info.get("validade"):
            try:
                val = datetime.strptime(str(ca_info["validade"])[:10], "%Y-%m-%d")
                if val < datetime.now():
                    alertas.append(f"CA {ca} ({e.get('descricao', '?')}) VENCIDO em {val.strftime('%d/%m/%Y')}")
            except ValueError:
                pass

    # Dados do funcionário (do primeiro registro)
    funcionario = entregas[0].get("funcionario", "")
    funcao = entregas[0].get("funcao", "")
    secao = entregas[0].get("secao", "")

    resumo = {
        "total_epis": len(itens),
        "com_assinatura": total_com_assinatura,
        "sem_assinatura": len(itens) - total_com_assinatura,
        "sem_ca": total_sem_ca,
        "cas_validados": len([i for i in itens if i["ca_valido"]]),
        "cas_vencidos": len([a for a in alertas if "VENCIDO" in a]),
        "funcionario": funcionario,
        "funcao": funcao,
        "secao": secao,
    }

    # Gerar texto formatado
    texto = _formatar_texto(numero_processo, resumo, itens, alertas)

    return {
        "resumo": resumo,
        "itens": itens,
        "alertas": alertas,
        "texto_formatado": texto,
        "numero_processo": numero_processo,
    }


def _formatar_texto(numero_processo: str, resumo: dict, itens: list, alertas: list) -> str:
    """Gera texto formatado do relatório para exibição/impressão."""
    lines = []
    lines.append(f"RELATÓRIO DE EQUIPAMENTOS DE PROTEÇÃO INDIVIDUAL")
    lines.append(f"Processo: {numero_processo}")
    lines.append(f"Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    lines.append("")

    if resumo.get("funcionario"):
        lines.append(f"Funcionário: {resumo['funcionario']}")
    if resumo.get("funcao"):
        lines.append(f"Função: {resumo['funcao']}")
    if resumo.get("secao"):
        lines.append(f"Seção: {resumo['secao']}")
    lines.append("")

    lines.append(f"RESUMO")
    lines.append(f"  Total de EPIs registrados: {resumo['total_epis']}")
    lines.append(f"  Com assinatura do funcionário: {resumo['com_assinatura']}")
    lines.append(f"  Sem assinatura: {resumo['sem_assinatura']}")
    lines.append(f"  CAs validados no catálogo: {resumo['cas_validados']}")
    if resumo['sem_ca'] > 0:
        lines.append(f"  EPIs sem CA: {resumo['sem_ca']}")
    if resumo['cas_vencidos'] > 0:
        lines.append(f"  CAs vencidos: {resumo['cas_vencidos']}")
    lines.append("")

    lines.append(f"ITENS DE EPI ENTREGUES")
    lines.append(f"{'#':>3} | {'Descrição':<30} | {'CA':<10} | {'Data':<12} | {'Qtd':>3} | {'Assin.':>6}")
    lines.append("-" * 80)
    for i, item in enumerate(itens, 1):
        data = item.get("data_entrega", "")
        if data and len(data) >= 10:
            try:
                d = datetime.strptime(data[:10], "%Y-%m-%d")
                data = d.strftime("%d/%m/%Y")
            except ValueError:
                pass
        assin = "Sim" if item["assinatura"] else "Não"
        desc = item["descricao"][:30]
        ca = item["ca"] or "(sem CA)"
        lines.append(f"{i:>3} | {desc:<30} | {ca:<10} | {data:<12} | {item['quantidade']:>3} | {assin:>6}")
    lines.append("")

    if alertas:
        lines.append(f"ALERTAS ({len(alertas)})")
        for a in alertas:
            lines.append(f"  ! {a}")
        lines.append("")

    lines.append(f"VALIDAÇÃO DE CAs")
    cas_seen = set()
    for item in itens:
        ca = item.get("ca", "")
        if not ca or ca in cas_seen:
            continue
        cas_seen.add(ca)
        status = "OK" if item["ca_valido"] else "NÃO ENCONTRADO"
        fab = item.get("ca_fabricante", "")
        val = item.get("ca_validade", "")
        if val and len(val) >= 10:
            try:
                v = datetime.strptime(val[:10], "%Y-%m-%d")
                val = v.strftime("%d/%m/%Y")
                if v < datetime.now():
                    status = "VENCIDO"
            except ValueError:
                pass
        lines.append(f"  CA {ca}: {status}")
        if item["ca_descricao"]:
            lines.append(f"    Descrição: {item['ca_descricao']}")
        if fab:
            lines.append(f"    Fabricante: {fab}")
        if val:
            lines.append(f"    Validade: {val}")

    return "\n".join(lines)


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python3 gerar_relatorio_epi.py <numero_processo>")
        sys.exit(1)

    numero = sys.argv[1]
    relatorio = gerar_relatorio_epi(numero)
    print(relatorio["texto_formatado"])

    if relatorio["alertas"]:
        print(f"\n{'='*40}")
        print(f"TOTAL: {len(relatorio['alertas'])} alertas encontrados")
