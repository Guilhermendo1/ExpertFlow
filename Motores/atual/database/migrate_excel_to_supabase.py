#!/usr/bin/env python3
"""
migrate_excel_to_supabase.py — Migra Base_Pericias.xlsx → Supabase PostgreSQL.

Lê todos os 853+ processos da planilha e faz UPSERT no Supabase.
Campos manuais (status, honorários, observações, dados pós-vistoria) são preservados.

Uso:
  python3 migrate_excel_to_supabase.py              # migra tudo
  python3 migrate_excel_to_supabase.py --dry-run     # só mostra o que faria
  python3 migrate_excel_to_supabase.py --limit 10    # migra só os 10 primeiros
"""

import os, sys, re, argparse
from pathlib import Path
from datetime import datetime, date, time

# ── Caminhos ──────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent.parent.parent  # workspace root
EXCEL_PATH = BASE_DIR / "Base_Pericias.xlsx"

# ── Mapeamento: coluna Excel (header) → coluna SQL ────────────────────────────
EXCEL_TO_SQL = {
    "#":                          "numero_sequencial",
    "Status":                     "status",
    "Perito Responsável":         "perito_responsavel",
    "Número do Processo":         "numero_processo",
    "Vara":                       "vara",
    "Reclamante":                 "reclamante_nome",
    "Reclamada":                  "reclamada_nome",
    "CNPJ Reclamada":             "cnpj_reclamada",
    "Ramo de Atividade":          "ramo_atividade",
    "Demais Reclamadas":          "demais_reclamadas",
    "CNPJ Demais Reclamadas":     "cnpj_demais_reclamadas",
    "Ramo Ativ. Demais Reclamadas": "ramo_ativ_demais",
    "Laudo":                      "laudo_status",
    "Data Limite Entrega Laudo":  "data_limite_entrega_laudo",
    "Data Limite Impugnação":     "data_limite_impugnacao",
    "Pedido":                     "pedido",
    "Insalubridade":              "insalubridade",
    "Periculosidade":             "periculosidade",
    "Endereço":                   "endereco_pericia",
    "Cargo":                      "cargo",
    "Admissão":                   "data_admissao",
    "Demissão":                   "data_demissao",
    "Cargo 2":                    "cargo_2",
    "Data Mudança Cargo 2":       "data_mudanca_cargo_2",
    "Cargo 3":                    "cargo_3",
    "Data Mudança Cargo 3":       "data_mudanca_cargo_3",
    "Data de Autuação":           "data_autuacao",
    "Prescrição":                 "prescricao",
    "Cidade":                     "cidade",
    "Data Audiência Instrução":   "data_audiencia_instrucao",
    "Hora Audiência":             "hora_audiencia",
    "Juiz":                       "juiz",
    "Emails":                     "emails",
    "Honorários (R$)":            "honorarios",
    "Status Honorários":          "status_honorarios",
    "Data Julgamento":            "data_julgamento",
    "Observações":                "observacoes",
    "Quesitos Reclamante":        "_quesitos_reclamante",   # tratamento especial
    "Quesitos Reclamada":         "_quesitos_reclamada",    # tratamento especial
    # Campos abaixo vão para tabela PERICIAS (não processos)
    "Data Perícia":               "_per_data_pericia",
    "Hora Perícia":               "_per_hora_pericia",
    "Data Vistoria":              "_per_data_vistoria",
    "Hora Vistoria":              "_per_hora_vistoria",
    "Local Vistoria":             "_per_local_vistoria",
    "Acompanhantes":              "_per_acompanhantes",
    "Atividades Descritas":       "_per_atividades_descritas",
    "Equipamentos Utilizados":    "_per_equipamentos_utilizados",
    "Setor":                      "_per_setor",
    "Localização":                "_per_localizacao",
    "Construção":                 "_per_construcao",
    "Cobertura":                  "_per_cobertura",
    "Piso":                       "_per_piso",
    "Iluminação":                 "_per_iluminacao",
    "Ventilação":                 "_per_ventilacao",
    "Pé Direito (m)":            "_per_pe_direito_m",
    "Área Total (m2)":           "_per_area_total_m2",
    "EPIs Fornecidos":            "_per_epis_fornecidos",
    "EPCs Existentes":            "_per_epcs_existentes",
    "Agentes Insalubres Avaliados": "_per_agentes_insalubres_avaliados",
    "Agentes Periculosos Avaliados": "_per_agentes_periculosos_avaliados",
    "Grau de Risco NR4":          "_per_grau_risco_nr4",
    "Outras Infos Perícia":       "_per_outras_info",
    "Tipo Perícia (Perito)":      "tipo_pericia",
    "Multi-Perito":               "multi_perito",
    "Peritos no Processo":        "peritos_no_processo",
}

# Colunas de data (precisam conversão para ISO)
# Colunas de data na tabela PROCESSOS (precisam conversão para ISO)
DATE_COLS = {
    "data_limite_entrega_laudo", "data_limite_impugnacao",
    "data_admissao", "data_demissao", "data_mudanca_cargo_2",
    "data_mudanca_cargo_3", "data_autuacao", "prescricao",
    "data_audiencia_instrucao", "data_julgamento",
}

# Colunas de hora na tabela PROCESSOS
TIME_COLS = {"hora_audiencia"}

# Colunas decimais
DECIMAL_COLS = {"honorarios", "pe_direito_m", "area_total_m2"}

# Colunas booleanas
BOOL_COLS = {"multi_perito"}

# Colunas inteiras
INT_COLS = {"numero_sequencial"}


def clean_val(val):
    """Limpa valor do Excel."""
    if val is None:
        return None
    s = str(val).strip()
    if s in ('', '-', 'nan', 'NaT', 'None', 'N/A'):
        return None
    return s


def parse_date(val):
    """Converte para ISO date (YYYY-MM-DD)."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s or s in ('-', 'nan', 'NaT', 'None'):
        return None
    # DD/MM/YYYY
    m = re.match(r'^(\d{2})/(\d{2})/(\d{4})$', s)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    # YYYY-MM-DD (já ISO)
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # DD/MM/YY
    m = re.match(r'^(\d{2})/(\d{2})/(\d{2})$', s)
    if m:
        yr = int(m.group(3))
        yr = yr + 2000 if yr < 50 else yr + 1900
        return f"{yr}-{m.group(2)}-{m.group(1)}"
    return None


def parse_time(val):
    """Converte para HH:MM:SS."""
    if val is None:
        return None
    if isinstance(val, time):
        return val.strftime("%H:%M:%S")
    if isinstance(val, datetime):
        return val.strftime("%H:%M:%S")
    s = str(val).strip()
    if not s or s in ('-', 'nan', 'NaT', 'None'):
        return None
    # HH:MM:SS
    m = re.match(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?$', s)
    if m:
        h, mn = int(m.group(1)), int(m.group(2))
        sc = int(m.group(3)) if m.group(3) else 0
        return f"{h:02d}:{mn:02d}:{sc:02d}"
    # HHhMM
    m = re.match(r'^(\d{1,2})h(\d{2})$', s, re.IGNORECASE)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}:00"
    return None


def parse_decimal(val):
    """Converte para float."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(',', '.')
    try:
        return float(s)
    except ValueError:
        return None


def parse_bool(val):
    """Converte para booleano."""
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ('sim', 'true', '1', 'yes'):
        return True
    if s in ('não', 'nao', 'false', '0', 'no'):
        return False
    return None


def parse_int(val):
    """Converte para inteiro."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None


def main():
    parser = argparse.ArgumentParser(description='Migra Base_Pericias.xlsx → Supabase')
    parser.add_argument('--dry-run', action='store_true', help='Só mostra o que faria')
    parser.add_argument('--limit', type=int, default=0, help='Limitar a N registros')
    args = parser.parse_args()

    import openpyxl
    import psycopg2

    print(f"Lendo {EXCEL_PATH}...")
    wb = openpyxl.load_workbook(str(EXCEL_PATH), data_only=True)
    ws = wb.active

    # Mapear headers → colunas
    headers = {}
    for col in range(1, ws.max_column + 1):
        h = ws.cell(row=1, column=col).value
        if h:
            headers[h.strip()] = col

    print(f"  {len(headers)} colunas detectadas, {ws.max_row - 1} linhas de dados")

    # Conectar ao Supabase
    conn = psycopg2.connect(
        host=os.environ.get('SUPABASE_DB_HOST', 'db.hytlrvanfjdwkrbmhrdl.supabase.co'),
        port=5432, dbname='postgres', user='postgres',
        password=os.environ.get('SUPABASE_DB_PASSWORD', ''),
        sslmode='require'
    )
    conn.autocommit = True
    cur = conn.cursor()

    inserted = 0
    updated = 0
    skipped = 0
    errors = 0
    quesitos_count = 0

    limit = args.limit if args.limit > 0 else ws.max_row

    for row_num in range(2, min(ws.max_row + 1, limit + 2)):
        # Ler número do processo
        num_col = headers.get("Número do Processo")
        if not num_col:
            continue
        numero = clean_val(ws.cell(row=row_num, column=num_col).value)
        if not numero:
            skipped += 1
            continue

        # Montar dict de dados
        proc_data = {}
        quesitos_rte = None
        quesitos_rda = None

        for excel_header, sql_col in EXCEL_TO_SQL.items():
            col_idx = headers.get(excel_header)
            if not col_idx:
                continue

            raw_val = ws.cell(row=row_num, column=col_idx).value
            val = clean_val(raw_val)

            if val is None:
                continue

            # Campos especiais: não vão para tabela processos
            if sql_col == "_quesitos_reclamante":
                quesitos_rte = val
                continue
            elif sql_col == "_quesitos_reclamada":
                quesitos_rda = val
                continue
            elif sql_col.startswith("_per_"):
                # Vai para tabela pericias (tratado depois)
                continue

            # Conversão por tipo
            if sql_col in DATE_COLS:
                val = parse_date(raw_val)
            elif sql_col in TIME_COLS:
                val = parse_time(raw_val)
            elif sql_col in DECIMAL_COLS:
                val = parse_decimal(raw_val)
            elif sql_col in BOOL_COLS:
                val = parse_bool(raw_val)
            elif sql_col in INT_COLS:
                val = parse_int(raw_val)

            if val is not None:
                proc_data[sql_col] = val

        if not proc_data.get("numero_processo"):
            skipped += 1
            continue

        # Extrair regiao_trt do número do processo
        m_trt = re.search(r'\d{7}-\d{2}\.\d{4}\.\d\.(\d{2})\.\d{4}', numero)
        if m_trt and "regiao_trt" not in proc_data:
            proc_data["regiao_trt"] = f"TRT{int(m_trt.group(1))}"

        if args.dry_run:
            campos = len(proc_data)
            print(f"  [DRY] {numero}: {campos} campos")
            inserted += 1
            continue

        try:
            # Verificar se já existe
            cur.execute("SELECT id FROM processos WHERE numero_processo = %s", (numero,))
            existing = cur.fetchone()

            if existing:
                # UPDATE — não sobrescrever campos com NULL
                pid = existing[0]
                set_parts = []
                values = []
                for k, v in proc_data.items():
                    if k == "numero_processo":
                        continue
                    set_parts.append(f"{k} = %s")
                    values.append(v)

                if set_parts:
                    sql = f"UPDATE processos SET {', '.join(set_parts)} WHERE id = %s"
                    values.append(pid)
                    cur.execute(sql, values)
                    updated += 1
            else:
                # INSERT
                cols = list(proc_data.keys())
                placeholders = ', '.join(['%s'] * len(cols))
                sql = f"INSERT INTO processos ({', '.join(cols)}) VALUES ({placeholders}) RETURNING id"
                cur.execute(sql, [proc_data[c] for c in cols])
                result = cur.fetchone()
                pid = result[0] if result else None
                inserted += 1

            # Perícia (tabela separada) — reler campos _per_* do Excel
            if pid:
                pericia_data = {}
                _PER_MAP = {
                    "_per_data_pericia": "data_pericia",
                    "_per_hora_pericia": "hora_pericia",
                    "_per_data_vistoria": "data_vistoria",
                    "_per_hora_vistoria": "hora_vistoria",
                    "_per_local_vistoria": "local_vistoria",
                    "_per_acompanhantes": "acompanhantes",
                    "_per_atividades_descritas": "atividades_descritas",
                    "_per_equipamentos_utilizados": "equipamentos_utilizados",
                    "_per_setor": "setor",
                    "_per_localizacao": "localizacao",
                    "_per_construcao": "construcao",
                    "_per_cobertura": "cobertura",
                    "_per_piso": "piso",
                    "_per_iluminacao": "iluminacao",
                    "_per_ventilacao": "ventilacao",
                    "_per_pe_direito_m": "pe_direito_m",
                    "_per_area_total_m2": "area_total_m2",
                    "_per_epis_fornecidos": "epis_fornecidos",
                    "_per_epcs_existentes": "epcs_existentes",
                    "_per_agentes_insalubres_avaliados": "agentes_insalubres_avaliados",
                    "_per_agentes_periculosos_avaliados": "agentes_periculosos_avaliados",
                    "_per_grau_risco_nr4": "grau_risco_nr4",
                    "_per_outras_info": "outras_info",
                }
                for excel_header, sql_col_prefixed in EXCEL_TO_SQL.items():
                    if not sql_col_prefixed.startswith("_per_"):
                        continue
                    col_idx = headers.get(excel_header)
                    if not col_idx:
                        continue
                    raw_val = ws.cell(row=row_num, column=col_idx).value
                    val = clean_val(raw_val)
                    if val is None:
                        continue
                    real_col = _PER_MAP.get(sql_col_prefixed)
                    if real_col:
                        if real_col in ("pe_direito_m", "area_total_m2"):
                            val = parse_decimal(raw_val)
                        elif real_col == "data_pericia":
                            val = parse_date(raw_val)
                        elif real_col == "hora_pericia":
                            val = parse_time(raw_val)
                        pericia_data[real_col] = val

                if pericia_data:
                    cur.execute("SELECT id FROM pericias WHERE processo_id = %s", (pid,))
                    per_existing = cur.fetchone()
                    if per_existing:
                        set_parts = [f"{k} = %s" for k in pericia_data]
                        vals = list(pericia_data.values()) + [pid]
                        cur.execute(f"UPDATE pericias SET {', '.join(set_parts)} WHERE processo_id = %s", vals)
                    else:
                        pericia_data["processo_id"] = pid
                        cols = list(pericia_data.keys())
                        placeholders = ', '.join(['%s'] * len(cols))
                        cur.execute(f"INSERT INTO pericias ({', '.join(cols)}) VALUES ({placeholders})",
                                    [pericia_data[c] for c in cols])

            # Quesitos (tabela separada)
            if pid:
                if quesitos_rte:
                    cur.execute(
                        "INSERT INTO quesitos (processo_id, parte, numero, pergunta) VALUES (%s, 'reclamante', 1, %s) "
                        "ON CONFLICT DO NOTHING",
                        (pid, quesitos_rte)
                    )
                    quesitos_count += 1
                if quesitos_rda:
                    cur.execute(
                        "INSERT INTO quesitos (processo_id, parte, numero, pergunta) VALUES (%s, 'reclamada', 1, %s) "
                        "ON CONFLICT DO NOTHING",
                        (pid, quesitos_rda)
                    )
                    quesitos_count += 1

            if (inserted + updated) % 100 == 0:
                print(f"  ... {inserted + updated} processos migrados")

        except Exception as e:
            print(f"  ERRO em {numero} (linha {row_num}): {e}")
            errors += 1

    cur.close()
    conn.close()

    print(f"\n{'[DRY RUN] ' if args.dry_run else ''}Migração concluída:")
    print(f"  Inseridos: {inserted}")
    print(f"  Atualizados: {updated}")
    print(f"  Quesitos: {quesitos_count}")
    print(f"  Ignorados (sem número): {skipped}")
    print(f"  Erros: {errors}")


if __name__ == "__main__":
    main()
