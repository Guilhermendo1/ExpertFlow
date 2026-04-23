"""CRUD de processos."""
from __future__ import annotations

import urllib.parse

from ._http import _get, _post, _patch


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

    # Filtrar campos válidos da tabela processos (schema v3)
    # [P] = Pipeline automático (extract_final → create_supabase)
    # [C] = Checklist (writeback_checklist)
    # [M] = Manual (perito/admin)
    VALID_COLS = {
        # --- Pipeline [P] ---
        "numero_processo", "numero_sequencial", "regiao_trt", "vara",
        "reclamante_nome", "valor_causa", "pedido", "endereco_pericia",
        "cargo", "cargo_2", "data_mudanca_cargo_2",
        "cargo_3", "data_mudanca_cargo_3",
        "data_admissao", "data_demissao", "data_autuacao", "prescricao",
        "data_audiencia_instrucao", "juiz", "cidade", "emails",
        "data_limite_entrega_laudo", "data_limite_esclarecimentos",
        "insalubridade", "periculosidade", "perito_responsavel", "tipo_pericia",
        "metadata",
        # Pipeline raros
        "cnae", "multi_perito", "peritos_no_processo",
        # Manual [M]
        "honorarios", "status_honorarios", "data_julgamento",
        "laudo_status", "observacoes",
    }

    clean = {k: v for k, v in dados.items() if k in VALID_COLS and v is not None and str(v).strip()}

    # Fields that should NOT be overwritten by pipeline re-extraction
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


def get_all_processos(fase=None, perito=None, limit=1000):
    """Lista processos com filtros opcionais.

    Args:
        fase: filtro por fase (entrada, agendamento, pericia, laudo, esclarecimentos,
              aguardando_decisao, pagamento, arquivado)
        perito: filtro por perito_responsavel
        limit: máximo de registros
    """
    params = f"select=*&limit={limit}&order=numero_sequencial.asc"
    if fase:
        params += f"&fase=eq.{urllib.parse.quote(fase)}"
    if perito:
        params += f"&perito_responsavel=eq.{urllib.parse.quote(perito)}"
    return _get(f"processos?{params}")
