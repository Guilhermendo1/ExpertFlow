#!/usr/bin/env python3
"""
SmartFlow - Migração Base_Pericias.xlsx → Supabase PostgreSQL
Lê o Excel e popula todas as tabelas normalizadas.
"""

import os
import json
import ssl
import urllib.request
import urllib.parse
from datetime import datetime, date, time
from pathlib import Path

import openpyxl

# Fix SSL certificate issue on macOS
SSL_CONTEXT = ssl.create_default_context()
SSL_CONTEXT.check_hostname = False
SSL_CONTEXT.verify_mode = ssl.CERT_NONE

# ============================================================
# CONFIG
# ============================================================
BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
EXCEL_PATH = BASE_DIR / "Base_Pericias.xlsx"

# Carregar do .env manualmente
env_path = BASE_DIR / ".env"
env_vars = {}
if env_path.exists():
    for line in env_path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env_vars[k.strip()] = v.strip()

SUPABASE_URL = env_vars.get("SUPABASE_URL", os.environ.get("SUPABASE_URL", ""))
SUPABASE_KEY = env_vars.get("SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_SERVICE_KEY", ""))

# ============================================================
# SUPABASE REST HELPERS
# ============================================================

def supabase_request(table, method="GET", data=None, params=None):
    """Faz request à REST API do Supabase."""
    url = f"{SUPABASE_URL}/rest/v1/{table}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }

    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, context=SSL_CONTEXT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"  ERRO {e.code} em {method} {table}: {error_body[:300]}")
        raise


def supabase_insert(table, records):
    """Insere registros em lote (máx ~500 por vez)."""
    if not records:
        return []

    BATCH_SIZE = 200
    all_results = []
    for i in range(0, len(records), BATCH_SIZE):
        batch = records[i:i + BATCH_SIZE]
        result = supabase_request(table, method="POST", data=batch)
        all_results.extend(result)
    return all_results


def supabase_upsert(table, records, on_conflict="nome"):
    """Upsert (insert ou update se já existe)."""
    if not records:
        return []

    url = f"{SUPABASE_URL}/rest/v1/{table}"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation,resolution=merge-duplicates",
    }

    body = json.dumps(records).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, context=SSL_CONTEXT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"  ERRO upsert {table}: {error_body[:300]}")
        raise


# ============================================================
# HELPERS DE CONVERSÃO
# ============================================================

def safe_str(val):
    """Converte valor para string ou None."""
    if val is None:
        return None
    s = str(val).strip()
    return s if s and s != "-" and s.lower() != "none" else None


def safe_date(val):
    """Converte valor para formato ISO date ou None."""
    if val is None:
        return None

    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")

    s = str(val).strip()
    if not s or s == "-":
        return None

    # Tentar formatos brasileiros
    for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m"]:
        try:
            dt = datetime.strptime(s, fmt)
            if fmt == "%d/%m":
                dt = dt.replace(year=2026)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue

    return None


def safe_time(val):
    """Converte valor para formato HH:MM:SS ou None."""
    if val is None:
        return None

    if isinstance(val, time):
        return val.strftime("%H:%M:%S")
    if isinstance(val, datetime):
        return val.strftime("%H:%M:%S")

    s = str(val).strip()
    if not s or s == "-":
        return None

    # Formatos: "16:00:00", "08h15", "8h30"
    s = s.replace("h", ":").replace("H", ":")
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
        return f"{h:02d}:{m:02d}:00"
    except (ValueError, IndexError):
        return None


def safe_decimal(val):
    """Converte valor para decimal ou None."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def safe_bool(val):
    """Converte valor para boolean."""
    if val is None:
        return False
    s = str(val).strip().lower()
    return s in ("sim", "true", "1", "yes", "s")


# ============================================================
# LEITURA DO EXCEL
# ============================================================

def ler_excel():
    """Lê todas as linhas do Excel e retorna lista de dicts."""
    print(f"Lendo Excel: {EXCEL_PATH}")
    wb = openpyxl.load_workbook(str(EXCEL_PATH), read_only=True, data_only=True)
    ws = wb.active

    headers = [cell.value for cell in ws[1]]
    rows = []

    for row in ws.iter_rows(min_row=2, values_only=True):
        data = {}
        for i, h in enumerate(headers):
            if h and i < len(row):
                data[h] = row[i]
        if data.get("Número do Processo"):
            rows.append(data)

    wb.close()
    print(f"  {len(rows)} processos lidos")
    return rows


# ============================================================
# MIGRAÇÃO
# ============================================================

def migrar_peritos(rows):
    """Extrai e insere peritos únicos."""
    print("\n=== PERITOS ===")

    peritos_set = set()

    for row in rows:
        # Perito responsável
        resp = safe_str(row.get("Perito Responsável"))
        if resp:
            peritos_set.add(resp)

        # Peritos no processo (separados por |)
        outros = safe_str(row.get("Peritos no Processo"))
        if outros:
            for p in outros.split("|"):
                nome = p.strip()
                if nome:
                    peritos_set.add(nome)

    # Normalizar: separar nomes curtos (ex: "Anna Paula Marsiglia") dos completos (ex: "ANNA PAULA MARSIGLIA DE OLIVEIRA")
    # Agrupar por primeiro+segundo nome
    from collections import defaultdict
    groups = defaultdict(list)

    for nome in peritos_set:
        # Chave de agrupamento: primeiras 2 palavras em minúsculo
        words = nome.lower().split()
        key = " ".join(words[:2]) if len(words) >= 2 else words[0]
        groups[key].append(nome)

    records = []
    for key, nomes in groups.items():
        # Ordenar por tamanho: mais curto = "nome", mais longo = "nome_completo"
        nomes.sort(key=len)
        nome_curto = nomes[0]
        nome_longo = nomes[-1] if len(nomes) > 1 and nomes[-1] != nomes[0] else None
        records.append({
            "nome": nome_curto,
            "nome_completo": nome_longo,
            "ativo": True,
        })

    print(f"  {len(records)} peritos únicos encontrados")
    for r in records:
        print(f"    - {r['nome']} ({r.get('nome_completo', '-')})")

    result = supabase_insert("peritos", records)
    print(f"  {len(result)} peritos inseridos")

    # Retornar mapa nome→id
    perito_id_map = {}
    for r in result:
        perito_id_map[r["nome"].lower()] = r["id"]
        if r.get("nome_completo"):
            perito_id_map[r["nome_completo"].lower()] = r["id"]

    return perito_id_map


def migrar_processos(rows):
    """Insere processos na tabela principal."""
    print("\n=== PROCESSOS ===")

    records = []
    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        if not num:
            continue

        records.append({
            "numero_sequencial": row.get("#"),
            "status": safe_str(row.get("Status")),
            "numero_processo": num,
            "vara": safe_str(row.get("Vara")),
            "reclamante": safe_str(row.get("Reclamante")),
            "pedido": safe_str(row.get("Pedido")),
            "insalubridade": safe_str(row.get("Insalubridade")),
            "periculosidade": safe_str(row.get("Periculosidade")),
            "endereco": safe_str(row.get("Endereço")),
            "cargo": safe_str(row.get("Cargo")),
            "admissao": safe_date(row.get("Admissão")),
            "demissao": safe_date(row.get("Demissão")),
            "cargo_2": safe_str(row.get("Cargo 2")),
            "data_mudanca_cargo_2": safe_date(row.get("Data Mudança Cargo 2")),
            "cargo_3": safe_str(row.get("Cargo 3")),
            "data_mudanca_cargo_3": safe_date(row.get("Data Mudança Cargo 3")),
            "data_autuacao": safe_date(row.get("Data de Autuação")),
            "prescricao": safe_date(row.get("Prescrição")),
            "cidade": safe_str(row.get("Cidade")),
            "data_audiencia_instrucao": safe_date(row.get("Data Audiência Instrução")),
            "hora_audiencia": safe_time(row.get("Hora Audiência")),
            "juiz": safe_str(row.get("Juiz")),
            "emails": safe_str(row.get("Emails")),
            "honorarios": safe_decimal(row.get("Honorários (R$)")),
            "status_honorarios": safe_str(row.get("Status Honorários")),
            "data_julgamento": safe_date(row.get("Data Julgamento")),
            "observacoes": safe_str(row.get("Observações")),
            "laudo_status": safe_str(row.get("Laudo")),
            "data_limite_entrega_laudo": safe_date(row.get("Data Limite Entrega Laudo")),
            "data_limite_impugnacao": safe_date(row.get("Data Limite Impugnação")),
            "grau_risco_nr4": safe_str(row.get("Grau de Risco NR4")),
            "outras_infos_pericia": safe_str(row.get("Outras Infos Perícia")),
        })

    print(f"  {len(records)} processos a inserir")
    result = supabase_insert("processos", records)
    print(f"  {len(result)} processos inseridos")

    # Retornar mapa numero_processo → id
    processo_id_map = {r["numero_processo"]: r["id"] for r in result}
    return processo_id_map


def migrar_reclamadas(rows, processo_id_map):
    """Extrai e insere reclamadas (principal + demais)."""
    print("\n=== RECLAMADAS ===")

    records = []
    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        # Reclamada principal
        nome_principal = safe_str(row.get("Reclamada"))
        if nome_principal:
            records.append({
                "processo_id": pid,
                "nome": nome_principal,
                "cnpj": safe_str(row.get("CNPJ Reclamada")),
                "ramo_atividade": safe_str(row.get("Ramo de Atividade")),
                "principal": True,
            })

        # Demais reclamadas
        demais = safe_str(row.get("Demais Reclamadas"))
        if demais:
            cnpjs_demais = safe_str(row.get("CNPJ Demais Reclamadas")) or ""
            ramos_demais = safe_str(row.get("Ramo Ativ. Demais Reclamadas")) or ""

            # Separar por | ou ;
            nomes = [n.strip() for n in demais.replace("|", ";").split(";") if n.strip()]
            cnpjs = [c.strip() for c in cnpjs_demais.replace("|", ";").split(";")]
            ramos = [r.strip() for r in ramos_demais.replace("|", ";").split(";")]

            for i, nome in enumerate(nomes):
                records.append({
                    "processo_id": pid,
                    "nome": nome,
                    "cnpj": cnpjs[i] if i < len(cnpjs) and cnpjs[i] else None,
                    "ramo_atividade": ramos[i] if i < len(ramos) and ramos[i] else None,
                    "principal": False,
                })

    print(f"  {len(records)} reclamadas a inserir")
    result = supabase_insert("reclamadas", records)
    print(f"  {len(result)} reclamadas inseridas")


def migrar_processo_peritos(rows, processo_id_map, perito_id_map):
    """Cria relações N:N entre processos e peritos."""
    print("\n=== PROCESSO_PERITOS ===")

    records = []
    seen = set()

    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        resp_nome = safe_str(row.get("Perito Responsável"))
        tipo = safe_str(row.get("Tipo Perícia (Perito)"))
        peritos_str = safe_str(row.get("Peritos no Processo"))

        # Perito responsável
        if resp_nome:
            resp_id = perito_id_map.get(resp_nome.lower())
            if resp_id:
                key = (pid, resp_id)
                if key not in seen:
                    seen.add(key)
                    records.append({
                        "processo_id": pid,
                        "perito_id": resp_id,
                        "tipo_pericia": tipo,
                        "responsavel": True,
                    })

        # Demais peritos no processo
        if peritos_str:
            for p in peritos_str.split("|"):
                nome = p.strip()
                if not nome:
                    continue
                perito_id = perito_id_map.get(nome.lower())
                if perito_id:
                    key = (pid, perito_id)
                    if key not in seen:
                        seen.add(key)
                        records.append({
                            "processo_id": pid,
                            "perito_id": perito_id,
                            "tipo_pericia": None,
                            "responsavel": False,
                        })

    print(f"  {len(records)} relações a inserir")
    if records:
        result = supabase_insert("processo_peritos", records)
        print(f"  {len(result)} relações inseridas")


def migrar_pericias(rows, processo_id_map):
    """Insere dados de perícia/vistoria."""
    print("\n=== PERICIAS ===")

    records = []
    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        # Só inserir se tem pelo menos algum dado de perícia
        dp = safe_date(row.get("Data Perícia"))
        dv = safe_str(row.get("Data Vistoria"))
        ativ = safe_str(row.get("Atividades Descritas"))

        if not any([dp, dv, ativ]):
            continue

        # Acompanhantes → JSON array
        acomp_str = safe_str(row.get("Acompanhantes"))
        acompanhantes = None
        if acomp_str:
            acompanhantes = [a.strip() for a in acomp_str.replace("|", ";").split(";") if a.strip()]

        records.append({
            "processo_id": pid,
            "data_pericia": dp,
            "hora_pericia": safe_time(row.get("Hora Perícia")),
            "data_vistoria": safe_str(row.get("Data Vistoria")),
            "hora_vistoria": safe_str(row.get("Hora Vistoria")),
            "local_vistoria": safe_str(row.get("Local Vistoria")),
            "acompanhantes": json.dumps(acompanhantes) if acompanhantes else None,
            "atividades_descritas": ativ,
            "equipamentos_utilizados": safe_str(row.get("Equipamentos Utilizados")),
            "setor": safe_str(row.get("Setor")),
            "localizacao": safe_str(row.get("Localização")),
            "construcao": safe_str(row.get("Construção")),
            "cobertura": safe_str(row.get("Cobertura")),
            "piso": safe_str(row.get("Piso")),
            "iluminacao": safe_str(row.get("Iluminação")),
            "ventilacao": safe_str(row.get("Ventilação")),
            "pe_direito_m": safe_decimal(row.get("Pé Direito (m)")),
            "area_total_m2": safe_decimal(row.get("Área Total (m2)")),
        })

    print(f"  {len(records)} pericias a inserir")
    if records:
        result = supabase_insert("pericias", records)
        print(f"  {len(result)} pericias inseridas")


def migrar_quesitos(rows, processo_id_map):
    """Insere quesitos por processo."""
    print("\n=== QUESITOS ===")

    records = []
    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        qr = safe_str(row.get("Quesitos Reclamante"))
        if qr:
            records.append({
                "processo_id": pid,
                "parte": "reclamante",
                "conteudo": qr,
            })

        qd = safe_str(row.get("Quesitos Reclamada"))
        if qd:
            records.append({
                "processo_id": pid,
                "parte": "reclamada",
                "conteudo": qd,
            })

    print(f"  {len(records)} quesitos a inserir")
    if records:
        result = supabase_insert("quesitos", records)
        print(f"  {len(result)} quesitos inseridos")


def migrar_epis(rows, processo_id_map):
    """Extrai EPIs/EPCs, cria catálogo e associa aos processos."""
    print("\n=== EPIs / EPCs ===")

    # Coletar todos os EPIs e EPCs únicos
    epis_set = set()
    epcs_set = set()

    for row in rows:
        epis_str = safe_str(row.get("EPIs Fornecidos"))
        if epis_str:
            for e in epis_str.replace("|", ";").split(";"):
                nome = e.strip().lower()
                if nome and len(nome) > 1:
                    epis_set.add(nome)

        epcs_str = safe_str(row.get("EPCs Existentes"))
        if epcs_str:
            for e in epcs_str.replace("|", ";").split(";"):
                nome = e.strip().lower()
                if nome and len(nome) > 1:
                    epcs_set.add(nome)

    # Inserir catálogo
    catalogo_records = []
    for nome in epis_set:
        catalogo_records.append({"nome": nome, "tipo": "EPI"})
    for nome in epcs_set:
        catalogo_records.append({"nome": nome, "tipo": "EPC"})

    print(f"  {len(epis_set)} EPIs + {len(epcs_set)} EPCs únicos")

    if not catalogo_records:
        print("  Nenhum EPI/EPC encontrado nos dados")
        return

    cat_result = supabase_insert("catalogo_epis", catalogo_records)
    print(f"  {len(cat_result)} itens no catálogo")

    # Mapa nome→id
    epi_id_map = {r["nome"]: r["id"] for r in cat_result}

    # Associar aos processos
    assoc_records = []
    seen = set()

    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        for field in ["EPIs Fornecidos", "EPCs Existentes"]:
            val = safe_str(row.get(field))
            if val:
                for e in val.replace("|", ";").split(";"):
                    nome = e.strip().lower()
                    eid = epi_id_map.get(nome)
                    if eid:
                        key = (pid, eid)
                        if key not in seen:
                            seen.add(key)
                            assoc_records.append({
                                "processo_id": pid,
                                "epi_id": eid,
                            })

    if assoc_records:
        result = supabase_insert("processo_epis", assoc_records)
        print(f"  {len(result)} associações inseridas")


def migrar_agentes(rows, processo_id_map):
    """Extrai agentes insalubres/periculosos, cria catálogo e associa."""
    print("\n=== AGENTES INSALUBRES / PERICULOSOS ===")

    agentes_ins = set()
    agentes_per = set()

    for row in rows:
        ins = safe_str(row.get("Agentes Insalubres Avaliados")) or safe_str(row.get("Insalubridade"))
        if ins:
            for a in ins.replace("|", ";").split(";"):
                nome = a.strip()
                if nome and len(nome) > 1:
                    agentes_ins.add(nome)

        per = safe_str(row.get("Agentes Periculosos Avaliados")) or safe_str(row.get("Periculosidade"))
        if per:
            for a in per.replace("|", ";").split(";"):
                nome = a.strip()
                if nome and len(nome) > 1:
                    agentes_per.add(nome)

    catalogo = []
    for nome in agentes_ins:
        catalogo.append({"nome": nome, "tipo": "insalubre", "nr_referencia": "NR15"})
    for nome in agentes_per:
        catalogo.append({"nome": nome, "tipo": "periculoso", "nr_referencia": "NR16"})

    print(f"  {len(agentes_ins)} agentes insalubres + {len(agentes_per)} periculosos")

    if not catalogo:
        print("  Nenhum agente encontrado nos dados")
        return

    cat_result = supabase_insert("catalogo_agentes", catalogo)
    print(f"  {len(cat_result)} agentes no catálogo")

    agente_id_map = {}
    for r in cat_result:
        agente_id_map[(r["nome"], r["tipo"])] = r["id"]

    # Associar aos processos
    assoc = []
    seen = set()

    for row in rows:
        num = safe_str(row.get("Número do Processo"))
        pid = processo_id_map.get(num)
        if not pid:
            continue

        for field, tipo in [("Insalubridade", "insalubre"), ("Periculosidade", "periculoso"),
                            ("Agentes Insalubres Avaliados", "insalubre"), ("Agentes Periculosos Avaliados", "periculoso")]:
            val = safe_str(row.get(field))
            if val:
                for a in val.replace("|", ";").split(";"):
                    nome = a.strip()
                    aid = agente_id_map.get((nome, tipo))
                    if aid:
                        key = (pid, aid)
                        if key not in seen:
                            seen.add(key)
                            assoc.append({
                                "processo_id": pid,
                                "agente_id": aid,
                            })

    if assoc:
        # Usar upsert para ignorar duplicatas (UNIQUE constraint em processo_id+agente_id)
        try:
            result = supabase_insert("processo_agentes", assoc)
            print(f"  {len(result)} associações inseridas")
        except Exception as e:
            if "23505" in str(e):
                # Inserir uma por uma, ignorando duplicatas
                inserted = 0
                for a in assoc:
                    try:
                        supabase_insert("processo_agentes", [a])
                        inserted += 1
                    except Exception:
                        pass
                print(f"  {inserted}/{len(assoc)} associações inseridas (duplicatas ignoradas)")
            else:
                raise


# ============================================================
# MAIN
# ============================================================

def main():
    print("=" * 60)
    print("SmartFlow - Migração Excel → Supabase")
    print("=" * 60)
    print(f"URL: {SUPABASE_URL}")
    print(f"Excel: {EXCEL_PATH}")

    # 1. Ler Excel
    rows = ler_excel()

    # 2. Migrar peritos
    perito_id_map = migrar_peritos(rows)

    # 3. Migrar processos
    processo_id_map = migrar_processos(rows)

    # 4. Migrar reclamadas
    migrar_reclamadas(rows, processo_id_map)

    # 5. Migrar relações processo-perito
    migrar_processo_peritos(rows, processo_id_map, perito_id_map)

    # 6. Migrar perícias
    migrar_pericias(rows, processo_id_map)

    # 7. Migrar quesitos
    migrar_quesitos(rows, processo_id_map)

    # 8. Migrar EPIs
    migrar_epis(rows, processo_id_map)

    # 9. Migrar agentes
    migrar_agentes(rows, processo_id_map)

    print("\n" + "=" * 60)
    print("MIGRAÇÃO CONCLUÍDA!")
    print("=" * 60)


if __name__ == "__main__":
    main()
