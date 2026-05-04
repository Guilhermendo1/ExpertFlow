#!/usr/bin/env python3
"""
================================================================================
WRITEBACK CHECKLIST → PLANILHA EXCEL
================================================================================

Lê um checklist de perícia preenchido (v1 ou v2) e escreve os dados
de volta na planilha Base_Pericias.xlsx, preenchendo os 21 campos
pós-vistoria que hoje estão com 0%.

Também atualiza o status do processo para "Checklist Preenchido".

USAGE:
  python3 writeback_checklist.py <caminho_checklist.docx> [--dry-run]

  --dry-run: mostra o que seria escrito sem alterar a planilha
"""

import sys, os, re, argparse, logging
from pathlib import Path
from datetime import datetime

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("writeback_checklist")
except ImportError:
    log = logging.getLogger("smartflow.writeback_checklist")

# Resolve paths
SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent.parent.parent  # workspace root

from laudo.extract_checklist_v2 import extract_checklist, detect_checklist_version
import docx


# ============================================================
# CLEANING — strip duplicated labels from merged cells
# ============================================================

def dedup_merged_text(text):
    """
    Remove texto duplicado causado por merged cells no docx.
    Ex: 'João Silva João Silva João Silva' → 'João Silva'
    Ex: 'Setor: Recebimento / Expedição Setor: Recebimento / Expedição' → 'Setor: Recebimento / Expedição'

    Strategy: find the shortest repeating prefix that reproduces the full string.
    """
    if not text or len(text) < 10:
        return text

    t = text.strip()

    # Try increasing prefix lengths from 5 to half the string
    for prefix_len in range(5, len(t) // 2 + 1):
        prefix = t[:prefix_len]
        # Check if the full text is just this prefix repeated (with possible truncation at end)
        reconstructed = prefix * (len(t) // prefix_len + 1)
        if reconstructed[:len(t)] == t:
            return prefix.strip()

    return text


def clean_label(text, *labels):
    """Remove label prefixes duplicados (ex: 'RECTE: RECTE: João' → 'João')"""
    if not text:
        return ""
    result = text.strip()

    # First: dedup merged cell repetitions
    result = dedup_merged_text(result)

    # Then: strip label prefixes
    for label in labels:
        while result.upper().startswith(label.upper()):
            result = result[len(label):].strip()
            if result.startswith(":"):
                result = result[1:].strip()

    # Final dedup pass
    result = dedup_merged_text(result)
    return result.strip()


def clean_extracted(dados):
    """Clean all extracted data, removing label prefixes and duplicates."""
    cleaned = {}

    # Simple fields with label cleaning
    label_map = {
        'reclamante': ['RECTE', 'RECLAMANTE'],
        'recda1': ['1ª RECDA', 'RECDA'],
        'recda2': ['2ª RECDA', 'RECDA'],
        'recda3': ['3ª RECDA', 'RECDA'],
        'endereco': ['END.', 'END', 'ENDEREÇO'],
        'cargo': ['CARGO'],
        'cargo2': ['CARGO 2'],
        'insal': ['INSAL', 'INSALUB.', 'INSALUBRIDADE'],
        'peric': ['PERIC', 'PERIC.', 'PERICULOSIDADE'],
    }

    for key, labels in label_map.items():
        if key in dados and dados[key]:
            cleaned[key] = clean_label(dados[key], *labels)
        else:
            cleaned[key] = dados.get(key, "")

    # Pass-through fields (no cleaning needed)
    for key in ['data', 'hora', 'prazo', 'processo', 'admissao', 'demissao',
                'prescricao', 'data_mud_cargo2']:
        cleaned[key] = dados.get(key, "")

    # Lists (clean each item)
    cleaned['acompanhantes'] = dados.get('acompanhantes', [])

    # Activity lines — deduplicate merged cell text and remove duplicates
    for list_key in ['atividades', 'versao_reclamada', 'depoimentos',
                     'produtos_quimicos', 'epis', 'equipamentos', 'outras_info']:
        raw_list = dados.get(list_key, [])
        if raw_list:
            seen = set()
            unique = []
            for line in raw_list:
                clean = dedup_merged_text(line.strip())
                if clean and clean not in seen:
                    seen.add(clean)
                    unique.append(clean)
            cleaned[list_key] = unique
        else:
            cleaned[list_key] = []

    # Local fields
    for key in ['setor_local', 'localizacao', 'construcao', 'cobertura', 'piso',
                'iluminacao', 'ventilacao', 'pe_direito_area']:
        cleaned[key] = dados.get(key, "")

    # Analysis tables
    cleaned['insalubridade_analise'] = dados.get('insalubridade_analise', [])
    cleaned['periculosidade_analise'] = dados.get('periculosidade_analise', [])

    # Quesitos
    for key in ['quesitos_reclamante', 'quesitos_1reclamada',
                'quesitos_2reclamada', 'quesitos_juizo']:
        cleaned[key] = dados.get(key, [])

    return cleaned


# ============================================================
# V1 ACTIVITY PARSER — split mixed text into categories
# ============================================================

def parse_v1_activities(activity_lines):
    """
    In v1 checklists, everything is mixed in the activities section.
    Try to split into: atividades, versao_reclamada, depoimentos,
    produtos_quimicos, epis based on content patterns.
    """
    atividades = []
    versao_reclamada = []
    depoimentos = []
    produtos_quimicos = []
    epis = []
    outras = []

    for line in activity_lines:
        text = line.strip()
        if not text:
            continue

        text_upper = text.upper()

        # EPI detection
        if any(kw in text_upper for kw in ['EPI:', 'EPI ', 'LUVA', 'CALÇADO', 'CALCADO',
                                            'PROTETOR AURICULAR', 'CAPACETE', 'BOTA',
                                            'ÓCULOS', 'OCULOS', 'MÁSCARA', 'MASCARA']):
            if text_upper.startswith('EPI'):
                text = re.sub(r'^EPI[:\s]*', '', text, flags=re.IGNORECASE).strip()
            epis.append(text)

        # Chemical products detection
        elif any(kw in text_upper for kw in ['PRODUTO:', 'PRODUTOS:', 'ÁCIDO', 'ACIDO',
                                              'QUÍMICO', 'QUIMICO', 'SOLVENTE', 'HIDRÓXIDO',
                                              'HIDROXIDO', 'ETANOL', 'AMINA', 'BORATO',
                                              'SELENITO', 'FOSFOR']):
            produtos_quimicos.append(text)

        # Reclamada version
        elif text_upper.startswith('RECDA:') or text_upper.startswith('RECLAMADA:'):
            cleaned = re.sub(r'^RECD?A?:?\s*', '', text, flags=re.IGNORECASE).strip()
            if cleaned:
                versao_reclamada.append(cleaned)

        # Witness statements (named person says something)
        elif re.match(r'^[A-ZÀ-Ú][a-zà-ú]+ (fala|disse|mencion|relat|inform|alega)', text):
            depoimentos.append(text)

        # Default: activity description
        else:
            atividades.append(text)

    return {
        'atividades': atividades,
        'versao_reclamada': versao_reclamada,
        'depoimentos': depoimentos,
        'produtos_quimicos': produtos_quimicos,
        'epis': epis,
    }


# ============================================================
# INSALUBRIDADE/PERICULOSIDADE SUMMARY
# ============================================================

def summarize_agents(analise_list, key='agente'):
    """Extract agents where SIM was marked or a value was filled."""
    agents = []
    for item in analise_list:
        medicao = item.get('medicao', '').strip()
        constatado = item.get('constatado', '').strip()
        nivel = item.get('nivel', '').strip()

        # Check if this agent was marked as present
        has_value = False
        if 'SIM' in medicao.upper() or 'SIM' in constatado.upper():
            has_value = True
        if nivel and nivel not in ['NÃO HÁ EXPOSIÇÃO', '']:
            has_value = True
        # Check for X marks in checkboxes
        if '[X]' in medicao or '[x]' in medicao:
            has_value = True
        if '[X]' in constatado or '[x]' in constatado:
            has_value = True

        if has_value:
            agent_name = item.get(key, item.get('agente', ''))
            if agent_name:
                agents.append(agent_name)

    return "; ".join(agents) if agents else ""


def extract_pe_direito(text):
    """Extract pé direito value from '_____ m    ÁREA TOTAL: _____ m²' format"""
    if not text:
        return "", ""
    match_pd = re.search(r'(\d+[.,]?\d*)\s*m(?!\s*²|2)', text)
    match_area = re.search(r'(\d+[.,]?\d*)\s*m[²2]', text)
    pe_direito = match_pd.group(1) if match_pd else ""
    area = match_area.group(1) if match_area else ""
    return pe_direito, area


def extract_checked_options(text):
    """From '[X] Metálico  [ ] Concreto  [X] Alvenaria' extract marked options."""
    if not text:
        return ""
    # Find [X] or [x] marked options
    marked = re.findall(r'\[(?:X|x)\]\s*([^[\]]+?)(?=\s*\[|$)', text)
    if marked:
        return "; ".join(opt.strip().rstrip(';,') for opt in marked if opt.strip())
    # If no [X] found, return the raw text (perito may have written directly)
    # Strip out empty checkboxes
    cleaned = re.sub(r'\[\s*\]\s*', '', text).strip()
    return cleaned if cleaned else ""


# ============================================================
# WRITEBACK TO EXCEL
# ============================================================

COLUMN_MAP = {
    # Excel column name → (data key, transform function)
    "Data Vistoria":              ("data", None),
    "Hora Vistoria":              ("hora", None),
    "Local Vistoria":             ("endereco", None),  # same as address for now
    "Acompanhantes":              ("acompanhantes", lambda v: "; ".join(
        f"{a['nome']} ({a['funcao']})" for a in v if a.get('nome')
    ) if isinstance(v, list) else str(v)),
    "Atividades Descritas":       ("atividades", lambda v: " | ".join(v) if isinstance(v, list) else str(v)),
    "Equipamentos Utilizados":    ("equipamentos", lambda v: "; ".join(v) if isinstance(v, list) else str(v)),
    "Setor":                      ("setor_local", None),  # from T11 or T9
    "Localização":                ("localizacao", None),
    "Construção":                 ("construcao", lambda v: extract_checked_options(v) if v else ""),
    "Cobertura":                  ("cobertura", lambda v: extract_checked_options(v) if v else ""),
    "Piso":                       ("piso", lambda v: extract_checked_options(v) if v else ""),
    "Iluminação":                 ("iluminacao", lambda v: extract_checked_options(v) if v else ""),
    "Ventilação":                 ("ventilacao", lambda v: extract_checked_options(v) if v else ""),
    "Pé Direito (m)":            ("pe_direito_area", lambda v: extract_pe_direito(v)[0] if v else ""),
    "Área Total (m2)":           ("pe_direito_area", lambda v: extract_pe_direito(v)[1] if v else ""),
    "EPIs Fornecidos":            ("epis", lambda v: "; ".join(v) if isinstance(v, list) else str(v)),
    "EPCs Existentes":            (None, None),  # no direct source
    "Agentes Insalubres Avaliados":  ("insalubridade_analise", lambda v: summarize_agents(v)),
    "Agentes Periculosos Avaliados": ("periculosidade_analise", lambda v: summarize_agents(v)),
    "Grau de Risco NR4":         (None, None),  # needs CNAE lookup
    "Outras Infos Perícia":       ("outras_info", lambda v: " | ".join(v) if isinstance(v, list) else str(v)),
}


def find_process_row(ws, headers, processo):
    """Find the row number for a given process number."""
    proc_col = headers.index("Número do Processo") + 1
    for row in ws.iter_rows(min_row=2, max_col=proc_col, values_only=False):
        cell = row[proc_col - 1]
        if cell.value and processo in str(cell.value):
            return cell.row
    return None


def writeback(checklist_path, planilha_path=None, dry_run=False):
    """
    Main function: extract data from checklist and write back to Supabase.
    Returns dict with results.
    """
    from database.supabase_client import (
        get_processo_id, upsert_pericia,
        upsert_quesitos, upsert_epis, upsert_agentes
    )

    print(f"[1/4] Extraindo dados do checklist: {os.path.basename(checklist_path)}")

    # Detect version
    doc = docx.Document(checklist_path)
    version = detect_checklist_version(doc)
    print(f"  Versão detectada: {version}")

    # Extract
    raw_dados = extract_checklist(checklist_path)

    # Clean
    dados = clean_extracted(raw_dados)

    processo = dados.get('processo', '')
    if not processo:
        print("  ERRO: Número do processo não encontrado no checklist!")
        return None

    print(f"  Processo: {processo}")
    print(f"  Reclamante: {dados.get('reclamante', '?')}")

    # For v1: split mixed activities into categories
    if version == 'v1' and dados.get('atividades') and not dados.get('produtos_quimicos'):
        print(f"\n[2/4] Classificando atividades (formato v1 — texto misto)...")
        parsed = parse_v1_activities(dados['atividades'])
        dados['atividades'] = parsed['atividades']
        dados['versao_reclamada'] = parsed['versao_reclamada'] or dados.get('versao_reclamada', [])
        dados['depoimentos'] = parsed['depoimentos'] or dados.get('depoimentos', [])
        dados['produtos_quimicos'] = parsed['produtos_quimicos'] or dados.get('produtos_quimicos', [])
        dados['epis'] = parsed['epis'] or dados.get('epis', [])

        print(f"  Atividades: {len(dados['atividades'])} linhas")
        print(f"  Versão Reclamada: {len(dados['versao_reclamada'])} linhas")
        print(f"  Depoimentos: {len(dados['depoimentos'])} linhas")
        print(f"  Produtos Químicos: {len(dados['produtos_quimicos'])} linhas")
        print(f"  EPIs: {len(dados['epis'])} linhas")
    else:
        print(f"\n[2/4] Dados já classificados (formato v2)")

    # Also use setor from activities if setor_local is empty
    if not dados.get('setor_local'):
        for line in dados.get('atividades', []):
            if line.lower().startswith('setor:'):
                dados['setor_local'] = line.split(':', 1)[1].strip()
                break

    # Find processo in Supabase
    print(f"\n[3/4] Buscando processo no Supabase...")
    processo_id = get_processo_id(processo)
    if not processo_id:
        print(f"  ERRO: Processo {processo} não encontrado no Supabase!")
        return None

    print(f"  Encontrado: {processo_id[:8]}...")

    # Build pericia data
    print(f"\n[4/4] Gravando dados no Supabase...")
    changes = []

    # Dados de perícia/vistoria
    pericia_data = {}
    for col_name, (data_key, transform) in COLUMN_MAP.items():
        if data_key is None:
            continue

        raw_value = dados.get(data_key, "")
        if transform and raw_value:
            value = transform(raw_value)
        elif isinstance(raw_value, list):
            value = "; ".join(str(x) for x in raw_value if x) if raw_value else ""
        else:
            value = str(raw_value).strip() if raw_value else ""

        if not value:
            continue

        # Mapear nome Excel → nome SQL (tabela pericias)
        SQL_MAP = {
            "Data Vistoria": "data_vistoria",
            "Hora Vistoria": "hora_vistoria",
            "Local Vistoria": "local_vistoria",
            "Acompanhantes": "acompanhantes",
            "Atividades Descritas": "atividades_descritas",
            "Equipamentos Utilizados": "equipamentos_utilizados",
            "Setor": "setor",
            "Localização": "localizacao",
            "Construção": "construcao",
            "Cobertura": "cobertura",
            "Piso": "piso",
            "Iluminação": "iluminacao",
            "Ventilação": "ventilacao",
            "Pé Direito (m)": "pe_direito_m",
            "Área Total (m2)": "area_total_m2",
            "EPIs Fornecidos": "epis_fornecidos",
            "EPCs Existentes": "epcs_existentes",
            "Agentes Insalubres Avaliados": "agentes_insalubres_avaliados",
            "Agentes Periculosos Avaliados": "agentes_periculosos_avaliados",
            "Grau de Risco NR4": "grau_risco_nr4",
            "Outras Infos Perícia": "outras_info",
        }

        sql_col = SQL_MAP.get(col_name)
        if sql_col:
            # Tratar acompanhantes como JSON
            if sql_col == "acompanhantes":
                import json
                acomp_raw = dados.get("acompanhantes", [])
                if isinstance(acomp_raw, list):
                    pericia_data[sql_col] = json.dumps(acomp_raw)
                else:
                    pericia_data[sql_col] = value
            else:
                pericia_data[sql_col] = value
            changes.append(col_name)

    # Campos extras que não estão no COLUMN_MAP mas existem na tabela pericias
    for data_key, sql_col in [
        ("versao_reclamada", "versao_reclamada"),
        ("depoimentos", "depoimentos"),
        ("produtos_quimicos", "produtos_quimicos"),
    ]:
        val = dados.get(data_key, [])
        if val:
            pericia_data[sql_col] = " | ".join(val) if isinstance(val, list) else str(val)
            changes.append(sql_col)

    # Análises de insalubridade/periculosidade como JSONB
    import json as _json
    for data_key, sql_col in [
        ("insalubridade_analise", "insalubridade_analise"),
        ("periculosidade_analise", "periculosidade_analise"),
    ]:
        val = dados.get(data_key)
        if val:
            pericia_data[sql_col] = _json.dumps(val)
            changes.append(sql_col)

    if not dry_run:
        # Upsert perícia
        if pericia_data:
            upsert_pericia(processo_id, pericia_data)
            print(f"  ✓ Perícia: {len(pericia_data)} campos")

        # Fase: re-deriva (campo `status` DEPRECATED — use `fase`).
        # Preenchimento de checklist mantém o processo em 'pericia'.
        try:
            from database.fases import update_fase_for_numero
            nova_fase = update_fase_for_numero(processo)
            if nova_fase:
                changes.append(f"Fase={nova_fase}")
                print(f"  ✓ Fase: {nova_fase}")
        except Exception as _e:
            print(f"  ⚠ Não foi possível atualizar fase: {_e}")

        # Quesitos
        for q_key, parte in [("quesitos_reclamante", "reclamante"),
                              ("quesitos_1reclamada", "reclamada")]:
            if dados.get(q_key):
                conteudo = " | ".join(dados[q_key]) if isinstance(dados[q_key], list) else dados[q_key]
                upsert_quesitos(processo_id, parte, conteudo)
                changes.append(f"Quesitos {parte}")
                print(f"  ✓ Quesitos {parte}")

        # EPIs
        epis = dados.get('epis', [])
        if epis:
            if isinstance(epis, list):
                upsert_epis(processo_id, epis)
            else:
                upsert_epis(processo_id, [e.strip() for e in str(epis).split(";") if e.strip()])
            print(f"  ✓ EPIs")

        # Agentes
        ins_analise = dados.get('insalubridade_analise', {})
        if ins_analise and isinstance(ins_analise, dict):
            agentes_ins = [k for k, v in ins_analise.items() if v and str(v).upper() == "SIM"]
            if agentes_ins:
                upsert_agentes(processo_id, agentes_ins, "insalubre")
                print(f"  ✓ Agentes insalubres: {len(agentes_ins)}")

        per_analise = dados.get('periculosidade_analise', {})
        if per_analise and isinstance(per_analise, dict):
            agentes_per = [k for k, v in per_analise.items() if v and str(v).upper() == "SIM"]
            if agentes_per:
                upsert_agentes(processo_id, agentes_per, "periculoso")
                print(f"  ✓ Agentes periculosos: {len(agentes_per)}")

        print(f"\n  ✓ Supabase atualizado com sucesso! ({len(changes)} campos)")
    else:
        print(f"\n  DRY RUN — nenhuma alteração feita")
        for c in changes:
            print(f"    - {c}")

    return {
        "processo": processo,
        "changes": len(changes),
        "version": version,
        "fields": changes,
    }


# ============================================================
# CLI
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Writeback checklist data to Excel")
    parser.add_argument("checklist", help="Path to the filled checklist .docx")
    parser.add_argument("--dry-run", action="store_true", help="Show changes without writing")
    parser.add_argument("--planilha", default=None, help="Path to Base_Pericias.xlsx")

    args = parser.parse_args()

    result = writeback(args.checklist, args.planilha, args.dry_run)

    if result:
        print(f"\n{'='*60}")
        if args.dry_run:
            print(f"DRY RUN completo — {result['changes']} campos seriam atualizados")
        else:
            print(f"Writeback completo — {result['changes']} campos atualizados")
        print(f"Processo: {result['processo']}")


if __name__ == "__main__":
    main()
