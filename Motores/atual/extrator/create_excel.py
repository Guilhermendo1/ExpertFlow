"""
create_excel.py — Atualiza a Base_Pericias.xlsx com dados extraídos do pipeline.

Modo UPSERT:
  - Processos existentes (por Número do Processo) → atualiza colunas do pipeline
  - Processos novos → adiciona linha ao final
  - Colunas manuais (Status, Honorários, etc.) → preservadas intactas
  - Nunca sobrescreve célula manual com valor vazio do pipeline
"""
import json, os, re
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

# ── Caminhos ──────────────────────────────────────────────────────────────────
BASE_PATH = "Base_Pericias.xlsx"
RESULTS_PATH = "Dados/json/results.json"

# ── Mapeamento: campo do pipeline (json_key) → coluna da Base_Pericias ────────
# Formato: (coluna_base, json_key)
# json_key = None → coluna manual, nunca tocada pelo pipeline
FIELD_MAP = {
    "Número do Processo":           "Número do Processo",
    "Perito Responsável":           "Perito Responsável",
    "Vara":                         "Vara",
    "Reclamante":                   "Reclamante",
    "Reclamada":                    "Reclamada",
    "CNPJ Reclamada":               "CNPJ Reclamada",
    "Ramo de Atividade":            "Ramo de Atividade",
    "Demais Reclamadas":            "Demais Reclamadas",
    "CNPJ Demais Reclamadas":       "CNPJ Demais Reclamadas",
    "Data Limite Entrega Laudo":    "Data Limite Entrega Laudo",
    "Data Limite Impugnação":       "Data Limite Impugnação",
    "Pedido":                       "Pedido (Ata de Audiência)",
    "Insalubridade":                "Insalubridade",
    "Periculosidade":               "Periculosidade",
    "Endereço":                     "Endereço para Perícia",
    "Cargo":                        "Cargo",
    "Cargo 2":                      "Cargo 2",
    "Data Mudança Cargo 2":         "Data Mudança Cargo 2",
    "Cargo 3":                      "Cargo 3",
    "Data Mudança Cargo 3":         "Data Mudança Cargo 3",
    "Data de Autuação":             "Data de Autuação",
    "Prescrição":                   "Data Autuação (-5 anos)",
    "Admissão":                     "Data de Admissão",
    "Demissão":                     "Data de Demissão",
    "Cidade":                       "Cidade",
    "Data Audiência Instrução":     "Data da Audiência de Instrução",
    "Juiz":                         "Juiz",
    "Emails":                       "Emails",
    "Quesitos Reclamante":          "Quesitos Reclamante",
    "Quesitos Reclamada":           "Quesitos Reclamada",
    # v3.2 — Filtragem por perito
    "perito_tipo":                  "Tipo Perícia (Perito)",
    "multi_perito":                 "Multi-Perito",
    "peritos_no_processo":          "Peritos no Processo",
}

# Colunas manuais — NUNCA sobrescritas pelo pipeline
# Inclui colunas preenchidas pelo perito em campo (via checklist/writeback)
MANUAL_COLS = {
    "#", "Status", "Laudo", "Hora Audiência", "Honorários (R$)",
    "Status Honorários", "Data Julgamento", "Observações",
    "Data Perícia", "Hora Perícia", "Ramo Ativ. Demais Reclamadas",
    # Colunas PÓS-VISTORIA (preenchidas pelo writeback_checklist.py)
    "Data Vistoria", "Hora Vistoria", "Local Vistoria", "Acompanhantes",
    "Atividades Descritas", "Equipamentos Utilizados", "Setor", "Localização",
    "Construção", "Cobertura", "Piso", "Iluminação", "Ventilação", "Pé Direito (m)",
    "Área Total (m2)", "EPIs Fornecidos", "EPCs Existentes",
    "Agentes Insalubres Avaliados", "Agentes Periculosos Avaliados",
    "Grau de Risco NR4", "Outras Infos Perícia",
}

# ── Estilos ───────────────────────────────────────────────────────────────────
WARN_FILL  = PatternFill("solid", fgColor="FFE5B4")
ALERT_FILL = PatternFill("solid", fgColor="FFD0D0")
BORDER_SIDE = Side(style="thin", color="AAAAAA")
THIN_BORDER = Border(left=BORDER_SIDE, right=BORDER_SIDE,
                     top=BORDER_SIDE, bottom=BORDER_SIDE)
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF", size=10)

def clean_str(val):
    """Remove caracteres de controle ilegais para openpyxl.
    Também converte listas e booleanos para texto Excel-friendly."""
    if isinstance(val, str):
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', val)
    if isinstance(val, bool):
        return "Sim" if val else "Não"
    if isinstance(val, list):
        # Converte lista de dicts ou strings para texto separado por " | "
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append('; '.join(f"{k}: {v}" for k, v in item.items() if v))
            else:
                parts.append(str(item))
        return ' | '.join(parts)
    return val

def main():
    # Carregar dados extraídos
    with open(RESULTS_PATH, encoding='utf-8') as f:
        data_raw = json.load(f)

    # Deduplicar: quando há múltiplas versões do mesmo processo (ex: -1, -2),
    # manter apenas a versão mais recente (sufixo mais alto = mais documentos).
    # O processo nunca muda o passado, só agrega — então a versão mais nova é mais completa.
    seen = {}
    for rec in data_raw:
        num = str(rec.get("Número do Processo", "")).strip()
        arq = rec.get("Arquivo", "")
        if num in seen:
            # Manter o arquivo com sufixo mais alto (ex: -1 > sem sufixo)
            if arq > seen[num]["Arquivo"]:
                seen[num] = rec
        else:
            seen[num] = rec
    data = list(seen.values())
    if len(data) < len(data_raw):
        print(f"  Dedup: {len(data_raw)} registros → {len(data)} (removidas {len(data_raw)-len(data)} versões anteriores)")

    # Carregar ou criar a planilha base
    if os.path.exists(BASE_PATH):
        wb = load_workbook(BASE_PATH)
        ws = wb['Processos'] if 'Processos' in wb.sheetnames else wb.active
        headers = [c.value for c in ws[1]]
        print(f"Base existente: {ws.max_row - 1} registros, {len(headers)} colunas")
    else:
        print("⚠ Base_Pericias.xlsx não encontrada — criando nova")
        wb = Workbook()
        ws = wb.active
        ws.title = "Processos"
        # Definir headers padrão
        headers = [
            "#", "Status", "Perito Responsável", "Número do Processo", "Vara", "Reclamante",
            "Reclamada", "CNPJ Reclamada", "Ramo de Atividade",
            "Demais Reclamadas", "CNPJ Demais Reclamadas",
            "Ramo Ativ. Demais Reclamadas", "Laudo",
            "Data Limite Entrega Laudo", "Data Limite Impugnação",
            "Pedido", "Insalubridade", "Periculosidade", "Endereço",
            "Cargo", "Admissão", "Demissão", "Cargo 2",
            "Data Mudança Cargo 2", "Cargo 3", "Data Mudança Cargo 3",
            "Data de Autuação", "Prescrição", "Cidade",
            "Data Audiência Instrução", "Hora Audiência", "Juiz",
            "Emails", "Honorários (R$)", "Status Honorários",
            "Data Julgamento", "Observações", "Data Perícia",
            "Hora Perícia", "Quesitos Reclamante", "Quesitos Reclamada",
            "Tipo Perícia (Perito)", "Multi-Perito", "Peritos no Processo",
        ]
        for col_idx, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = HEADER_FONT
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = THIN_BORDER
        ws.row_dimensions[1].height = 40
        ws.freeze_panes = "A2"

    # Índice: Número do Processo → row number
    proc_col = headers.index("Número do Processo") + 1
    existing = {}
    for row_idx in range(2, ws.max_row + 1):
        val = ws.cell(row=row_idx, column=proc_col).value
        if val:
            existing[str(val).strip()] = row_idx

    # Processar cada registro
    updated = 0
    added = 0
    alertas = 0

    for record in data:
        num_proc = str(record.get("Número do Processo", "")).strip()
        if not num_proc:
            continue

        n_faltando = len(record.get('campos_faltando', []))

        if num_proc in existing:
            # ── UPSERT: atualizar linha existente ──
            row_idx = existing[num_proc]
            fields_updated = []
            for col_base, json_key in FIELD_MAP.items():
                if col_base in MANUAL_COLS:
                    continue
                if col_base not in headers:
                    continue
                col_idx = headers.index(col_base) + 1
                new_val = clean_str(record.get(json_key, "") or "")
                # Só sobrescreve se o pipeline trouxer dado
                if new_val:
                    ws.cell(row=row_idx, column=col_idx).value = new_val
                    fields_updated.append(col_base)

            if fields_updated:
                print(f"  → UPDATE {num_proc}: {', '.join(fields_updated[:3])}" +
                      (f" (+{len(fields_updated) - 3} mais)" if len(fields_updated) > 3 else ""))
            updated += 1
        else:
            # ── INSERT: nova linha ──
            row_idx = ws.max_row + 1
            # Número sequencial
            num_col = headers.index("#") + 1
            ws.cell(row=row_idx, column=num_col).value = row_idx - 1

            fields_inserted = []
            for col_base, json_key in FIELD_MAP.items():
                if col_base not in headers:
                    continue
                col_idx = headers.index(col_base) + 1
                val = clean_str(record.get(json_key, "") or "")
                cell = ws.cell(row=row_idx, column=col_idx, value=val)
                cell.font = Font(name="Arial", size=10)
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                cell.border = THIN_BORDER
                if val:
                    fields_inserted.append(col_base)

            print(f"  → INSERT {num_proc}: {', '.join(fields_inserted[:3])}" +
                  (f" (+{len(fields_inserted) - 3} mais)" if len(fields_inserted) > 3 else ""))

            # Highlight por campos faltando
            if n_faltando >= 3:
                fill = ALERT_FILL
                alertas += 1
            elif n_faltando >= 1:
                fill = WARN_FILL
                alertas += 1
            else:
                fill = PatternFill("solid", fgColor="FFFFFF")

            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                if cell.fill == PatternFill():  # só se não tem fill
                    cell.fill = fill
                cell.border = THIN_BORDER

            ws.row_dimensions[row_idx].height = 30
            existing[num_proc] = row_idx
            added += 1

    # ── Garantir coluna "Perito Responsável" na planilha existente ──────────
    if "Perito Responsável" not in headers:
        # Inserir após "Status" (coluna 2) → posição 3
        insert_pos = 3  # col C (1-indexed)
        if "Status" in headers:
            insert_pos = headers.index("Status") + 2
        ws.insert_cols(insert_pos)
        ws.cell(row=1, column=insert_pos, value="Perito Responsável")
        ws.cell(row=1, column=insert_pos).font = HEADER_FONT
        ws.cell(row=1, column=insert_pos).fill = HEADER_FILL
        ws.cell(row=1, column=insert_pos).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.cell(row=1, column=insert_pos).border = THIN_BORDER
        headers.insert(insert_pos - 1, "Perito Responsável")
        print(f"  → Coluna 'Perito Responsável' adicionada na posição {insert_pos}")

    # ── Garantir colunas v3.2 na planilha existente ──────────────────────
    v32_cols = ["Tipo Perícia (Perito)", "Multi-Perito", "Peritos no Processo"]
    for col_name in v32_cols:
        if col_name not in headers:
            insert_pos = len(headers) + 1
            ws.cell(row=1, column=insert_pos, value=col_name)
            ws.cell(row=1, column=insert_pos).font = HEADER_FONT
            ws.cell(row=1, column=insert_pos).fill = HEADER_FILL
            ws.cell(row=1, column=insert_pos).alignment = Alignment(
                horizontal="center", vertical="center", wrap_text=True)
            ws.cell(row=1, column=insert_pos).border = THIN_BORDER
            headers.append(col_name)
            print(f"  → Coluna '{col_name}' adicionada na posição {insert_pos}")

    # Preencher colunas v3.2 para todos os registros processados
    for record in data:
        num_proc = str(record.get("Número do Processo", "")).strip()
        if num_proc and num_proc in existing:
            row_idx = existing[num_proc]
            for col_name, json_key in [
                ("Tipo Perícia (Perito)", "perito_tipo"),
                ("Multi-Perito", "multi_perito"),
                ("Peritos no Processo", "peritos_no_processo"),
            ]:
                if col_name in headers:
                    val = record.get(json_key, "")
                    if val and val != "N/A":
                        col_idx = headers.index(col_name) + 1
                        ws.cell(row=row_idx, column=col_idx).value = clean_str(val)

    wb.save(BASE_PATH)
    total = ws.max_row - 1
    print(f"Saved: {BASE_PATH} ({total} registros, {len(headers)} colunas)")
    print(f"  → {updated} atualizados, {added} novos")
    if alertas:
        print(f"  ⚠ {alertas} registro(s) com campos críticos ausentes")

    # ── Gerar abas normalizadas (Supabase-ready) ────────────────────────────
    _generate_normalized_sheets(wb, ws, headers)
    wb.save(BASE_PATH)
    print(f"  → Abas normalizadas atualizadas")


def _generate_normalized_sheets(wb, ws_processos, headers):
    """Gera abas normalizadas a partir da aba Processos (preparação Supabase)."""

    total_rows = ws_processos.max_row

    def _get_col(name):
        """Retorna o index 1-based da coluna, ou None."""
        if name in headers:
            return headers.index(name) + 1
        return None

    def _val(row, col_name):
        """Lê o valor de uma célula pelo nome da coluna."""
        ci = _get_col(col_name)
        if ci is None:
            return ''
        v = ws_processos.cell(row=row, column=ci).value
        return str(v).strip() if v else ''

    # ── Aba: Empresas ────────────────────────────────────────────────────────
    if 'Empresas' in wb.sheetnames:
        del wb['Empresas']
    ws_emp = wb.create_sheet('Empresas')

    emp_headers = [
        'processo_id', 'tipo', 'nome', 'cnpj', 'ramo_atividade'
    ]
    for ci, h in enumerate(emp_headers, 1):
        cell = ws_emp.cell(row=1, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER

    emp_row = 2
    for r in range(2, total_rows + 1):
        proc = _val(r, 'Número do Processo')
        if not proc:
            continue

        # Reclamada principal
        nome = _val(r, 'Reclamada')
        if nome:
            ws_emp.cell(row=emp_row, column=1, value=proc)
            ws_emp.cell(row=emp_row, column=2, value='reclamada_principal')
            ws_emp.cell(row=emp_row, column=3, value=nome)
            ws_emp.cell(row=emp_row, column=4, value=_val(r, 'CNPJ Reclamada'))
            ws_emp.cell(row=emp_row, column=5, value=_val(r, 'Ramo de Atividade'))
            for c in range(1, 6):
                ws_emp.cell(row=emp_row, column=c).border = THIN_BORDER
            emp_row += 1

        # Demais reclamadas
        demais = _val(r, 'Demais Reclamadas')
        cnpj_demais = _val(r, 'CNPJ Demais Reclamadas')
        ramo_demais = _val(r, 'Ramo Ativ. Demais Reclamadas')
        if demais:
            # Podem ser múltiplas separadas por ; ou \n
            nomes = [x.strip() for x in re.split(r'[;\n]', demais) if x.strip()]
            cnpjs = [x.strip() for x in re.split(r'[;\n]', cnpj_demais) if x.strip()] if cnpj_demais else []
            ramos = [x.strip() for x in re.split(r'[;\n]', ramo_demais) if x.strip()] if ramo_demais else []
            for i, nm in enumerate(nomes):
                ws_emp.cell(row=emp_row, column=1, value=proc)
                ws_emp.cell(row=emp_row, column=2, value='demais_reclamada')
                ws_emp.cell(row=emp_row, column=3, value=nm)
                ws_emp.cell(row=emp_row, column=4, value=cnpjs[i] if i < len(cnpjs) else '')
                ws_emp.cell(row=emp_row, column=5, value=ramos[i] if i < len(ramos) else '')
                for c in range(1, 6):
                    ws_emp.cell(row=emp_row, column=c).border = THIN_BORDER
                emp_row += 1

    print(f"  Aba Empresas: {emp_row - 2} registros")

    # ── Aba: Pericias ────────────────────────────────────────────────────────
    if 'Pericias' in wb.sheetnames:
        del wb['Pericias']
    ws_per = wb.create_sheet('Pericias')

    per_headers = [
        'processo_id', 'data_pericia', 'hora_pericia', 'data_vistoria',
        'hora_vistoria', 'local_vistoria', 'acompanhantes',
        'atividades_descritas', 'equipamentos_utilizados', 'setor',
        'localizacao', 'construcao', 'cobertura', 'piso',
        'iluminacao', 'ventilacao', 'pe_direito_m', 'area_total_m2',
        'epis_fornecidos', 'epcs_existentes',
        'agentes_insalubres_avaliados', 'agentes_periculosos_avaliados',
        'grau_risco_nr4', 'outras_infos'
    ]
    per_col_map = {
        'data_pericia': 'Data Perícia',
        'hora_pericia': 'Hora Perícia',
        'data_vistoria': 'Data Vistoria',
        'hora_vistoria': 'Hora Vistoria',
        'local_vistoria': 'Local Vistoria',
        'acompanhantes': 'Acompanhantes',
        'atividades_descritas': 'Atividades Descritas',
        'equipamentos_utilizados': 'Equipamentos Utilizados',
        'setor': 'Setor',
        'localizacao': 'Localização',
        'construcao': 'Construção',
        'cobertura': 'Cobertura',
        'piso': 'Piso',
        'iluminacao': 'Iluminação',
        'ventilacao': 'Ventilação',
        'pe_direito_m': 'Pé Direito (m)',
        'area_total_m2': 'Área Total (m2)',
        'epis_fornecidos': 'EPIs Fornecidos',
        'epcs_existentes': 'EPCs Existentes',
        'agentes_insalubres_avaliados': 'Agentes Insalubres Avaliados',
        'agentes_periculosos_avaliados': 'Agentes Periculosos Avaliados',
        'grau_risco_nr4': 'Grau de Risco NR4',
        'outras_infos': 'Outras Infos Perícia',
    }

    for ci, h in enumerate(per_headers, 1):
        cell = ws_per.cell(row=1, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER

    per_row = 2
    for r in range(2, total_rows + 1):
        proc = _val(r, 'Número do Processo')
        if not proc:
            continue
        # Verificar se há algum dado de perícia
        has_data = any(_val(r, per_col_map[k]) for k in per_col_map)
        ws_per.cell(row=per_row, column=1, value=proc)
        for ci, h in enumerate(per_headers[1:], 2):
            src = per_col_map.get(h, '')
            ws_per.cell(row=per_row, column=ci, value=_val(r, src) if src else '')
            ws_per.cell(row=per_row, column=ci).border = THIN_BORDER
        ws_per.cell(row=per_row, column=1).border = THIN_BORDER
        per_row += 1

    print(f"  Aba Pericias: {per_row - 2} registros")

    # ── Aba: Laudos ──────────────────────────────────────────────────────────
    if 'Laudos' in wb.sheetnames:
        del wb['Laudos']
    ws_lau = wb.create_sheet('Laudos')

    lau_headers = [
        'processo_id', 'perito_responsavel', 'status_laudo', 'data_limite_entrega',
        'data_limite_impugnacao', 'data_julgamento', 'honorarios_valor',
        'status_honorarios', 'observacoes'
    ]
    lau_col_map = {
        'perito_responsavel': 'Perito Responsável',
        'status_laudo': 'Laudo',
        'data_limite_entrega': 'Data Limite Entrega Laudo',
        'data_limite_impugnacao': 'Data Limite Impugnação',
        'data_julgamento': 'Data Julgamento',
        'honorarios_valor': 'Honorários (R$)',
        'status_honorarios': 'Status Honorários',
        'observacoes': 'Observações',
    }

    for ci, h in enumerate(lau_headers, 1):
        cell = ws_lau.cell(row=1, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER

    lau_row = 2
    for r in range(2, total_rows + 1):
        proc = _val(r, 'Número do Processo')
        if not proc:
            continue
        ws_lau.cell(row=lau_row, column=1, value=proc)
        for ci, h in enumerate(lau_headers[1:], 2):
            src = lau_col_map.get(h, '')
            ws_lau.cell(row=lau_row, column=ci, value=_val(r, src) if src else '')
            ws_lau.cell(row=lau_row, column=ci).border = THIN_BORDER
        ws_lau.cell(row=lau_row, column=1).border = THIN_BORDER
        lau_row += 1

    print(f"  Aba Laudos: {lau_row - 2} registros")

    # ── Aba: Peritos ─────────────────────────────────────────────────────────
    if 'Peritos' in wb.sheetnames:
        del wb['Peritos']
    ws_prt = wb.create_sheet('Peritos')

    prt_headers = ['perito_id', 'nome', 'email', 'workspace']
    for ci, h in enumerate(prt_headers, 1):
        cell = ws_prt.cell(row=1, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER

    # Coletar peritos únicos dos dados
    peritos_set = set()
    perito_ci = _get_col('Perito Responsável')
    if perito_ci:
        for r in range(2, total_rows + 1):
            v = ws_processos.cell(row=r, column=perito_ci).value
            if v and str(v).strip():
                peritos_set.add(str(v).strip())

    prt_row = 2
    for i, nome in enumerate(sorted(peritos_set), 1):
        ws_prt.cell(row=prt_row, column=1, value=i)
        ws_prt.cell(row=prt_row, column=2, value=nome)
        ws_prt.cell(row=prt_row, column=3, value='')  # email - preenchido manualmente
        ws_prt.cell(row=prt_row, column=4, value=nome)  # workspace = nome da pasta
        for c in range(1, 5):
            ws_prt.cell(row=prt_row, column=c).border = THIN_BORDER
        prt_row += 1

    print(f"  Aba Peritos: {prt_row - 2} registros")


if __name__ == "__main__":
    main()
