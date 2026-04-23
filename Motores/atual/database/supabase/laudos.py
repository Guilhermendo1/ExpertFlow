"""CRUD de laudos."""
from __future__ import annotations

from datetime import datetime

from ._http import _post, _patch, log


def registrar_laudo(processo_id, tipo, caminho_arquivo, data_geracao=None):
    """Registra um laudo gerado na tabela laudos."""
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
        log.warning("Erro no registro laudo (tentando campos mínimos): %s", e)
        record_min = {
            "processo_id": processo_id,
            "tipo": tipo,
            "status": "gerado",
        }
        try:
            result = _post("laudos", [record_min])
            return result[0] if result else None
        except Exception as e2:
            log.error("Registro laudo falhou: %s", e2)
            return None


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
