"""CRUD de perícias e acompanhantes."""
from __future__ import annotations

from ._http import _get, _post, _patch, _delete, _insert_batch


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
