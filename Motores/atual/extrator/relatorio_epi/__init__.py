"""Relatório Pericial de EPIs — módulo apartado.

Gera DOCX + JSON respondendo às 3 perguntas centrais do perito:
  1. O empregado recebeu o EPI?  → seção 4 (entregas)
  2. O EPI é o correto?           → seção 5 (cobertura por agente)
  3. Houve gap de entrega?        → seção 5 (intervalos descobertos)

Princípio: apresenta fatos, perito decide classificação técnica.

Uso programático:
    from extrator.relatorio_epi import gerar
    result = gerar('1001424-29.2025.5.02.0511')

CLI:
    python3 -m extrator.relatorio_epi <NUMERO> [--output docx,json]
"""
from .gerar_relatorio import gerar

__all__ = ['gerar']
