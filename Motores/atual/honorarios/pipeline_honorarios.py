#!/usr/bin/env python3
"""
SmartFlow — Pipeline de Honorários End-to-End.

Fluxo:
  1. Receber PDF/texto da sentença
  2. Extrair: valor, pagador, resultado (regex)
  3. Gravar no Supabase (honorarios + atualizar status processo)
  4. Calcular previsão de pagamento
  5. Ao confirmar pagamento → arquivar processo

Uso:
  python3 pipeline_honorarios.py <numero_processo> <sentenca.pdf>
  python3 pipeline_honorarios.py <numero_processo> --confirmar-pagamento <DD/MM/YYYY>
"""

from __future__ import annotations

import sys
import logging
from pathlib import Path
from datetime import datetime

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("honorarios_pipeline")
except ImportError:
    log = logging.getLogger("smartflow.honorarios_pipeline")


def processar_sentenca_completo(numero_processo: str, texto_ou_path: str,
                                 data_sentenca: str = None) -> dict:
    """Pipeline completo: extrai dados da sentença e grava no Supabase.

    Args:
        numero_processo: número do processo
        texto_ou_path: texto da sentença OU caminho para PDF/DOCX
        data_sentenca: data da sentença (DD/MM/YYYY) — extraída se não fornecida
    """
    import re
    from database.supabase_client import _get

    resultado = {
        "numero_processo": numero_processo,
        "status": "iniciado",
        "dados_sentenca": None,
    }

    # Se é path, converter para texto
    texto = texto_ou_path
    p = Path(texto_ou_path)
    if p.exists() and p.suffix in ('.pdf', '.docx', '.txt'):
        log.info("Convertendo %s para texto...", p.name)
        if p.suffix == '.txt':
            texto = p.read_text(encoding='utf-8', errors='ignore')
        elif p.suffix == '.pdf':
            import subprocess
            try:
                texto = subprocess.check_output(
                    ['pdftotext', '-layout', str(p), '-'],
                    stderr=subprocess.DEVNULL
                ).decode('utf-8', errors='ignore')
            except Exception as e:
                log.error("Erro ao converter PDF: %s", e)
                resultado["status"] = "erro"
                resultado["erro"] = str(e)
                return resultado
        elif p.suffix == '.docx':
            try:
                from esclarecimentos.upload_laudo import converter_para_texto
                texto = converter_para_texto(str(p))
            except Exception as e:
                log.error("Erro ao converter DOCX: %s", e)
                resultado["status"] = "erro"
                resultado["erro"] = str(e)
                return resultado

    if not texto or len(texto) < 50:
        resultado["status"] = "erro"
        resultado["erro"] = "Texto da sentença vazio ou muito curto"
        return resultado

    # Detectar data da sentença automaticamente se não fornecida
    if not data_sentenca:
        m = re.search(r'(?:São Paulo|Campinas|Rio de Janeiro|[A-Z][a-záéíóú]+),?\s*(\d{2})\s+de\s+(\w+)\s+de\s+(\d{4})', texto)
        if m:
            from extrator.extract_final import MONTHS_PT
            dia, mes_str, ano = m.group(1), m.group(2).lower(), m.group(3)
            mes_num = MONTHS_PT.get(mes_str)
            if mes_num:
                data_sentenca = f"{dia}/{mes_num:02d}/{ano}"
                log.info("Data da sentença detectada: %s", data_sentenca)

    # Extrair dados
    log.info("Extraindo dados da sentença...")
    from honorarios.controle_pagamento import processar_sentenca
    try:
        dados = processar_sentenca(numero_processo, texto, data_sentenca)
        resultado["dados_sentenca"] = dados
        resultado["status"] = "concluido"

        log.info("Sentença processada:")
        log.info("  Valor: R$ %.2f", dados.get("valor_arbitrado") or 0)
        log.info("  Pagador: %s", dados.get("pagador") or "não identificado")
        log.info("  Resultado: %s", dados.get("resultado_pericia") or "não identificado")
        if dados.get("data_previsao_pagamento"):
            log.info("  Previsão pagamento: %s", dados["data_previsao_pagamento"])

    except Exception as e:
        log.error("Erro ao processar sentença: %s", e)
        resultado["status"] = "erro"
        resultado["erro"] = str(e)

    return resultado


def confirmar_pagamento_completo(numero_processo: str, data_pagamento: str) -> dict:
    """Confirma pagamento e arquiva o processo.

    Fluxo canônico:
      1. `registrar_pagamento()` atualiza honorarios.data_pagamento + status='pago'
         e processos.fase='arquivado' numa única função atômica.
      2. Campos legados (`status_honorarios`, `data_julgamento`) atualizados em
         um segundo PATCH (mantidos por compat com create_excel e learning_loop).

    Args:
        numero_processo: número do processo
        data_pagamento: data do pagamento (DD/MM/YYYY ou YYYY-MM-DD)
    """
    from database.supabase_client import _get, _patch, registrar_pagamento

    resultado = {"numero_processo": numero_processo, "status": "iniciado"}

    procs = _get(f"processos?numero_processo=eq.{numero_processo}&select=id")
    if not procs:
        resultado["status"] = "erro"
        resultado["erro"] = f"Processo {numero_processo} não encontrado"
        return resultado
    processo_id = procs[0]["id"]

    # Normalizar data para ISO (honorarios.data_pagamento é DATE)
    try:
        d = _parse_date_br(data_pagamento)
        data_iso = d.isoformat() if d else data_pagamento
    except Exception:
        data_iso = data_pagamento

    # 1. Função canônica (honorarios.data_pagamento + fase='arquivado')
    try:
        registrar_pagamento(processo_id, data_iso)
    except Exception as e:
        resultado["status"] = "erro"
        resultado["erro"] = f"registrar_pagamento falhou: {e}"
        return resultado

    # 2. Campos legados mantidos por compat (create_excel, learning_loop)
    try:
        _patch(f"processos?id=eq.{processo_id}", {
            "status_honorarios": "pago",
            "data_julgamento": data_iso,
        })
    except Exception as e:
        log.warning("Falha ao atualizar campos legados: %s", e)

    resultado["status"] = "arquivado"
    log.info("Processo %s arquivado (pagamento %s)", numero_processo, data_pagamento)
    return resultado


# ============================================================
# WORKFLOW BATCH — listar, confirmar em massa, atualizar atrasados
# ============================================================

def _parse_date_br(s: str | None):
    if not s:
        return None
    try:
        if '-' in s and len(s) == 10:
            return datetime.strptime(s, "%Y-%m-%d").date()
        return datetime.strptime(s, "%d/%m/%Y").date()
    except ValueError:
        return None


def listar_aguardando_pagamento(filtro_pagador: str | None = None) -> list[dict]:
    """Lista honorários com status diferente de 'pago', ordenados por previsão.

    Args:
        filtro_pagador: 'uniao' | 'reclamada' | 'reclamante' | None (todos)

    Returns:
        Lista de dicts com processo_numero, pagador, valor, previsão, status e dias_atraso.
    """
    from database.supabase_client import _get
    from datetime import date

    # Pega honorarios sem data_pagamento
    query = "honorarios?select=*,processo:processos(numero_processo,reclamante_nome)"
    query += "&data_pagamento=is.null"
    query += "&order=data_previsao_pagamento.asc.nullslast"
    if filtro_pagador:
        query += f"&pagador=eq.{filtro_pagador}"

    rows = _get(query)
    hoje = date.today()
    aguardando = []
    for r in rows:
        prev = _parse_date_br(r.get('data_previsao_pagamento'))
        dias_atraso = (hoje - prev).days if prev and prev < hoje else 0
        status_calc = 'em_atraso' if dias_atraso > 0 else (r.get('status') or 'aguardando')
        proc = r.get('processo') or {}
        aguardando.append({
            'processo_numero': proc.get('numero_processo', ''),
            'reclamante': proc.get('reclamante_nome', ''),
            'pagador': r.get('pagador'),
            'valor_arbitrado': r.get('valor_arbitrado'),
            'resultado_pericia': r.get('resultado_pericia'),
            'data_sentenca': r.get('data_sentenca'),
            'data_previsao_pagamento': r.get('data_previsao_pagamento'),
            'dias_atraso': dias_atraso,
            'status': status_calc,
            'honorario_id': r.get('id'),
            'processo_id': r.get('processo_id'),
        })
    return aguardando


def atualizar_status_atrasados() -> int:
    """Marca como 'em_atraso' honorários com previsão vencida.

    Returns:
        Número de registros atualizados.
    """
    from database.supabase_client import _get, _patch
    from datetime import date

    hoje_iso = date.today().isoformat()
    # Honorários vencidos e não pagos nem já marcados
    rows = _get(
        f"honorarios?select=id,status"
        f"&data_pagamento=is.null"
        f"&data_previsao_pagamento=lt.{hoje_iso}"
    )
    count = 0
    for r in rows:
        if (r.get('status') or '').lower() == 'em_atraso':
            continue
        try:
            _patch(f"honorarios?id=eq.{r['id']}", {"status": "em_atraso"})
            count += 1
        except Exception as e:
            log.warning("Falha ao atualizar honorario %s: %s", r.get('id'), e)
    return count


def confirmar_pagamento_batch(csv_path: str) -> dict:
    """Confirma pagamentos em batch a partir de CSV.

    Formato do CSV (com header):
        numero_processo,data_pagamento
        1000023-34.2024.5.02.0089,15/03/2025
        1000051-02.2024.5.02.0089,2025-03-20

    Returns:
        dict com stats: sucesso, erros, detalhes.
    """
    import csv

    resultado = {
        'total': 0,
        'sucesso': 0,
        'erro': 0,
        'nao_encontrado': 0,
        'detalhes': [],
    }

    p = Path(csv_path)
    if not p.exists():
        resultado['erro'] = 1
        resultado['detalhes'].append({'erro': f'Arquivo não existe: {csv_path}'})
        return resultado

    with p.open(encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            resultado['total'] += 1
            numero = (row.get('numero_processo') or '').strip()
            data = (row.get('data_pagamento') or '').strip()
            if not numero or not data:
                resultado['erro'] += 1
                resultado['detalhes'].append({'linha': row, 'erro': 'campos vazios'})
                continue

            # Normalizar data para DD/MM/YYYY
            d = _parse_date_br(data)
            if not d:
                resultado['erro'] += 1
                resultado['detalhes'].append({'numero': numero, 'erro': f'data inválida: {data}'})
                continue
            data_br = d.strftime('%d/%m/%Y')

            try:
                r = confirmar_pagamento_completo(numero, data_br)
                if r.get('status') == 'arquivado':
                    resultado['sucesso'] += 1
                    resultado['detalhes'].append({'numero': numero, 'status': 'arquivado', 'data': data_br})
                elif 'não encontrado' in (r.get('erro') or ''):
                    resultado['nao_encontrado'] += 1
                    resultado['detalhes'].append({'numero': numero, 'erro': r.get('erro')})
                else:
                    resultado['erro'] += 1
                    resultado['detalhes'].append({'numero': numero, 'erro': r.get('erro', 'falha')})
            except Exception as e:
                resultado['erro'] += 1
                resultado['detalhes'].append({'numero': numero, 'erro': str(e)})

    return resultado


def gerar_relatorio_aguardando(output_csv: str | None = None) -> str:
    """Gera relatório de honorários aguardando pagamento em formato texto/CSV.

    Args:
        output_csv: se fornecido, salva CSV nesse caminho.

    Returns:
        Texto do relatório.
    """
    import csv as _csv
    import io

    rows = listar_aguardando_pagamento()

    # Summary stats
    total = len(rows)
    em_atraso = sum(1 for r in rows if r['dias_atraso'] > 0)
    total_valor = sum(float(r['valor_arbitrado'] or 0) for r in rows)
    valor_atrasado = sum(float(r['valor_arbitrado'] or 0) for r in rows if r['dias_atraso'] > 0)

    buf = io.StringIO()
    buf.write("═══ HONORÁRIOS AGUARDANDO PAGAMENTO ═══\n\n")
    buf.write(f"Total pendentes:    {total}\n")
    buf.write(f"Em atraso:          {em_atraso}\n")
    buf.write(f"Valor total:        R$ {total_valor:,.2f}\n")
    buf.write(f"Valor em atraso:    R$ {valor_atrasado:,.2f}\n\n")

    buf.write(f"{'Processo':<28} {'Pagador':<12} {'Valor':>10} {'Previsão':<12} {'Atraso':>8}  Status\n")
    buf.write("─" * 100 + "\n")
    for r in rows[:100]:
        num = (r['processo_numero'] or '')[:28]
        pag = (r['pagador'] or '?')[:12]
        val = f"R$ {float(r['valor_arbitrado'] or 0):,.2f}"
        prev = (r['data_previsao_pagamento'] or '')[:12]
        atraso = f"{r['dias_atraso']}d" if r['dias_atraso'] > 0 else "-"
        status = r['status']
        buf.write(f"{num:<28} {pag:<12} {val:>10} {prev:<12} {atraso:>8}  {status}\n")

    if len(rows) > 100:
        buf.write(f"\n... ({len(rows) - 100} outros registros não exibidos)\n")

    # CSV opcional
    if output_csv:
        with open(output_csv, 'w', encoding='utf-8', newline='') as f:
            if rows:
                writer = _csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
        buf.write(f"\nCSV salvo: {output_csv}\n")

    return buf.getvalue()


# ============================================================
# CLI
# ============================================================

_USAGE = """Uso:
  pipeline_honorarios.py <numero> <sentenca.pdf|texto>        Processa sentença
  pipeline_honorarios.py <numero> --confirmar-pagamento DATA   Confirma pagamento
  pipeline_honorarios.py --list-aguardando [--pagador X]       Lista pendentes
  pipeline_honorarios.py --atualizar-atrasados                 Marca atrasados
  pipeline_honorarios.py --confirmar-batch pagamentos.csv      Confirma em batch
  pipeline_honorarios.py --relatorio [--csv output.csv]        Gera relatório"""


if __name__ == "__main__":
    import json

    args = sys.argv[1:]
    if not args:
        print(_USAGE)
        sys.exit(1)

    # Comandos batch (sem número do processo)
    if args[0] == "--list-aguardando":
        pagador = None
        if "--pagador" in args:
            idx = args.index("--pagador")
            if idx + 1 < len(args):
                pagador = args[idx + 1]
        rows = listar_aguardando_pagamento(filtro_pagador=pagador)
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        sys.exit(0)

    if args[0] == "--atualizar-atrasados":
        n = atualizar_status_atrasados()
        print(f"Atualizados: {n}")
        sys.exit(0)

    if args[0] == "--confirmar-batch":
        if len(args) < 2:
            print("ERRO: Forneça o caminho do CSV")
            sys.exit(1)
        r = confirmar_pagamento_batch(args[1])
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        sys.exit(0)

    if args[0] == "--relatorio":
        csv_out = None
        if "--csv" in args:
            idx = args.index("--csv")
            if idx + 1 < len(args):
                csv_out = args[idx + 1]
        print(gerar_relatorio_aguardando(output_csv=csv_out))
        sys.exit(0)

    # Comandos por processo (legados)
    if len(args) < 2:
        print(_USAGE)
        sys.exit(1)

    numero = args[0]

    if "--confirmar-pagamento" in args:
        idx = args.index("--confirmar-pagamento")
        data = args[idx + 1] if idx + 1 < len(args) else None
        if not data:
            print("ERRO: Data de pagamento obrigatória (DD/MM/YYYY)")
            sys.exit(1)
        result = confirmar_pagamento_completo(numero, data)
    else:
        result = processar_sentenca_completo(numero, args[1])

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
