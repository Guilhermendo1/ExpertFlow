"""
create_supabase.py — Grava dados extraídos do pipeline no Supabase PostgreSQL.
Substitui create_excel.py mantendo mesma lógica de UPSERT e MANUAL_COLS.

Modo UPSERT:
  - Processos existentes (por Número do Processo) → atualiza colunas do pipeline
  - Processos novos → adiciona
  - Colunas manuais (Status, Honorários, etc.) → preservadas intactas
  - Nunca sobrescreve campo manual com valor vazio do pipeline
"""
import json, os, re, sys
from pathlib import Path

# Pacote `smartflow` instalado em editable mode (pip install -e .)
from database.supabase_client import (
    upsert_processo, get_processo_id,
    upsert_processo_peritos, upsert_agentes, upsert_quesitos,
    get_or_create_perito, _get, _patch,
    upsert_empresa, upsert_processo_empresas, upsert_acompanhantes,
    upsert_reclamante, vincular_reclamante_processo,
    upsert_advogado, vincular_advogado_processo,
    upsert_assistente_tecnico, vincular_assistente_processo,
    upsert_honorario,
)
from extrator.utils.text import normalize_name

# ── Caminhos ──────────────────────────────────────────────────────────────────
RESULTS_PATH = "Dados/json/results.json"

# ── Mapeamento: json_key (pipeline) → coluna SQL (tabela processos) ────────
# Alinhado com schema reestruturado 2026-03-23
FIELD_MAP = {
    # --- Identificação (CAPA) ---
    "Número do Processo":             "numero_processo",
    "Região TRT":                     "regiao_trt",
    "Reclamante":                     "reclamante_nome",
    "Valor da Causa":                 "valor_causa",
    # --- ATA de Audiência ---
    "Vara":                           "vara",
    "Pedido (Ata de Audiência)":      "pedido",
    "Endereço para Perícia":          "endereco_pericia",
    "Data da Audiência de Instrução": "data_audiencia_instrucao",
    "Juiz":                           "juiz",
    "Cidade":                         "cidade",
    # --- Petição / CTPS ---
    "Cargo":                          "cargo",
    "Cargo 2":                        "cargo_2",
    "Data Mudança Cargo 2":           "data_mudanca_cargo_2",
    "Cargo 3":                        "cargo_3",
    "Data Mudança Cargo 3":           "data_mudanca_cargo_3",
    "Data de Admissão":               "data_admissao",
    "Data de Demissão":               "data_demissao",
    # --- Intimação / Despacho ---
    "Data de Autuação":               "data_autuacao",
    "Data Autuação (-5 anos)":        "prescricao",
    "Emails":                         "emails",
    "Data Limite Entrega Laudo":      "data_limite_entrega_laudo",
    "Data Limite Impugnação":         "data_limite_esclarecimentos",
    # --- PPP / Agentes ---
    "CNAE":                           "cnae",
    "Insalubridade":                  "insalubridade",
    "Periculosidade":                 "periculosidade",
    # --- Perito / Metadata ---
    "Perito Responsável":             "perito_responsavel",
}

# Campos que SÓ o pipeline de extração grava (nunca sobrescritos por checklist/laudo)
# Equivalente ao MANUAL_COLS do create_excel.py — estes campos NÃO são tocados aqui
# pois são preenchidos pelo writeback_checklist.py ou manualmente pelo perito.

def clean_str(val):
    """Limpa valores para inserção no banco."""
    if isinstance(val, str):
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', val).strip() or None
    if isinstance(val, bool):
        return "Sim" if val else "Não"
    if isinstance(val, list):
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append('; '.join(f"{k}: {v}" for k, v in item.items() if v))
            else:
                parts.append(str(item))
        return ' | '.join(parts) or None
    return val


def safe_date(val):
    """Converte valor para formato ISO date."""
    if not val or str(val).strip() in ('', '-', 'None', 'nan'):
        return None
    from datetime import datetime
    s = str(val).strip()
    for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def main():
    # Carregar dados extraídos
    with open(RESULTS_PATH, encoding='utf-8') as f:
        data_raw = json.load(f)

    # Deduplicar: manter versão mais recente de cada processo
    seen = {}
    for rec in data_raw:
        num = str(rec.get("Número do Processo", "")).strip()
        arq = rec.get("Arquivo", "")
        if num in seen:
            if arq > seen[num]["Arquivo"]:
                seen[num] = rec
        else:
            seen[num] = rec
    data = list(seen.values())
    if len(data) < len(data_raw):
        print(f"  Dedup: {len(data_raw)} registros → {len(data)} (removidas {len(data_raw)-len(data)} versões anteriores)")

    updated = 0
    added = 0

    for record in data:
        num_proc = str(record.get("Número do Processo", "")).strip()
        if not num_proc:
            continue

        existing_id = get_processo_id(num_proc)

        # ── Montar dados do processo ──
        proc_data = {"numero_processo": num_proc}
        DATE_COLS = {"data_admissao", "data_demissao", "data_mudanca_cargo_2",
                     "data_mudanca_cargo_3", "data_autuacao", "prescricao",
                     "data_audiencia_instrucao", "data_limite_entrega_laudo",
                     "data_limite_esclarecimentos"}
        for json_key, sql_col in FIELD_MAP.items():
            val = clean_str(record.get(json_key, ""))
            if val:
                if sql_col in DATE_COLS:
                    converted = safe_date(val)
                    if converted:
                        val = converted
                    else:
                        print(f"  ⚠ Data inválida ignorada: {json_key}='{val}'")
                        continue  # não gravar data inválida
                proc_data[sql_col] = val

        # ── Metadata de qualidade (campos_faltando, LLM, multi_perito) ──
        meta = {}
        for meta_key in ['campos_faltando', 'campos_recuperados_llm', 'multi_perito',
                         'perito_tipo', 'peritos_no_processo', 'campo_origem',
                         'doc_ids_processados']:
            meta_val = record.get(meta_key)
            if meta_val is not None and meta_val != '' and meta_val != []:
                meta[meta_key] = meta_val
        if meta:
            proc_data['metadata'] = json.dumps(meta, ensure_ascii=False)

        # tipo_pericia derivado do pedido
        pedido = proc_data.get('pedido', '').lower()
        if 'insalubridade' in pedido and 'periculosidade' in pedido:
            proc_data['tipo_pericia'] = 'INS+PER'
        elif 'periculosidade' in pedido:
            proc_data['tipo_pericia'] = 'PER'
        elif 'insalubridade' in pedido:
            proc_data['tipo_pericia'] = 'INS'

        # NOTA: campo `status` DEPRECATED — use `fase` (setado após upsert pelo hook derive_fase).
        # Mantemos a coluna por compat mas não escrevemos mais nela.

        # ── Normalizar nomes (Title Case ABNT) ──
        for name_col in ('reclamante_nome', 'juiz', 'cidade', 'cargo'):
            if name_col in proc_data and proc_data[name_col]:
                proc_data[name_col] = normalize_name(proc_data[name_col])

        # Upsert processo
        result = upsert_processo(proc_data)

        if existing_id:
            pid = existing_id
            updated += 1
            action = "UPDATE"
        else:
            pid = result["id"] if result else None
            added += 1
            action = "INSERT"

        if not pid:
            print(f"  ERRO: Falha ao gravar processo {num_proc}")
            continue

        print(f"  → {action} {num_proc}")

        # ── Reclamante (catálogo + vínculo ao processo) ──
        reclamante_nome = clean_str(record.get("Reclamante", ""))
        if reclamante_nome:
            reclamante_id = upsert_reclamante(normalize_name(reclamante_nome))
            if reclamante_id and pid:
                vincular_reclamante_processo(pid, reclamante_id)

        # ── Empresas (catálogo global + vínculo ao processo) ──
        empresas_links = []
        nome_principal = clean_str(record.get("Reclamada", ""))
        if nome_principal:
            nome_norm = normalize_name(nome_principal)
            emp_id = upsert_empresa(
                nome=nome_norm,
                cnpj=clean_str(record.get("CNPJ Reclamada", "")),
                ramo_atividade=clean_str(record.get("Ramo de Atividade", "")),
                cnae=clean_str(record.get("CNAE", "")),
            )
            if emp_id:
                empresas_links.append({"empresa_id": emp_id, "ordem": 1, "principal": True})

        demais = clean_str(record.get("Demais Reclamadas", ""))
        if demais:
            cnpjs = clean_str(record.get("CNPJ Demais Reclamadas", "")) or ""
            nomes = [n.strip() for n in demais.replace("|", ";").split(";") if n.strip()]
            cnpj_list = [c.strip() for c in cnpjs.replace("|", ";").split(";")]
            for i, nome in enumerate(nomes):
                nome_norm = normalize_name(nome)
                emp_id = upsert_empresa(
                    nome=nome_norm,
                    cnpj=cnpj_list[i] if i < len(cnpj_list) and cnpj_list[i] else None,
                )
                if emp_id:
                    empresas_links.append({"empresa_id": emp_id, "ordem": i + 2, "principal": False})

        if empresas_links:
            upsert_processo_empresas(pid, empresas_links)

        # ── Peritos ──
        perito_resp = clean_str(record.get("Perito Responsável", ""))
        tipo_pericia = clean_str(record.get("perito_tipo", ""))
        peritos_str = clean_str(record.get("peritos_no_processo", ""))
        outros = [p.strip() for p in peritos_str.split("|")] if peritos_str else []

        if perito_resp:
            upsert_processo_peritos(pid, perito_resp, tipo_pericia, True, outros)

        # ── Quesitos ──
        qr = clean_str(record.get("Quesitos Reclamante", ""))
        if qr:
            upsert_quesitos(pid, "reclamante", qr)

        qd = clean_str(record.get("Quesitos Reclamada", ""))
        if qd:
            upsert_quesitos(pid, "reclamada", qd)

        # ── Agentes (do campo Insalubridade/Periculosidade do pipeline) ──
        ins = clean_str(record.get("Insalubridade", ""))
        if ins:
            agentes_ins = [a.strip() for a in ins.replace("|", ";").split(";") if a.strip()]
            upsert_agentes(pid, agentes_ins, "insalubre")

        per = clean_str(record.get("Periculosidade", ""))
        if per:
            agentes_per = [a.strip() for a in per.replace("|", ";").split(";") if a.strip()]
            upsert_agentes(pid, agentes_per, "periculoso")

        # ── Advogados ──
        advogados = record.get("Advogados", [])
        if advogados and isinstance(advogados, list):
            for adv in advogados:
                adv_id = upsert_advogado(
                    nome=adv.get("nome", ""),
                    oab=adv.get("oab", ""),
                    email=adv.get("email", ""),
                    escritorio=adv.get("escritorio", ""),
                )
                if adv_id:
                    vincular_advogado_processo(pid, adv_id, parte=adv.get("parte", ""))

        # ── Assistentes Técnicos ──
        assistentes = record.get("Assistentes Técnicos", [])
        if assistentes and isinstance(assistentes, list):
            for ast in assistentes:
                ast_id = upsert_assistente_tecnico(
                    nome=ast.get("nome", ""),
                    email=ast.get("email", ""),
                )
                if ast_id:
                    vincular_assistente_processo(pid, ast_id, parte=ast.get("parte", ""))

        # ── Fase: derivada após todos os upserts (precisa do honorário gravado) ──
        # Adiada para depois do upsert de honorário abaixo
        _deve_atualizar_fase = True

        # ── Honorários (tabela satélite — só upserta se houver sentença) ──
        if record.get("Sentença Encontrada"):
            try:
                # Converter datas DD/MM/YYYY → YYYY-MM-DD para o Supabase
                def _date_to_iso(d):
                    if not d or len(d) != 10:
                        return None
                    if "/" in d:
                        dia, mes, ano = d.split("/")
                        return f"{ano}-{mes}-{dia}"
                    return d  # já em ISO

                valor = record.get("Honorários")
                if isinstance(valor, str) and valor:
                    valor = valor.replace(",", ".")
                    try:
                        valor = float(valor)
                    except ValueError:
                        valor = None
                elif valor == "":
                    valor = None

                upsert_honorario(
                    processo_id=pid,
                    valor_arbitrado=valor,
                    pagador=clean_str(record.get("Pagador Honorários", "")),
                    data_sentenca=_date_to_iso(record.get("Data da Sentença", "")),
                    resultado_pericia=clean_str(record.get("Resultado Perícia", "")),
                    data_previsao_pagamento=_date_to_iso(record.get("Data Previsão Pagamento", "")),
                    status="aguardando",
                )
                print(f"     ↳ honorário upsert: R$ {valor or '-'} ({record.get('Pagador Honorários', '?')})")
            except Exception as _e:
                print(f"     ⚠ falha upsert honorário: {_e}")

        # ── Atualizar fase derivada (após processo + honorário gravados) ──
        if _deve_atualizar_fase:
            try:
                from database.fases import update_fase_for_numero
                fase = update_fase_for_numero(num_proc)
                if fase:
                    print(f"     ↳ fase: {fase}")
            except Exception as _e:
                print(f"     ⚠ falha atualizar fase: {_e}")

    print(f"\n  Resumo: {updated} atualizados, {added} novos")

    # ── Generate missing_report.txt ──
    missing_lines = []
    for record in data:
        faltando = record.get('campos_faltando', [])
        if faltando:
            num = record.get('Numero do Processo', record.get('Número do Processo', '?'))
            missing_lines.append(f"{num}: {', '.join(faltando)}")
    if missing_lines:
        report_path = Path('Dados/json/missing_report.txt')
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(missing_lines))
        print(f"  Missing report: {len(missing_lines)} processos com campos faltantes")


if __name__ == "__main__":
    main()

    # Self-healing: comparar extração vs Supabase após upsert
    if '--selfhealing' in sys.argv:
        from extrator.selfhealing import run_selfhealing
        print("\n" + "=" * 60)
        run_selfhealing(verbose='--verbose' in sys.argv)
