#!/usr/bin/env python3
"""
SmartFlow — Cliente Supabase compartilhado para todos os pipelines.
Substitui leitura/escrita do Base_Pericias.xlsx por REST API.
"""

import os
import json
import ssl
import urllib.request
import urllib.parse
from pathlib import Path

# ============================================================
# CONFIG
# ============================================================
_BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
_env_path = _BASE_DIR / ".env"
_env_vars = {}
if _env_path.exists():
    for line in _env_path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            _env_vars[k.strip()] = v.strip()

SUPABASE_URL = _env_vars.get("SUPABASE_URL", os.environ.get("SUPABASE_URL", ""))
SUPABASE_KEY = _env_vars.get("SUPABASE_SERVICE_KEY", os.environ.get("SUPABASE_SERVICE_KEY", ""))

# SSL fix for macOS
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


# ============================================================
# HTTP HELPERS
# ============================================================

def _request(path, method="GET", data=None, headers_extra=None):
    """Request genérico ao Supabase REST API."""
    url = f"{SUPABASE_URL}/rest/v1/{path}"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    if headers_extra:
        headers.update(headers_extra)

    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, context=_SSL_CTX) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text.strip() else []
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        print(f"  ERRO {e.code} em {method} {path}: {error_body[:300]}")
        raise


def _get(path):
    return _request(path, method="GET")


def _post(path, data):
    return _request(path, method="POST", data=data)


def _patch(path, data):
    return _request(path, method="PATCH", data=data)


def _upsert(table, data, on_conflict=None):
    """Insert com merge em duplicatas."""
    headers_extra = {"Prefer": "return=representation,resolution=merge-duplicates"}
    return _request(table, method="POST", data=data, headers_extra=headers_extra)


def _delete(path):
    return _request(path, method="DELETE")


def _insert_batch(table, records, batch_size=200):
    """Insert em lotes."""
    if not records:
        return []
    results = []
    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        results.extend(_post(table, batch))
    return results


# ============================================================
# PROCESSOS
# ============================================================

def get_processo(numero_processo):
    """
    Busca um processo completo por número em 1 ÚNICO request HTTP.
    Usa embedded resources do PostgREST para trazer tudo com JOINs inline.
    Retorna dict compatível com o formato legado (headers Excel).
    """
    encoded = urllib.parse.quote(numero_processo.strip())

    # 1 request com todas as relações embutidas
    select = ",".join([
        "*",
        "processo_empresas(*,empresas(*))",
        "processo_peritos(*,peritos(*))",
        "pericias(*)",
        "quesitos(*)",
    ])
    procs = _get(f"processos?numero_processo=eq.{encoded}&select={select}")
    if not procs:
        return None

    proc = procs[0]

    # ── Empresas (reclamadas) ──
    proc_empresas = proc.pop("processo_empresas", []) or []
    proc["_empresas"] = proc_empresas

    principal = next((pe for pe in proc_empresas if pe.get("principal")), None)
    demais = [pe for pe in proc_empresas if not pe.get("principal")]

    if principal and principal.get("empresas"):
        emp = principal["empresas"]
        proc["Reclamada"] = emp.get("nome") or ""
        proc["CNPJ Reclamada"] = emp.get("cnpj") or ""
        proc["Ramo de Atividade"] = emp.get("ramo_atividade") or ""

    if demais:
        proc["Demais Reclamadas"] = " / ".join(
            pe["empresas"]["nome"] for pe in demais if pe.get("empresas") and pe["empresas"].get("nome"))
        proc["CNPJ Demais Reclamadas"] = " / ".join(
            pe["empresas"]["cnpj"] for pe in demais if pe.get("empresas") and pe["empresas"].get("cnpj"))
        proc["Ramo Ativ. Demais Reclamadas"] = " / ".join(
            pe["empresas"]["ramo_atividade"] for pe in demais if pe.get("empresas") and pe["empresas"].get("ramo_atividade"))

    # ── Peritos ──
    pp = proc.pop("processo_peritos", []) or []
    proc["_processo_peritos"] = pp

    responsavel = next((p for p in pp if p.get("responsavel")), None)
    if responsavel and responsavel.get("peritos"):
        proc["Perito Responsável"] = responsavel["peritos"]["nome"]
        proc["perito_responsavel"] = responsavel["peritos"]["nome"]
    proc["Tipo Perícia (Perito)"] = responsavel.get("tipo_pericia", "") if responsavel else ""

    if len(pp) > 1:
        proc["Multi-Perito"] = "Sim"
        proc["Peritos no Processo"] = " | ".join(
            p["peritos"]["nome_completo"] or p["peritos"]["nome"]
            for p in pp if p.get("peritos")
        )
    else:
        proc["Multi-Perito"] = "Não"

    # ── Perícia (1:1 — PostgREST retorna objeto, não array) ──
    pericias_raw = proc.pop("pericias", None)
    # Normalizar: pode ser dict (1:1) ou list
    if isinstance(pericias_raw, dict):
        pericias = [pericias_raw]
    elif isinstance(pericias_raw, list):
        pericias = pericias_raw
    else:
        pericias = []
    if pericias:
        per = pericias[0]
        proc["Data Perícia"] = per.get("data_pericia", "")
        proc["Hora Perícia"] = per.get("hora_pericia", "")
        proc["Data Vistoria"] = per.get("data_vistoria", "")
        proc["Hora Vistoria"] = per.get("hora_vistoria", "")
        proc["Local Vistoria"] = per.get("local_vistoria", "")
        proc["Acompanhantes"] = per.get("acompanhantes", "")
        proc["Atividades Descritas"] = per.get("atividades_descritas", "")
        proc["Versão Reclamada"] = per.get("versao_reclamada", "")
        proc["Depoimentos"] = per.get("depoimentos", "")
        proc["Produtos Químicos"] = per.get("produtos_quimicos", "")
        proc["Equipamentos Utilizados"] = per.get("equipamentos_utilizados", "")
        proc["Outras Infos Perícia"] = per.get("outras_info", "")
        proc["Setor"] = per.get("setor", "")
        proc["Localização"] = per.get("localizacao", "")
        proc["Construção"] = per.get("construcao", "")
        proc["Cobertura"] = per.get("cobertura", "")
        proc["Piso"] = per.get("piso", "")
        proc["Iluminação"] = per.get("iluminacao", "")
        proc["Ventilação"] = per.get("ventilacao", "")
        proc["Pé Direito (m)"] = per.get("pe_direito_m", "")
        proc["Área Total (m2)"] = per.get("area_total_m2", "")
        proc["EPIs Fornecidos"] = per.get("epis_fornecidos", "")
        proc["EPCs Existentes"] = per.get("epcs_existentes", "")
        proc["Agentes Insalubres Avaliados"] = per.get("agentes_insalubres_avaliados", "")
        proc["Agentes Periculosos Avaliados"] = per.get("agentes_periculosos_avaliados", "")
        proc["Grau de Risco NR4"] = per.get("grau_risco_nr4", "")
        proc["_pericia_id"] = per["id"]

    # ── Quesitos ──
    quesitos = proc.pop("quesitos", []) or []
    for q in quesitos:
        if q["parte"] == "reclamante":
            proc["Quesitos Reclamante"] = q.get("pergunta", "") or q.get("conteudo", "")
        elif q["parte"] == "reclamada":
            proc["Quesitos Reclamada"] = q.get("pergunta", "") or q.get("conteudo", "")

    # ── Mapear campos SQL → nomes legado (Excel headers) ──
    # Alinhado com schema reestruturado 2026-03-23
    _FIELD_MAP = {
        "numero_processo": "Número do Processo",
        "numero_sequencial": "#",
        "regiao_trt": "Região TRT",
        "vara": "Vara",
        "cidade": "Cidade",
        "reclamante_nome": "Reclamante",
        "reclamada_nome": "Reclamada",
        "cnpj_reclamada": "CNPJ Reclamada",
        "ramo_atividade": "Ramo de Atividade",
        "cargo": "Cargo",
        "cargo_2": "Cargo 2",
        "data_mudanca_cargo_2": "Data Mudança Cargo 2",
        "cargo_3": "Cargo 3",
        "data_mudanca_cargo_3": "Data Mudança Cargo 3",
        "data_admissao": "Admissão",
        "data_demissao": "Demissão",
        "data_autuacao": "Data de Autuação",
        "prescricao": "Prescrição",
        "pedido": "Pedido",
        "insalubridade": "Insalubridade",
        "periculosidade": "Periculosidade",
        "endereco_pericia": "Endereço",
        "data_audiencia_instrucao": "Data Audiência Instrução",
        "hora_audiencia": "Hora Audiência",
        "juiz": "Juiz",
        "emails": "Emails",
        "data_limite_entrega_laudo": "Data Limite Entrega Laudo",
        "data_limite_esclarecimentos": "Data Limite Esclarecimentos",
        "honorarios": "Honorários (R$)",
        "status_honorarios": "Status Honorários",
        "data_julgamento": "Data Julgamento",
        "laudo_status": "Laudo",
        "observacoes": "Observações",
        "status": "Status",
        "valor_causa": "Valor da Causa",
    }

    for sql_key, excel_key in _FIELD_MAP.items():
        if sql_key in proc and excel_key not in proc:
            val = proc[sql_key]
            proc[excel_key] = str(val).strip() if val else ""

    return proc


def get_processo_id(numero_processo):
    """Retorna apenas o UUID do processo."""
    encoded = urllib.parse.quote(numero_processo.strip())
    procs = _get(f"processos?numero_processo=eq.{encoded}&select=id")
    return procs[0]["id"] if procs else None


def upsert_processo(dados):
    """
    Insert ou update processo.
    dados deve conter 'numero_processo' como chave.
    Campos com valor None/vazio são ignorados no update.
    """
    num = dados.get("numero_processo")
    if not num:
        return None

    # Verificar se já existe
    existing_id = get_processo_id(num)

    # Filtrar campos válidos da tabela processos (schema v3 — 2026-03-25)
    # [P] = Pipeline automático (extract_final → create_supabase)
    # [C] = Checklist (writeback_checklist)
    # [M] = Manual (perito/admin)
    VALID_COLS = {
        # --- Pipeline [P] ---
        "numero_processo",              # [P] CAPA
        "numero_sequencial",            # [P] auto-gerado
        "regiao_trt",                   # [P] CAPA (pos 19-20 do nº processo)
        "vara",                         # [P] ATA
        "reclamante_nome",              # [P] CAPA (RECLAMANTE ou AUTOR)
        "valor_causa",                  # [P] CAPA
        "pedido",                       # [P] ATA
        "endereco_pericia",             # [P] ATA → Despacho → Intimação
        "cargo",                        # [P] Petição → CTPS → PPP
        "cargo_2",                      # [P] Petição
        "data_mudanca_cargo_2",         # [P] Petição
        "cargo_3",                      # [P] Petição
        "data_mudanca_cargo_3",         # [P] Petição
        "data_admissao",                # [P] CTPS Digital → Petição
        "data_demissao",                # [P] CTPS Digital → Petição
        "data_autuacao",                # [P] CAPA
        "prescricao",                   # [P] calculado (data_autuacao - 5 anos)
        "data_audiencia_instrucao",     # [P] ATA
        "juiz",                         # [P] ATA
        "cidade",                       # [P] extraído do endereço / ATA
        "emails",                       # [P] Intimação → ATA → Petição
        "data_limite_entrega_laudo",    # [P] Intimação → Despacho
        "data_limite_esclarecimentos",  # [P] Intimação (antigo data_limite_impugnacao)
        "insalubridade",                # [P] Petição + PPP (lista de agentes)
        "periculosidade",               # [P] Petição + PPP (lista de agentes)
        "perito_responsavel",           # [P] ATA (nomeação)
        "tipo_pericia",                 # [P] calculado (INS/PER/INS+PER)
        "status",                       # [P] auto: 'ativo'
        "metadata",                     # [P] JSON: campos_faltando, LLM, multi_perito
        # --- Pipeline [P] (raramente populados) ---
        "cnae",                         # [P] PPP
        "multi_perito",                 # [P] bool
        "peritos_no_processo",          # [P] JSON lista
        # --- Manual [M] ---
        "honorarios",                   # [M] valor R$
        "status_honorarios",            # [M] pago/pendente
        "data_julgamento",              # [M]
        "laudo_status",                 # [M] gerado/pendente
        "observacoes",                  # [M]
    }

    clean = {k: v for k, v in dados.items() if k in VALID_COLS and v is not None and str(v).strip()}

    # Fields that should NOT be overwritten by pipeline re-extraction
    # (manually entered via checklist / admin)
    CHECKLIST_PROTECTED = {
        'honorarios', 'status_honorarios', 'data_julgamento',
        'laudo_status', 'observacoes',
    }

    if existing_id:
        # Update — remove protected checklist fields to avoid overwriting manual input
        clean = {k: v for k, v in clean.items() if k not in CHECKLIST_PROTECTED}
        encoded = urllib.parse.quote(num)
        result = _patch(f"processos?numero_processo=eq.{encoded}", clean)
        return result[0] if result else None
    else:
        result = _post("processos", [clean])
        return result[0] if result else None


def update_processo_status(numero_processo, status):
    """Atualiza apenas o status de um processo."""
    encoded = urllib.parse.quote(numero_processo.strip())
    result = _patch(f"processos?numero_processo=eq.{encoded}", {"status": status})
    return result[0] if result else None


def get_all_processos(status=None, perito=None, limit=1000):
    """Lista processos com filtros opcionais."""
    params = f"select=*&limit={limit}&order=numero_sequencial.asc"
    if status:
        params += f"&status=eq.{urllib.parse.quote(status)}"
    return _get(f"processos?{params}")


# ============================================================
# RECLAMADAS
# ============================================================

def upsert_reclamadas(processo_id, reclamadas_list):
    """DEPRECATED: usar upsert_empresa() + upsert_processo_empresas() em vez disso.
    Mantida apenas para compatibilidade com scripts antigos.
    """
    # Deletar existentes
    _delete(f"reclamadas?processo_id=eq.{processo_id}")

    # Inserir novas
    records = [{"processo_id": processo_id, **r} for r in reclamadas_list]
    return _insert_batch("reclamadas", records) if records else []


# ============================================================
# EMPRESAS (catálogo global)
# ============================================================

def upsert_empresa(nome, cnpj=None, ramo_atividade=None, cnae=None,
                   endereco=None, cidade=None, estado=None):
    """Upsert empresa no catálogo global.
    Lookup: por CNPJ (se disponível) ou por nome exato.
    Returns: empresa_id (UUID string)
    """
    if not nome:
        return None

    # Tentar buscar por CNPJ primeiro
    if cnpj:
        encoded_cnpj = urllib.parse.quote(cnpj.strip())
        existing = _get(f"empresas?cnpj=eq.{encoded_cnpj}&select=id")
        if existing:
            # Atualizar dados se necessário
            update = {}
            if ramo_atividade:
                update["ramo_atividade"] = ramo_atividade
            if cnae:
                update["cnae"] = cnae
            if endereco:
                update["endereco"] = endereco
            if cidade:
                update["cidade"] = cidade
            if estado:
                update["estado"] = estado
            if update:
                _patch(f"empresas?id=eq.{existing[0]['id']}", update)
            return existing[0]["id"]

    # Buscar por nome exato
    encoded_nome = urllib.parse.quote(nome.strip())
    existing = _get(f"empresas?nome=eq.{encoded_nome}&select=id")
    if existing:
        return existing[0]["id"]

    # Criar nova
    record = {"nome": nome}
    if cnpj:
        record["cnpj"] = cnpj
    if ramo_atividade:
        record["ramo_atividade"] = ramo_atividade
    if cnae:
        record["cnae"] = cnae
    if endereco:
        record["endereco"] = endereco
    if cidade:
        record["cidade"] = cidade
    if estado:
        record["estado"] = estado

    result = _post("empresas", [record])
    return result[0]["id"] if result else None


def upsert_processo_empresas(processo_id, empresas_list):
    """Vincula empresas a um processo.
    empresas_list: [{"empresa_id": "uuid", "ordem": 1, "principal": True}, ...]
    Deletes existing links and inserts new ones.
    """
    if not processo_id or not empresas_list:
        return []

    # Deletar vínculos existentes
    _delete(f"processo_empresas?processo_id=eq.{processo_id}")

    # Inserir novos
    records = [{"processo_id": processo_id, **e} for e in empresas_list]
    return _insert_batch("processo_empresas", records) if records else []


def upsert_acompanhantes(pericia_id, acompanhantes_list):
    """Grava acompanhantes de uma perícia.
    acompanhantes_list: [{"nome": "Fulano", "funcao": "advogado", "empresa": "Acme"}, ...]
    """
    if not pericia_id or not acompanhantes_list:
        return []

    # Deletar existentes
    _delete(f"acompanhantes?pericia_id=eq.{pericia_id}")

    # Inserir novos
    records = [{"pericia_id": pericia_id, **a} for a in acompanhantes_list]
    return _insert_batch("acompanhantes", records) if records else []


# ============================================================
# PERITOS
# ============================================================

def get_perito(nome):
    """Busca perfil completo do perito por nome (com CREA, honorários, etc.)."""
    encoded = urllib.parse.quote(nome.strip())
    peritos = _get(f"peritos?nome=eq.{encoded}&select=*&ativo=eq.true")
    if peritos:
        return peritos[0]
    # Tentar por nome_completo
    peritos = _get(f"peritos?nome_completo=ilike.*{encoded}*&select=*&ativo=eq.true")
    return peritos[0] if peritos else None


def get_or_create_perito(nome, nome_completo=None):
    """Busca perito por nome ou cria se não existe."""
    encoded = urllib.parse.quote(nome.strip())
    peritos = _get(f"peritos?nome=eq.{encoded}&select=id,nome")
    if peritos:
        return peritos[0]["id"]

    # Tentar por nome_completo
    if nome_completo:
        encoded_full = urllib.parse.quote(nome_completo.strip())
        peritos = _get(f"peritos?nome_completo=eq.{encoded_full}&select=id,nome")
        if peritos:
            return peritos[0]["id"]

    # Criar novo
    result = _post("peritos", [{"nome": nome, "nome_completo": nome_completo, "ativo": True}])
    return result[0]["id"] if result else None


def upsert_processo_peritos(processo_id, perito_nome, tipo_pericia=None, responsavel=True,
                            outros_peritos=None):
    """
    Gerencia relações processo-perito.
    """
    # Deletar existentes
    _delete(f"processo_peritos?processo_id=eq.{processo_id}")

    records = []

    # Perito responsável
    if perito_nome:
        perito_id = get_or_create_perito(perito_nome)
        if perito_id:
            records.append({
                "processo_id": processo_id,
                "perito_id": perito_id,
                "tipo_pericia": tipo_pericia,
                "responsavel": True,
            })

    # Outros peritos
    if outros_peritos:
        for nome in outros_peritos:
            nome = nome.strip()
            if not nome:
                continue
            pid = get_or_create_perito(nome)
            if pid and pid not in [r["perito_id"] for r in records]:
                records.append({
                    "processo_id": processo_id,
                    "perito_id": pid,
                    "tipo_pericia": None,
                    "responsavel": False,
                })

    return _insert_batch("processo_peritos", records) if records else []


# ============================================================
# PERICIAS
# ============================================================

def upsert_pericia(processo_id, dados):
    """Insert ou update dados de perícia/vistoria na tabela pericias."""
    VALID_COLS = {
        "data_pericia", "hora_pericia", "data_vistoria", "hora_vistoria",
        "local_vistoria", "acompanhantes", "atividades_descritas",
        "versao_reclamada", "depoimentos", "produtos_quimicos",
        "equipamentos_utilizados", "outras_info",
        "setor", "localizacao", "construcao", "cobertura", "piso",
        "iluminacao", "ventilacao", "pe_direito_m", "area_total_m2",
        "epis_fornecidos", "epcs_existentes",
        "agentes_insalubres_avaliados", "agentes_periculosos_avaliados",
        "insalubridade_analise", "periculosidade_analise",
        "grau_risco_nr4",
    }

    clean = {k: v for k, v in dados.items() if k in VALID_COLS and v is not None}

    # Verificar se já existe
    existing = _get(f"pericias?processo_id=eq.{processo_id}&select=id")

    if existing:
        result = _patch(f"pericias?processo_id=eq.{processo_id}", clean)
    else:
        clean["processo_id"] = processo_id
        result = _post("pericias", [clean])

    return result[0] if result else None


# ============================================================
# QUESITOS
# ============================================================

def upsert_quesitos(processo_id, parte, conteudo):
    """Insert ou update quesitos. Grava no campo 'pergunta' da tabela."""
    existing = _get(f"quesitos?processo_id=eq.{processo_id}&parte=eq.{parte}&select=id")

    if existing:
        _patch(f"quesitos?id=eq.{existing[0]['id']}", {"pergunta": conteudo})
    else:
        _post("quesitos", [{"processo_id": processo_id, "parte": parte, "numero": 1, "pergunta": conteudo}])


# ============================================================
# EPIs / EPCs
# ============================================================

def upsert_epis(processo_id, epis_list, tipo="EPI"):
    """
    Gerencia EPIs/EPCs de um processo.
    epis_list: lista de nomes de EPIs
    """
    if not epis_list:
        return

    for nome in epis_list:
        nome = nome.strip().lower()
        if not nome or len(nome) < 2:
            continue

        # Buscar ou criar no catálogo
        encoded = urllib.parse.quote(nome)
        existing = _get(f"catalogo_epis?nome=eq.{encoded}&select=id")
        if existing:
            epi_id = existing[0]["id"]
        else:
            result = _post("catalogo_epis", [{"nome": nome, "tipo": tipo}])
            epi_id = result[0]["id"] if result else None

        if epi_id:
            # Verificar se associação já existe
            assoc = _get(f"processo_epis?processo_id=eq.{processo_id}&epi_id=eq.{epi_id}&select=id")
            if not assoc:
                _post("processo_epis", [{"processo_id": processo_id, "epi_id": epi_id}])


# ============================================================
# AGENTES
# ============================================================

def upsert_agentes(processo_id, agentes_list, tipo="insalubre"):
    """
    Gerencia agentes insalubres/periculosos de um processo.
    agentes_list: lista de nomes de agentes
    """
    if not agentes_list:
        return

    nr = "NR15" if tipo == "insalubre" else "NR16"

    for nome in agentes_list:
        nome = nome.strip()
        if not nome or len(nome) < 2:
            continue

        encoded_nome = urllib.parse.quote(nome)
        existing = _get(f"agentes?nome=eq.{encoded_nome}&tipo=eq.{tipo}&select=id")
        if existing:
            agente_id = existing[0]["id"]
        else:
            result = _post("agentes", [{"nome": nome, "tipo": tipo, "nr": nr}])
            agente_id = result[0]["id"] if result else None

        if agente_id:
            assoc = _get(f"processo_agentes?processo_id=eq.{processo_id}&agente_id=eq.{agente_id}&select=id")
            if not assoc:
                _post("processo_agentes", [{"processo_id": processo_id, "agente_id": agente_id}])


# ============================================================
# LAUDOS
# ============================================================

def registrar_laudo(processo_id, tipo, caminho_arquivo, data_geracao=None):
    """Registra um laudo gerado na tabela laudos."""
    from datetime import datetime
    record = {
        "processo_id": processo_id,
        "tipo": tipo,
        "caminho_arquivo": caminho_arquivo,
        "data_geracao": data_geracao or datetime.now().isoformat(),
        "status": "gerado",
    }
    try:
        result = _post("laudos", [record])
        return result[0] if result else None
    except Exception as e:
        # Se falhar por coluna não existir, tentar com menos campos
        print(f"  ⚠ Erro no registro (tentando campos mínimos): {e}")
        record_min = {
            "processo_id": processo_id,
            "tipo": tipo,
            "status": "gerado",
        }
        try:
            result = _post("laudos", [record_min])
            return result[0] if result else None
        except Exception as e2:
            print(f"  ⚠ Registro falhou: {e2}")
            return None


# ============================================================
# BUSCA SEMÂNTICA (Vector Store)
# ============================================================

_embedding_model = None

def _get_embedding_model():
    """Carrega o modelo de embeddings (lazy)."""
    global _embedding_model
    if _embedding_model is None:
        from sentence_transformers import SentenceTransformer
        _embedding_model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
    return _embedding_model


def buscar_conhecimento(query, tipo=None, top_k=5, threshold=0.3):
    """
    Busca semântica na base de conhecimento.
    Usa busca client-side com embeddings pré-calculados para evitar
    conflitos de overloading de funções RPC no Supabase.

    Args:
        query: texto de busca (ex: "análise de ruído em fábrica")
        tipo: filtrar por tipo (laudo_referencia, norma_regulamentadora, guia, impugnacao)
        top_k: número máximo de resultados
        threshold: similaridade mínima (0-1)

    Returns:
        Lista de dicts com titulo, tipo, conteudo, similarity
    """
    import numpy as np

    model = _get_embedding_model()
    query_embedding = model.encode([query])[0]

    # Buscar chunks do tipo desejado via REST (sem RPC)
    filter_query = f"documentos_conhecimento?select=id,titulo,tipo,conteudo,embedding"
    if tipo:
        filter_query += f"&tipo=eq.{tipo}"
    filter_query += "&limit=500"

    try:
        rows = _get(filter_query)
    except Exception as e:
        print(f"  ⚠ Erro ao buscar base_conhecimento: {e}")
        return []

    if not rows:
        return []

    # Calcular similaridade client-side (cosine similarity)
    results = []
    for row in rows:
        emb_str = row.get('embedding')
        if not emb_str:
            continue
        try:
            # Parse embedding string "[0.1,0.2,...]" to numpy array
            if isinstance(emb_str, str):
                emb = np.array(json.loads(emb_str), dtype=np.float32)
            elif isinstance(emb_str, list):
                emb = np.array(emb_str, dtype=np.float32)
            else:
                continue

            # Cosine similarity
            sim = float(np.dot(query_embedding, emb) / (
                np.linalg.norm(query_embedding) * np.linalg.norm(emb) + 1e-8
            ))

            if sim >= threshold:
                results.append({
                    'id': row['id'],
                    'titulo': row.get('titulo', ''),
                    'tipo': row.get('tipo', ''),
                    'conteudo': row.get('conteudo', ''),
                    'similarity': round(sim, 4)
                })
        except (json.JSONDecodeError, ValueError):
            continue

    # Ordenar por similaridade decrescente
    results.sort(key=lambda x: x['similarity'], reverse=True)
    return results[:top_k]


def buscar_processos_similares(query, numero_processo_excluir=None, top_k=3, threshold=0.3):
    """
    Busca semântica nos chunks de processos passados para encontrar
    casos similares (mesma atividade, cargo, agentes, etc.).

    Exclui o próprio processo sendo analisado.

    Args:
        query: texto de busca (cargo + atividades + agentes)
        numero_processo_excluir: número do processo atual (para não retornar ele mesmo)
        top_k: número máximo de resultados
        threshold: similaridade mínima (0-1)

    Returns:
        Lista de dicts com numero_processo, conteudo, similarity, tipo_documento
    """
    import numpy as np

    model = _get_embedding_model()
    query_embedding = model.encode([query])[0]

    # Buscar chunks via REST (sem RPC para evitar timeout)
    filter_query = "processo_chunks?select=id,numero_processo,conteudo,tipo_documento,embedding&limit=500"
    try:
        rows = _get(filter_query)
    except Exception as e:
        print(f"  ⚠ Erro ao buscar processo_chunks: {e}")
        return []

    if not rows:
        return []

    # Calcular similaridade client-side
    results = []
    for row in rows:
        num = row.get("numero_processo", "")
        if num == numero_processo_excluir:
            continue

        emb_str = row.get('embedding')
        if not emb_str:
            continue
        try:
            if isinstance(emb_str, str):
                emb = np.array(json.loads(emb_str), dtype=np.float32)
            elif isinstance(emb_str, list):
                emb = np.array(emb_str, dtype=np.float32)
            else:
                continue

            sim = float(np.dot(query_embedding, emb) / (
                np.linalg.norm(query_embedding) * np.linalg.norm(emb) + 1e-8
            ))

            if sim >= threshold:
                results.append({
                    'numero_processo': num,
                    'conteudo': row.get('conteudo', ''),
                    'tipo_documento': row.get('tipo_documento', ''),
                    'similarity': round(sim, 4)
                })
        except (json.JSONDecodeError, ValueError):
            continue

    # Ordenar e agrupar por processo
    results.sort(key=lambda x: x['similarity'], reverse=True)
    vistos = set()
    filtrados = []
    for r in results:
        if r['numero_processo'] in vistos:
            continue
        vistos.add(r['numero_processo'])
        filtrados.append(r)
        if len(filtrados) >= top_k:
            break

    return filtrados


# ============================================================
# STORAGE (Upload/Download de arquivos)
# ============================================================

def storage_upload(bucket: str, file_path, storage_path: str = None) -> bool:
    """
    Upload de arquivo para Supabase Storage.

    Args:
        bucket: nome do bucket (templates, checklists, pre-laudos, processospdf)
        file_path: caminho local do arquivo (str ou Path)
        storage_path: caminho no storage (default: nome do arquivo)

    Returns:
        True se sucesso
    """
    import mimetypes
    from pathlib import Path as _Path

    file_path = _Path(file_path)
    if storage_path is None:
        storage_path = file_path.name

    mime_type, _ = mimetypes.guess_type(str(file_path))
    if mime_type is None:
        mime_type = "application/octet-stream"

    with open(file_path, "rb") as f:
        data = f.read()

    encoded_path = urllib.parse.quote(storage_path, safe="/")
    url = f"storage/v1/object/{bucket}/{encoded_path}"

    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/{url}",
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "apikey": SUPABASE_KEY,
                "Content-Type": mime_type,
                "x-upsert": "true",
            },
        )
        resp = urllib.request.urlopen(req, context=_SSL_CTX)
        return True
    except Exception as e:
        print(f"  ✗ Storage upload error: {e}")
        return False


def storage_download(bucket: str, storage_path: str, local_path) -> bool:
    """
    Download de arquivo do Supabase Storage.

    Args:
        bucket: nome do bucket
        storage_path: caminho no storage
        local_path: caminho local para salvar (str ou Path)

    Returns:
        True se sucesso
    """
    from pathlib import Path as _Path

    local_path = _Path(local_path)
    encoded_path = urllib.parse.quote(storage_path, safe="/")
    url = f"storage/v1/object/{bucket}/{encoded_path}"

    try:
        req = urllib.request.Request(
            f"{SUPABASE_URL}/{url}",
            headers={
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "apikey": SUPABASE_KEY,
            },
        )
        resp = urllib.request.urlopen(req, context=_SSL_CTX)

        local_path.parent.mkdir(parents=True, exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(resp.read())
        return True
    except Exception as e:
        print(f"  ✗ Storage download error: {e}")
        return False


def storage_list(bucket: str, prefix: str = "") -> list:
    """
    Lista arquivos em um bucket do Storage.

    Args:
        bucket: nome do bucket
        prefix: prefixo/pasta para filtrar

    Returns:
        Lista de dicts com name, id, metadata
    """
    url = f"{SUPABASE_URL}/storage/v1/object/list/{bucket}"
    data = json.dumps({"prefix": prefix, "limit": 1000}).encode()

    try:
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "apikey": SUPABASE_KEY,
            "Content-Type": "application/json",
        })
        resp = urllib.request.urlopen(req, context=_SSL_CTX)
        return json.loads(resp.read()) or []
    except Exception as e:
        print(f"  ✗ Storage list error: {e}")
        return []


def storage_get_url(bucket: str, storage_path: str) -> str:
    """Retorna URL pública (signed) para download de arquivo."""
    encoded_path = urllib.parse.quote(storage_path, safe="/")
    return f"{SUPABASE_URL}/storage/v1/object/{bucket}/{encoded_path}"


# ============================================================
# RECLAMANTES — Catálogo de trabalhadores
# ============================================================

def upsert_reclamante(nome):
    """Cria ou retorna ID de reclamante no catálogo."""
    if not nome or not nome.strip():
        return None
    nome = nome.strip()
    existing = _get(f"reclamantes?nome=eq.{urllib.parse.quote(nome)}&limit=1")
    if existing:
        return existing[0]["id"]
    result = _post("reclamantes", {"nome": nome})
    return result[0]["id"] if result else None


def vincular_reclamante_processo(processo_id, reclamante_id):
    """Vincula reclamante ao processo via FK reclamante_id."""
    return _patch(f"processos?id=eq.{processo_id}", {"reclamante_id": reclamante_id})


# ============================================================
# ADVOGADOS — Catálogo de advogados
# ============================================================

def upsert_advogado(nome, oab=None, email=None, escritorio=None):
    """Cria ou retorna ID de advogado no catálogo."""
    if not nome or not nome.strip():
        return None
    nome = nome.strip()
    existing = _get(f"advogados?nome=eq.{urllib.parse.quote(nome)}&limit=1")
    if existing:
        adv_id = existing[0]["id"]
        # Atualizar OAB/email se vieram novos dados
        update = {}
        if oab and not existing[0].get("oab"):
            update["oab"] = oab
        if email and not existing[0].get("email"):
            update["email"] = email
        if escritorio and not existing[0].get("escritorio"):
            update["escritorio"] = escritorio
        if update:
            _patch(f"advogados?id=eq.{adv_id}", update)
        return adv_id
    record = {"nome": nome}
    if oab:
        record["oab"] = oab
    if email:
        record["email"] = email
    if escritorio:
        record["escritorio"] = escritorio
    result = _post("advogados", record)
    return result[0]["id"] if result else None


def vincular_advogado_processo(processo_id, advogado_id, parte="reclamante"):
    """Vincula advogado ao processo."""
    existing = _get(f"processo_advogados?processo_id=eq.{processo_id}&advogado_id=eq.{advogado_id}&limit=1")
    if existing:
        return existing[0]
    return _post("processo_advogados", {
        "processo_id": processo_id,
        "advogado_id": advogado_id,
        "parte": parte,
    })


# ============================================================
# ASSISTENTES TÉCNICOS — Catálogo
# ============================================================

def upsert_assistente_tecnico(nome, email=None):
    """Cria ou retorna ID de assistente técnico no catálogo."""
    if not nome or not nome.strip():
        return None
    nome = nome.strip()
    existing = _get(f"assistentes_tecnicos?nome=eq.{urllib.parse.quote(nome)}&limit=1")
    if existing:
        ast_id = existing[0]["id"]
        if email and not existing[0].get("email"):
            _patch(f"assistentes_tecnicos?id=eq.{ast_id}", {"email": email})
        return ast_id
    record = {"nome": nome}
    if email:
        record["email"] = email
    result = _post("assistentes_tecnicos", record)
    return result[0]["id"] if result else None


def vincular_assistente_processo(processo_id, assistente_id, parte="reclamada"):
    """Vincula assistente técnico ao processo."""
    existing = _get(f"processo_assistentes?processo_id=eq.{processo_id}&assistente_id=eq.{assistente_id}&limit=1")
    if existing:
        return existing[0]
    return _post("processo_assistentes", {
        "processo_id": processo_id,
        "assistente_id": assistente_id,
        "parte": parte,
    })


# ============================================================
# TRT PROFILES — Perfis de extração por região
# ============================================================

def get_trt_profile(trt_code):
    """Carrega o perfil de extração de um TRT."""
    data = _get(f"trt_profiles?trt_code=eq.{trt_code}&limit=1")
    if data:
        profile = data[0].get("profile", {})
        if isinstance(profile, str):
            profile = json.loads(profile)
        return {**data[0], "profile": profile}
    return None


def upsert_trt_profile(trt_code, profile, confidence=None, samples=None, corrections=None):
    """Cria ou atualiza perfil de extração de um TRT."""
    existing = get_trt_profile(trt_code)
    record = {
        "trt_code": trt_code,
        "profile": json.dumps(profile, ensure_ascii=False),
    }
    if confidence is not None:
        record["confidence"] = confidence
    if samples is not None:
        record["samples_analyzed"] = samples
    if corrections is not None:
        record["corrections_applied"] = corrections

    if existing:
        return _patch(f"trt_profiles?trt_code=eq.{trt_code}", record)
    else:
        return _post("trt_profiles", record)


def save_extraction_correction(numero_processo, trt_code, campo,
                                valor_extraido, valor_corrigido,
                                pattern_gerado=None):
    """Registra uma correção de extração para aprendizado."""
    record = {
        "numero_processo": numero_processo,
        "trt_code": trt_code,
        "campo": campo,
        "valor_extraido": valor_extraido,
        "valor_corrigido": valor_corrigido,
    }
    if pattern_gerado:
        record["pattern_gerado"] = pattern_gerado
    return _post("extraction_corrections", record)


def get_corrections(trt_code=None, campo=None, applied=None, limit=100):
    """Busca correções de extração com filtros opcionais."""
    path = "extraction_corrections?order=created_at.desc"
    if trt_code:
        path += f"&trt_code=eq.{trt_code}"
    if campo:
        path += f"&campo=eq.{campo}"
    if applied is not None:
        path += f"&applied_to_profile=eq.{str(applied).lower()}"
    path += f"&limit={limit}"
    return _get(path)


def mark_correction_applied(correction_id):
    """Marca uma correção como aplicada ao profile."""
    return _patch(f"extraction_corrections?id=eq.{correction_id}",
                  {"applied_to_profile": True})


# ============================================================
# HONORARIOS
# ============================================================

def get_honorario(processo_id):
    """Busca honorario por processo_id."""
    data = _get(f"honorarios?processo_id=eq.{processo_id}")
    return data[0] if data else None


def upsert_honorario(processo_id, valor_arbitrado=None, pagador=None,
                     data_sentenca=None, resultado_pericia=None,
                     data_previsao_pagamento=None, data_pagamento=None,
                     status=None, observacoes=None):
    """Cria ou atualiza honorario de um processo."""
    record = {"processo_id": processo_id}
    for campo, valor in [
        ("valor_arbitrado", valor_arbitrado),
        ("pagador", pagador),
        ("data_sentenca", data_sentenca),
        ("resultado_pericia", resultado_pericia),
        ("data_previsao_pagamento", data_previsao_pagamento),
        ("data_pagamento", data_pagamento),
        ("status", status),
        ("observacoes", observacoes),
    ]:
        if valor is not None:
            record[campo] = valor
    return _upsert("honorarios", record)


def registrar_pagamento(processo_id, data_pagamento):
    """Registra pagamento e arquiva o processo automaticamente."""
    existing = get_honorario(processo_id)
    if existing:
        _patch(
            f"honorarios?id=eq.{existing['id']}",
            {"data_pagamento": data_pagamento, "status": "pago"}
        )
    _patch(
        f"processos?id=eq.{processo_id}",
        {"status": "Arquivado"}
    )
    return True


# ============================================================
# ESCLARECIMENTOS
# ============================================================

def get_esclarecimentos(processo_id, status=None):
    """Lista esclarecimentos de um processo."""
    query = f"esclarecimentos?processo_id=eq.{processo_id}&order=created_at"
    if status:
        query += f"&status=eq.{status}"
    return _get(query)


def inserir_esclarecimento(processo_id, parte, pergunta, doc_id=None):
    """Insere um esclarecimento (pergunta) pendente."""
    return _post("esclarecimentos", {
        "processo_id": processo_id,
        "parte": parte,
        "pergunta": pergunta,
        "doc_id": doc_id,
        "status": "pendente",
    })


def atualizar_resposta(esclarecimento_id, resposta_sugerida=None, resposta_final=None):
    """Atualiza resposta de um esclarecimento."""
    data = {}
    if resposta_sugerida is not None:
        data["resposta_sugerida"] = resposta_sugerida
    if resposta_final is not None:
        data["resposta_final"] = resposta_final
        data["status"] = "respondido"
    return _patch(f"esclarecimentos?id=eq.{esclarecimento_id}", data)


# ============================================================
# LAUDOS (extensao)
# ============================================================

def atualizar_laudo(processo_id, arquivo_path=None, arquivo_tipo=None,
                    resumo_estruturado=None, chunks_indexados=None):
    """Atualiza dados do laudo de um processo."""
    data = {}
    if arquivo_path is not None:
        data["arquivo_path"] = arquivo_path
    if arquivo_tipo is not None:
        data["arquivo_tipo"] = arquivo_tipo
    if resumo_estruturado is not None:
        data["resumo_estruturado"] = resumo_estruturado
    if chunks_indexados is not None:
        data["chunks_indexados"] = chunks_indexados
    if data:
        return _patch(f"laudos?processo_id=eq.{processo_id}", data)
    return []


# ============================================================
# APRENDIZADO CONTINUO
# ============================================================

def get_examples_for_campo(campo, trt_code=None, limit=3):
    """Busca few-shot examples para um campo (correcoes validadas como example).

    Returns:
        list of dicts: [{valor_extraido, valor_corrigido, numero_processo}]
    """
    path = (f"extraction_corrections?campo=eq.{campo}"
            f"&usado_como_example=eq.true"
            f"&order=created_at.desc&limit={limit}")
    if trt_code:
        path += f"&trt_code=eq.{trt_code}"
    return _get(path)


def mark_as_example(correction_id):
    """Marca uma correcao como few-shot example para o LLM."""
    return _patch(f"extraction_corrections?id=eq.{correction_id}",
                  {"usado_como_example": True})


def get_all_corrections_for_processo(numero_processo):
    """Busca todas as correcoes ja registradas para um processo."""
    return _get(f"extraction_corrections?numero_processo=eq.{numero_processo}")
