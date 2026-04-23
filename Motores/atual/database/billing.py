#!/usr/bin/env python3
"""
SmartFlow/Peritus — Sistema de Wallet e Créditos.

Gerencia saldo de créditos, consumo por módulo e recargas.

Módulos e custos:
  - Pre-laudo:       8 créditos/processo
  - Análise EPI:     3 créditos/página
  - Esclarecimentos: 10 créditos/consulta

Uso:
  from database.billing import verificar_creditos, consumir_creditos, recarregar
"""

import sys
import logging
from pathlib import Path


try:
    from config import get_logger
    log = get_logger("billing")
except ImportError:
    log = logging.getLogger("smartflow.billing")

from database.supabase_client import _get, _post, _patch

# ============================================================
# PREÇOS (créditos por operação)
# ============================================================

PRECOS = {
    "pre_laudo":       8,    # por processo
    "epi_pagina":      3,    # por página de EPI
    "esclarecimentos": 10,   # por consulta (teto fixo)
}

# Limites do plano Free
FREE_EXTRACOES_MES = 3


# ============================================================
# WALLET
# ============================================================

def get_ou_criar_wallet(perito_id: str) -> dict:
    """Retorna wallet do perito. Cria se não existir."""
    wallets = _get(f"wallets?perito_id=eq.{perito_id}&limit=1")
    if wallets:
        return wallets[0]

    result = _post("wallets", [{"perito_id": perito_id, "saldo": 0, "plano": "free"}])
    return result[0] if result else {"id": None, "saldo": 0, "plano": "free"}


def get_saldo(perito_id: str) -> int:
    """Retorna saldo atual de créditos."""
    wallet = get_ou_criar_wallet(perito_id)
    return wallet.get("saldo", 0)


def get_plano(perito_id: str) -> str:
    """Retorna plano atual (free/pro)."""
    wallet = get_ou_criar_wallet(perito_id)
    return wallet.get("plano", "free")


# ============================================================
# VERIFICAÇÃO E CONSUMO
# ============================================================

class SaldoInsuficienteError(Exception):
    """Raised quando perito não tem créditos suficientes."""
    def __init__(self, necessario: int, disponivel: int, modulo: str):
        self.necessario = necessario
        self.disponivel = disponivel
        self.modulo = modulo
        super().__init__(
            f"Créditos insuficientes para {modulo}: "
            f"necessário {necessario}, disponível {disponivel}"
        )


class PlanoNaoPermiteError(Exception):
    """Raised quando operação não está disponível no plano Free."""
    pass


def verificar_creditos(perito_id: str, modulo: str, quantidade: int = 1) -> dict:
    """Verifica se perito tem créditos suficientes.

    Args:
        perito_id: UUID do perito
        modulo: "pre_laudo", "epi_pagina", "esclarecimentos"
        quantidade: multiplicador (ex: 5 páginas de EPI = quantidade=5)

    Returns:
        dict com saldo, custo, suficiente, plano
    """
    wallet = get_ou_criar_wallet(perito_id)
    plano = wallet.get("plano", "free")

    if plano == "free":
        raise PlanoNaoPermiteError(
            f"Módulo {modulo} requer plano Pro + créditos. "
            f"Plano atual: Free."
        )

    custo = PRECOS.get(modulo, 0) * quantidade
    saldo = wallet.get("saldo", 0)

    return {
        "saldo": saldo,
        "custo": custo,
        "suficiente": saldo >= custo,
        "plano": plano,
        "wallet_id": wallet.get("id"),
    }


def consumir_creditos(perito_id: str, modulo: str, quantidade: int = 1,
                      numero_processo: str = None, descricao: str = None) -> dict:
    """Consome créditos da wallet do perito.

    Args:
        perito_id: UUID do perito
        modulo: "pre_laudo", "epi_pagina", "esclarecimentos"
        quantidade: multiplicador
        numero_processo: processo associado (opcional)
        descricao: descrição da operação

    Returns:
        dict com saldo_anterior, custo, saldo_posterior

    Raises:
        SaldoInsuficienteError: se não tem créditos
        PlanoNaoPermiteError: se é plano Free
    """
    check = verificar_creditos(perito_id, modulo, quantidade)
    if not check["suficiente"]:
        raise SaldoInsuficienteError(check["custo"], check["saldo"], modulo)

    wallet_id = check["wallet_id"]
    custo = check["custo"]
    saldo_anterior = check["saldo"]
    saldo_posterior = saldo_anterior - custo

    # Atualizar saldo
    _patch(f"wallets?id=eq.{wallet_id}", {
        "saldo": saldo_posterior,
        "total_creditos_consumidos": (
            _get(f"wallets?id=eq.{wallet_id}&select=total_creditos_consumidos")[0]
            .get("total_creditos_consumidos", 0) + custo
        ),
    })

    # Registrar transação
    _post("wallet_transacoes", [{
        "wallet_id": wallet_id,
        "tipo": "consumo",
        "creditos": -custo,
        "saldo_anterior": saldo_anterior,
        "saldo_posterior": saldo_posterior,
        "modulo": modulo,
        "numero_processo": numero_processo,
        "descricao": descricao or f"{modulo} x{quantidade}",
    }])

    log.info("Consumo: %s x%d = %d créditos (saldo: %d → %d)",
             modulo, quantidade, custo, saldo_anterior, saldo_posterior)

    return {
        "saldo_anterior": saldo_anterior,
        "custo": custo,
        "saldo_posterior": saldo_posterior,
    }


# ============================================================
# RECARGA
# ============================================================

def recarregar(perito_id: str, creditos: int, valor_pago_brl: float = 0,
               pacote: str = None) -> dict:
    """Adiciona créditos à wallet do perito.

    Args:
        perito_id: UUID do perito
        creditos: quantidade de créditos a adicionar
        valor_pago_brl: valor pago em reais
        pacote: nome do pacote (starter/popular/profissional/volume)

    Returns:
        dict com saldo_anterior, creditos_adicionados, saldo_posterior
    """
    wallet = get_ou_criar_wallet(perito_id)
    wallet_id = wallet["id"]
    saldo_anterior = wallet.get("saldo", 0)
    saldo_posterior = saldo_anterior + creditos

    _patch(f"wallets?id=eq.{wallet_id}", {
        "saldo": saldo_posterior,
        "total_creditos_comprados": wallet.get("total_creditos_comprados", 0) + creditos,
    })

    _post("wallet_transacoes", [{
        "wallet_id": wallet_id,
        "tipo": "recarga",
        "creditos": creditos,
        "saldo_anterior": saldo_anterior,
        "saldo_posterior": saldo_posterior,
        "descricao": f"Recarga {pacote or 'avulsa'}: {creditos} créditos (R$ {valor_pago_brl:.2f})",
    }])

    log.info("Recarga: +%d créditos (pacote=%s, R$%.2f) → saldo: %d",
             creditos, pacote, valor_pago_brl, saldo_posterior)

    return {
        "saldo_anterior": saldo_anterior,
        "creditos_adicionados": creditos,
        "saldo_posterior": saldo_posterior,
    }


def ativar_pro(perito_id: str) -> dict:
    """Ativa plano Pro para o perito."""
    wallet = get_ou_criar_wallet(perito_id)
    _patch(f"wallets?id=eq.{wallet['id']}", {"plano": "pro"})
    log.info("Plano Pro ativado para perito %s", perito_id[:8])
    return {"plano": "pro", "saldo": wallet.get("saldo", 0)}


# ============================================================
# CONSULTAS
# ============================================================

def historico_transacoes(perito_id: str, limit: int = 50) -> list:
    """Retorna histórico de transações do perito."""
    wallet = get_ou_criar_wallet(perito_id)
    return _get(
        f"wallet_transacoes?wallet_id=eq.{wallet['id']}"
        f"&order=created_at.desc&limit={limit}"
    ) or []


def resumo_consumo(perito_id: str) -> dict:
    """Resumo de consumo por módulo."""
    wallet = get_ou_criar_wallet(perito_id)
    transacoes = _get(
        f"wallet_transacoes?wallet_id=eq.{wallet['id']}"
        f"&tipo=eq.consumo&select=modulo,creditos"
    ) or []

    por_modulo = {}
    for t in transacoes:
        mod = t.get("modulo", "outros")
        por_modulo[mod] = por_modulo.get(mod, 0) + abs(t.get("creditos", 0))

    return {
        "saldo_atual": wallet.get("saldo", 0),
        "plano": wallet.get("plano", "free"),
        "total_comprado": wallet.get("total_creditos_comprados", 0),
        "total_consumido": wallet.get("total_creditos_consumidos", 0),
        "por_modulo": por_modulo,
    }
