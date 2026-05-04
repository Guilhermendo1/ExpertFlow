"""CLI mínima do Roteirizador — para debug e operações manuais.

Uso:
    python3 -m rota.cli criar <perito_id> <YYYY-MM-DD>
    python3 -m rota.cli listar <perito_id> [--status draft|confirmada|...]
    python3 -m rota.cli mostrar <rota_id>
    python3 -m rota.cli confirmar <rota_id>
    python3 -m rota.cli elegiveis <perito_id> [--cidade NOME] [--urgente]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from rota.modelo import (
    criar_rota, get_rota_detalhada, listar_rotas,
)
from rota.confirmacao import confirmar_rota
from rota.elegibilidade import listar_elegiveis


def cmd_criar(args):
    data = date.fromisoformat(args.data)
    rota_id = criar_rota(perito_id=args.perito_id, data=data)
    print(json.dumps({"rota_id": rota_id, "data": args.data}, indent=2))


def cmd_listar(args):
    rotas = listar_rotas(perito_id=args.perito_id, status=args.status)
    print(json.dumps(rotas, indent=2, default=str))


def cmd_mostrar(args):
    rota = get_rota_detalhada(args.rota_id)
    if not rota:
        print(f"Rota {args.rota_id} não encontrada", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(rota, indent=2, default=str))


def cmd_confirmar(args):
    result = confirmar_rota(args.rota_id)
    print(json.dumps(result, indent=2))


def cmd_elegiveis(args):
    elegiveis = listar_elegiveis(
        perito_id=args.perito_id,
        cidade=args.cidade,
        urgencia="urgente" if args.urgente else None,
    )
    print(json.dumps(elegiveis, indent=2, default=str))


def main():
    parser = argparse.ArgumentParser(prog="rota.cli", description="Roteirizador CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_criar = sub.add_parser("criar", help="Cria rota nova")
    p_criar.add_argument("perito_id")
    p_criar.add_argument("data", help="YYYY-MM-DD")
    p_criar.set_defaults(func=cmd_criar)

    p_listar = sub.add_parser("listar", help="Lista rotas do perito")
    p_listar.add_argument("perito_id")
    p_listar.add_argument("--status", default=None)
    p_listar.set_defaults(func=cmd_listar)

    p_mostrar = sub.add_parser("mostrar", help="Mostra rota detalhada")
    p_mostrar.add_argument("rota_id")
    p_mostrar.set_defaults(func=cmd_mostrar)

    p_confirmar = sub.add_parser("confirmar", help="Confirma rota (insere pericias)")
    p_confirmar.add_argument("rota_id")
    p_confirmar.set_defaults(func=cmd_confirmar)

    p_eleg = sub.add_parser("elegiveis", help="Lista processos elegíveis")
    p_eleg.add_argument("perito_id")
    p_eleg.add_argument("--cidade", default=None)
    p_eleg.add_argument("--urgente", action="store_true")
    p_eleg.set_defaults(func=cmd_elegiveis)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
