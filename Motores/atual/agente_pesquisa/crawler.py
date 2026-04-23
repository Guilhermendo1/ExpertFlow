#!/usr/bin/env python3
"""
ExpertFlow — Agente de Pesquisa Externa (Background).

Crawla fontes externas e indexa na base de conhecimento do ExpertFlow.
Roda via cron (1x/semana) para manter a base atualizada.

Fontes:
  - consultaca.com → CAs (Certificados de Aprovação de EPIs)
  - NRs (Normas Regulamentadoras) → atualizações
  - TST jurisprudência → súmulas e decisões

Uso:
  python3 crawler.py --all              # Crawl todas as fontes
  python3 crawler.py --cas              # Só CAs
  python3 crawler.py --nrs              # Só NRs
  python3 crawler.py --jurisprudencia   # Só jurisprudência
  python3 crawler.py --dry-run          # Mostra o que faria sem gravar
"""

import sys
import json
import re
import logging
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime

# Setup paths
_BASE = Path(__file__).resolve().parent.parent

try:
    from config import get_logger, HTTP_TIMEOUT, SSL_CTX
    log = get_logger("crawler")
except ImportError:
    log = logging.getLogger("smartflow.crawler")
    HTTP_TIMEOUT = 10
    import ssl
    SSL_CTX = ssl.create_default_context()


# ============================================================
# HTTP HELPERS
# ============================================================

def _fetch_url(url: str, timeout: int = None) -> str:
    """Fetch URL content as text."""
    timeout = timeout or HTTP_TIMEOUT
    req = urllib.request.Request(url, headers={
        "User-Agent": "ExpertFlow/1.0 (research bot)",
        "Accept": "text/html,application/json",
    })
    try:
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        log.warning("Erro ao buscar %s: %s", url, e)
        return ""


# ============================================================
# CRAWLER: CAs (consultaca.com)
# ============================================================

def crawl_ca(ca_number: str) -> dict:
    """Busca informações de um CA específico no consultaca.com.

    Returns:
        dict com ca, descricao, fabricante, validade, tipo
    """
    url = f"https://consultaca.com/{ca_number}"
    html = _fetch_url(url, timeout=15)
    if not html:
        return {}

    result = {"ca": ca_number, "fonte": "consultaca"}

    # Extrair descrição do EPI
    m = re.search(r'<h1[^>]*>.*?CA\s*\d+.*?[-–]\s*(.+?)</h1>', html, re.DOTALL)
    if m:
        result["descricao"] = re.sub(r'<[^>]+>', '', m.group(1)).strip()

    # Fabricante
    m = re.search(r'Fabricante.*?<[^>]*>([^<]+)', html, re.DOTALL | re.IGNORECASE)
    if m:
        result["fabricante"] = m.group(1).strip()

    # Validade
    m = re.search(r'Validade.*?(\d{2}/\d{2}/\d{4})', html, re.IGNORECASE)
    if m:
        result["validade"] = m.group(1)

    # Tipo/categoria
    m = re.search(r'Tipo.*?<[^>]*>([^<]+)', html, re.DOTALL | re.IGNORECASE)
    if m:
        result["tipo"] = m.group(1).strip()

    return result


def crawl_cas_from_catalog(dry_run: bool = False) -> int:
    """Busca CAs que estão no catálogo mas sem dados completos."""
    from database.supabase_client import _get, _patch

    # Buscar CAs sem fabricante ou validade
    cas = _get("epi_catalogo?or=(fabricante.is.null,validade.is.null)&select=ca,descricao&limit=50")
    if not cas:
        log.info("Nenhum CA pendente de enriquecimento")
        return 0

    updated = 0
    for item in cas:
        ca_num = item.get("ca", "").strip()
        if not ca_num or not ca_num.isdigit():
            continue

        log.info("Buscando CA %s...", ca_num)
        data = crawl_ca(ca_num)

        if not data or len(data) <= 2:  # só ca + fonte
            continue

        if dry_run:
            log.info("  [DRY] CA %s: %s", ca_num, json.dumps(data, ensure_ascii=False)[:100])
            continue

        update = {"fonte": "consultaca", "updated_at": datetime.utcnow().isoformat()}
        if data.get("fabricante"):
            update["fabricante"] = data["fabricante"]
        if data.get("validade"):
            try:
                d, m, y = data["validade"].split("/")
                update["validade"] = f"{y}-{m}-{d}"
            except ValueError:
                pass
        if data.get("tipo"):
            update["tipo"] = data["tipo"]
        if data.get("descricao") and not item.get("descricao"):
            update["descricao"] = data["descricao"]

        try:
            _patch(f"epi_catalogo?ca=eq.{urllib.parse.quote(ca_num)}", update)
            updated += 1
            log.info("  CA %s atualizado: %s", ca_num, ", ".join(update.keys()))
        except Exception as e:
            log.warning("  Erro ao atualizar CA %s: %s", ca_num, e)

    log.info("CAs: %d/%d atualizados", updated, len(cas))
    return updated


# ============================================================
# CRAWLER: NRs (normas regulamentadoras)
# ============================================================

def crawl_nrs(dry_run: bool = False) -> int:
    """Verifica atualizações nas NRs relevantes para perícia."""
    from database.supabase_client import _get, _post
    from indexar_conhecimento import chunk_text, generate_embeddings

    # NRs mais relevantes para perícia trabalhista
    NR_URLS = {
        "NR-15": "https://www.gov.br/trabalho-e-emprego/pt-br/acesso-a-informacao/participacao-social/conselhos-e-orgaos-colegiados/ctpp/normas-regulamentadoras/nr-15",
        "NR-16": "https://www.gov.br/trabalho-e-emprego/pt-br/acesso-a-informacao/participacao-social/conselhos-e-orgaos-colegiados/ctpp/normas-regulamentadoras/nr-16",
        "NR-06": "https://www.gov.br/trabalho-e-emprego/pt-br/acesso-a-informacao/participacao-social/conselhos-e-orgaos-colegiados/ctpp/normas-regulamentadoras/nr-06",
        "NR-09": "https://www.gov.br/trabalho-e-emprego/pt-br/acesso-a-informacao/participacao-social/conselhos-e-orgaos-colegiados/ctpp/normas-regulamentadoras/nr-09",
    }

    indexed = 0
    for nr_name, url in NR_URLS.items():
        # Verificar se já temos esta NR indexada recentemente
        existing = _get(
            f"documentos_conhecimento?titulo=eq.{urllib.parse.quote(nr_name)}"
            f"&select=id,created_at&limit=1"
        )
        if existing:
            created = existing[0].get("created_at", "")
            if created > (datetime.utcnow().replace(day=1)).isoformat():
                log.info("NR %s já atualizada este mês, pulando", nr_name)
                continue

        log.info("Buscando %s de %s...", nr_name, url)
        html = _fetch_url(url, timeout=20)
        if not html or len(html) < 1000:
            log.warning("  %s: conteúdo insuficiente (%d chars)", nr_name, len(html))
            continue

        # Extrair texto limpo do HTML
        text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()

        if len(text) < 500:
            log.warning("  %s: texto limpo muito curto (%d chars)", nr_name, len(text))
            continue

        if dry_run:
            log.info("  [DRY] %s: %d chars extraídos", nr_name, len(text))
            continue

        # Chunkar e indexar
        chunks = chunk_text(text[:100000])  # limitar a 100K chars
        if not chunks:
            continue

        embeddings = generate_embeddings(chunks)

        # Remover chunks antigos desta NR
        try:
            from database.supabase_client import _delete
            _delete(f"documentos_conhecimento?titulo=eq.{urllib.parse.quote(nr_name)}")
        except Exception:
            pass

        # Inserir novos chunks
        records = []
        for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
            records.append({
                "titulo": nr_name,
                "tipo": "norma_regulamentadora",
                "conteudo": chunk,
                "embedding": emb,
                "metadata": {"source_url": url, "chunk_index": i, "crawled_at": datetime.utcnow().isoformat()},
            })

        try:
            _post("documentos_conhecimento", records)
            indexed += len(records)
            log.info("  %s: %d chunks indexados", nr_name, len(records))
        except Exception as e:
            log.warning("  Erro ao indexar %s: %s", nr_name, e)

    return indexed


# ============================================================
# MAIN
# ============================================================

def run_all(dry_run: bool = False):
    """Executa todos os crawlers."""
    log.info("=" * 50)
    log.info("ExpertFlow Crawler — Início (%s)", datetime.now().strftime("%Y-%m-%d %H:%M"))
    log.info("=" * 50)

    # Log pipeline run
    try:
        from database.usage_logger import start_pipeline_run, finish_pipeline_run
        run_id = start_pipeline_run(
            pipeline_type="pesquisa_externa",
            triggered_by="cron" if "--cron" in sys.argv else "cli",
        )
    except Exception:
        run_id = None

    results = {}

    if "--cas" in sys.argv or "--all" in sys.argv or len(sys.argv) == 1:
        log.info("\n── CAs (consultaca.com) ──")
        results["cas"] = crawl_cas_from_catalog(dry_run)

    if "--nrs" in sys.argv or "--all" in sys.argv or len(sys.argv) == 1:
        log.info("\n── NRs (gov.br) ──")
        results["nrs"] = crawl_nrs(dry_run)

    # Finalizar pipeline run
    if run_id:
        try:
            total = sum(results.values())
            finish_pipeline_run(run_id, status="completed", files_processed=total)
        except Exception:
            pass

    log.info("\n── Resultado ──")
    for fonte, count in results.items():
        log.info("  %s: %d itens", fonte, count)
    log.info("Concluído.")


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    if dry_run:
        log.info("MODO DRY-RUN: nenhuma alteração será feita")
    run_all(dry_run)
