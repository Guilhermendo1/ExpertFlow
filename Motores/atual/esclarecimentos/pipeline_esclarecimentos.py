#!/usr/bin/env python3
"""
SmartFlow — Pipeline de Esclarecimentos End-to-End.

Fluxo completo:
  1. Upload do laudo finalizado (DOCX/PDF → texto)
  2. Resumo estruturado via Claude Sonnet
  3. Indexação RAG (chunks + embeddings)
  4. Detecção de novos documentos (impugnações)
  5. Extração de perguntas
  6. Geração de respostas sugeridas via RAG + Sonnet
  7. Cobrança de 10 créditos via billing

Uso:
  python3 pipeline_esclarecimentos.py <numero_processo> <laudo.docx> [pdf_atualizado.pdf]

Cobra 10 créditos do perito via wallet.
"""

import sys
import logging

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("esclarecimentos_pipeline")
except ImportError:
    log = logging.getLogger("smartflow.esclarecimentos_pipeline")


def executar_esclarecimentos(numero_processo: str, laudo_path: str,
                              pdf_atualizado: str = None,
                              perito_id: str = None,
                              skip_billing: bool = False) -> dict:
    """Executa o pipeline completo de esclarecimentos.

    Args:
        numero_processo: número do processo
        laudo_path: caminho para o laudo finalizado (.docx ou .pdf)
        pdf_atualizado: caminho para o PDF atualizado com impugnações (opcional)
        perito_id: UUID do perito (para billing)
        skip_billing: pular cobrança de créditos

    Returns:
        dict com resumo, perguntas, respostas_sugeridas, creditos_consumidos
    """
    from esclarecimentos.upload_laudo import converter_para_texto
    from esclarecimentos.resumir_laudo import gerar_resumo_estruturado
    from database.supabase_client import get_processo, _get, get_processo_id

    resultado = {
        "numero_processo": numero_processo,
        "status": "iniciado",
        "resumo": None,
        "perguntas": [],
        "respostas": [],
        "creditos_consumidos": 0,
    }

    # ── Marcar fase='esclarecimentos' (módulo pay-per-use iniciado) ──
    try:
        from database.fases import update_fase
        _pid = get_processo_id(numero_processo)
        if _pid:
            update_fase(_pid, 'esclarecimentos')
            log.info("Fase atualizada: esclarecimentos")
    except Exception as _e:
        log.warning("Não foi possível marcar fase='esclarecimentos': %s", _e)

    # ── 0. Billing: verificar créditos ──
    if not skip_billing and perito_id:
        try:
            from database.billing import verificar_creditos, consumir_creditos
            check = verificar_creditos(perito_id, "esclarecimentos")
            if not check["suficiente"]:
                resultado["status"] = "sem_creditos"
                resultado["erro"] = f"Saldo insuficiente: {check['saldo']} créditos (necessário: {check['custo']})"
                log.warning("Créditos insuficientes para esclarecimentos: %d/%d",
                            check["saldo"], check["custo"])
                return resultado
        except Exception as e:
            log.warning("Billing não disponível: %s", e)

    # ── 1. Converter laudo para texto ──
    log.info("Etapa 1/6: Convertendo laudo...")
    texto_laudo = converter_para_texto(laudo_path)
    if not texto_laudo or len(texto_laudo) < 100:
        resultado["status"] = "erro"
        resultado["erro"] = f"Não foi possível extrair texto de {laudo_path}"
        return resultado
    log.info("  Texto extraído: %d chars", len(texto_laudo))

    # ── 2. Gerar resumo estruturado ──
    log.info("Etapa 2/6: Gerando resumo...")
    resumo = gerar_resumo_estruturado(texto_laudo)
    resultado["resumo"] = resumo
    log.info("  Conclusão: %s", (resumo.get("conclusao") or "")[:80])

    # ── 3. Indexar laudo (chunks + embeddings para RAG) ──
    log.info("Etapa 3/6: Indexando laudo para RAG...")
    processo = get_processo(numero_processo)
    processo_id = processo.get("id") if processo else None

    if processo_id:
        try:
            from indexar_laudo import indexar_laudo_chunks
            n_chunks = indexar_laudo_chunks(processo_id, texto_laudo)
            log.info("  %d chunks indexados", n_chunks)
        except Exception as e:
            log.warning("  Indexação falhou (continuando sem RAG): %s", e)
    else:
        log.warning("  Processo não encontrado no Supabase — RAG limitado")

    # ── 4. Detectar novos documentos (impugnações) ──
    perguntas = []
    if pdf_atualizado:
        log.info("Etapa 4/6: Detectando novos documentos...")
        try:
            from detectar_novos_docs import detectar_novos_documentos
            from extract_final import read_full, parse_sumario

            texto_atualizado, _ = read_full(
                Path(pdf_atualizado).stem
            ) if Path(pdf_atualizado).suffix == '.txt' else (
                converter_para_texto(pdf_atualizado), 'upload'
            )

            if texto_atualizado:
                # Buscar doc_ids já processados
                doc_ids_antigos = processo.get("metadata", {}).get("doc_ids_processados", []) if processo else []
                novos = detectar_novos_documentos(texto_atualizado, doc_ids_antigos)
                log.info("  %d novos documentos detectados", len(novos))

                # ── 5. Extrair perguntas das impugnações ──
                if novos:
                    log.info("Etapa 5/6: Extraindo perguntas...")
                    from extrair_perguntas import extrair_perguntas
                    for doc in novos:
                        ps = extrair_perguntas(doc.get("texto", ""))
                        perguntas.extend(ps)
                    log.info("  %d perguntas extraídas", len(perguntas))
        except Exception as e:
            log.warning("  Detecção de novos docs falhou: %s", e)

    if not perguntas:
        log.info("Nenhuma pergunta detectada — pipeline encerrado com resumo apenas")
        resultado["status"] = "resumo_gerado"
        return resultado

    resultado["perguntas"] = perguntas

    # ── 6. Gerar respostas sugeridas ──
    log.info("Etapa 6/6: Gerando respostas...")
    from esclarecimentos.gerar_respostas import processar_esclarecimentos

    respostas = processar_esclarecimentos(
        processo_id=processo_id or "",
        perguntas=perguntas,
        resumo=resumo,
    )
    resultado["respostas"] = respostas
    log.info("  %d respostas geradas", len(respostas))

    # ── 7. Cobrar créditos ──
    if not skip_billing and perito_id:
        try:
            from database.billing import consumir_creditos
            bill = consumir_creditos(
                perito_id, "esclarecimentos",
                numero_processo=numero_processo,
                descricao=f"Esclarecimentos: {len(perguntas)} perguntas respondidas",
            )
            resultado["creditos_consumidos"] = bill["custo"]
            log.info("  Créditos: %d consumidos (saldo: %d)",
                     bill["custo"], bill["saldo_posterior"])
        except Exception as e:
            log.warning("  Cobrança falhou: %s", e)

    resultado["status"] = "concluido"
    return resultado


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import json

    if len(sys.argv) < 3:
        print("Uso: python3 pipeline_esclarecimentos.py <numero_processo> <laudo.docx> [pdf_atualizado.pdf]")
        print("  --skip-billing  Pular cobrança de créditos")
        sys.exit(1)

    numero = sys.argv[1]
    laudo = sys.argv[2]
    pdf = sys.argv[3] if len(sys.argv) > 3 and not sys.argv[3].startswith("--") else None
    skip = "--skip-billing" in sys.argv

    resultado = executar_esclarecimentos(numero, laudo, pdf, skip_billing=skip)
    print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
