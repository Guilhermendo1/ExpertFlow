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

# Exports preenchidos conforme submódulos forem criados.
__all__ = []
