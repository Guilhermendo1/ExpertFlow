"""SmartFlow — Roteirizador.

Módulo de planejamento de rotas de perícias (1 dia = 1 rota).

Submódulos:
  - modelo:        CRUD de rotas e paradas
  - elegibilidade: listagem de processos elegíveis (fase='agendamento')
  - ordenacao:     agrupar por cidade + auto-empilhar horários
  - confirmacao:   confirmar rota (insere pericias, dispara fase=pericia)
  - cli:           CLI mínima de debug

Spec: Motores/atual/docs/specs/2026-04-29-roteirizador-design.md
"""

from rota.modelo import (
    criar_rota,
    get_rota,
    get_rota_detalhada,
    listar_rotas,
    adicionar_parada,
    remover_parada,
    reordenar_paradas,
)
from rota.elegibilidade import listar_elegiveis
from rota.ordenacao import agrupar_por_cidade, auto_empilhar_horarios
from rota.confirmacao import confirmar_rota

__all__ = [
    "criar_rota",
    "get_rota",
    "get_rota_detalhada",
    "listar_rotas",
    "adicionar_parada",
    "remover_parada",
    "reordenar_paradas",
    "listar_elegiveis",
    "agrupar_por_cidade",
    "auto_empilhar_horarios",
    "confirmar_rota",
]
