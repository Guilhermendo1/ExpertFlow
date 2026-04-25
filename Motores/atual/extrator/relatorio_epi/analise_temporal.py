"""Análise temporal de cobertura de EPI ao longo do contrato.

Princípio: o sistema NÃO decide se há gap. Apenas calcula e APRESENTA os
fatos:
  - Período total exposto (admissão → demissão ou hoje)
  - Datas das entregas registradas
  - Período aparentemente coberto (entrega + validade prática)
  - Período aparentemente descoberto (intervalos sem EPI válido)

O perito vê os números e CLASSIFICA o status (ATENDE / PARCIAL / NÃO ATENDE
/ INSUFICIENTE / VERIFICAR — default).

Funções principais:
  - analisar_cobertura_agente(...)
  - intervalos_descobertos(...)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional


@dataclass
class Periodo:
    """Intervalo [inicio, fim]. Imutável."""
    inicio: date
    fim: date

    @property
    def dias(self) -> int:
        return max(0, (self.fim - self.inicio).days)

    def __str__(self) -> str:
        return f"{self.inicio.strftime('%d/%m/%Y')} → {self.fim.strftime('%d/%m/%Y')} ({self.dias} dias)"

    def overlap(self, other: 'Periodo') -> Optional['Periodo']:
        """Retorna interseção com outro período, ou None se disjuntos."""
        ini = max(self.inicio, other.inicio)
        fim = min(self.fim, other.fim)
        if ini > fim:
            return None
        return Periodo(ini, fim)


@dataclass
class EntregaCobertura:
    """Uma entrega de EPI e o período que ela cobre (entrega → entrega + validade)."""
    data_entrega: date
    descricao: str
    ca: str
    quantidade: int
    validade_dias: int
    periodo_coberto: Periodo

    def __str__(self) -> str:
        return (f"{self.data_entrega.strftime('%d/%m/%Y')} — "
                f"{self.descricao} (CA {self.ca}) — qtd {self.quantidade} — "
                f"cobre até {self.periodo_coberto.fim.strftime('%d/%m/%Y')}")


@dataclass
class CoberturaAgente:
    """Resultado da análise de cobertura para um agente específico."""
    agente: str
    nr: str
    tipo: str  # 'insalubridade' ou 'periculosidade'
    periodo_exposto: Periodo
    epis_requeridos: list[dict] = field(default_factory=list)
    entregas_relevantes: list[EntregaCobertura] = field(default_factory=list)
    intervalos_descobertos: list[Periodo] = field(default_factory=list)
    dias_total_descobertos: int = 0
    dias_total_cobertos: int = 0
    pct_cobertura: float = 0.0
    observacoes: list[str] = field(default_factory=list)


def parse_date(s) -> Optional[date]:
    """Converte string de data em diferentes formatos para date.

    Aceita:
        '15/03/2024', '15-03-2024', '2024-03-15', '2024-03-15T14:30:00'
        date object (passa direto)
    """
    if not s:
        return None
    if isinstance(s, date):
        return s
    if isinstance(s, datetime):
        return s.date()
    s = str(s).strip()
    for fmt in ['%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d', '%Y-%m-%dT%H:%M:%S']:
        try:
            return datetime.strptime(s[:10] if 'T' not in s else s, fmt).date()
        except ValueError:
            continue
    return None


def calcular_periodo_exposto(
    data_admissao,
    data_demissao=None,
    contrato_vigente: bool = False,
    hoje: Optional[date] = None,
) -> Optional[Periodo]:
    """Calcula período de exposição.

    Se contrato vigente: usa hoje como fim.
    Se demissão: usa data_demissao.
    Se nenhum: retorna None.
    """
    adm = parse_date(data_admissao)
    if not adm:
        return None
    if contrato_vigente:
        fim = hoje or date.today()
    else:
        fim = parse_date(data_demissao)
        if not fim:
            return None
    if fim < adm:
        return None
    return Periodo(adm, fim)


def filtrar_entregas_para_requirement(
    entregas: list[dict],
    requirement: dict,
) -> list[dict]:
    """Retorna apenas as entregas que atendem a um requirement específico.

    Match via palavras_chave_descricao do requirement.
    """
    from .correlacao_epi import match_entrega_to_requirement
    return [
        e for e in entregas
        if match_entrega_to_requirement(e.get('descricao', '') or '', requirement)
    ]


def construir_coberturas(
    entregas_filtradas: list[dict],
    validade_dias: int,
) -> list[EntregaCobertura]:
    """Para cada entrega, calcula período coberto = data_entrega + validade.

    Args:
        entregas_filtradas: entregas que atendem o requirement
        validade_dias: validade prática conservadora (do JSON)

    Returns:
        Lista ordenada por data de entrega.
    """
    coberturas = []
    for e in entregas_filtradas:
        d = parse_date(e.get('data_entrega'))
        if not d:
            continue
        try:
            qtd = int(e.get('quantidade', 1) or 1)
        except (ValueError, TypeError):
            qtd = 1
        # Cobertura = data_entrega + (validade_dias * quantidade)
        # Ex: 3 protetores descartáveis × 1 dia = 3 dias cobertos
        # Cap em 730 dias (2 anos) para evitar absurdos com qtd alta
        dias_cobertos = min(validade_dias * max(qtd, 1), 730)
        fim = d + timedelta(days=dias_cobertos)
        coberturas.append(EntregaCobertura(
            data_entrega=d,
            descricao=e.get('descricao', '') or '',
            ca=str(e.get('ca') or ''),
            quantidade=qtd,
            validade_dias=validade_dias,
            periodo_coberto=Periodo(d, fim),
        ))
    coberturas.sort(key=lambda c: c.data_entrega)
    return coberturas


def calcular_intervalos_descobertos(
    periodo_exposto: Periodo,
    coberturas: list[EntregaCobertura],
) -> list[Periodo]:
    """Calcula intervalos do período exposto que NÃO estão cobertos por nenhuma entrega.

    Algoritmo:
      1. Une todos os períodos cobertos (merge de overlapping)
      2. Subtrai do período exposto

    Returns:
        Lista de Periodo descobertos, ordenados.
    """
    if not coberturas:
        return [periodo_exposto]

    # Coletar e clipar coberturas dentro do período exposto
    cobertos_clipped = []
    for c in coberturas:
        clipped = c.periodo_coberto.overlap(periodo_exposto)
        if clipped:
            cobertos_clipped.append(clipped)

    if not cobertos_clipped:
        return [periodo_exposto]

    # Merge intervalos cobertos sobrepostos
    cobertos_clipped.sort(key=lambda p: p.inicio)
    merged = [cobertos_clipped[0]]
    for p in cobertos_clipped[1:]:
        last = merged[-1]
        if p.inicio <= last.fim + timedelta(days=1):
            # Sobreposição ou adjacência
            merged[-1] = Periodo(last.inicio, max(last.fim, p.fim))
        else:
            merged.append(p)

    # Subtrair do período exposto
    descobertos = []
    cursor = periodo_exposto.inicio
    for c in merged:
        if cursor < c.inicio:
            descobertos.append(Periodo(cursor, c.inicio - timedelta(days=1)))
        cursor = max(cursor, c.fim + timedelta(days=1))
    if cursor <= periodo_exposto.fim:
        descobertos.append(Periodo(cursor, periodo_exposto.fim))

    return descobertos


def analisar_cobertura_agente(
    agente_text: str,
    entregas: list[dict],
    periodo_exposto: Periodo,
) -> Optional[CoberturaAgente]:
    """Análise completa de cobertura de EPI para um agente.

    Args:
        agente_text: nome do agente (ex: 'Ruído')
        entregas: lista de dicts (do epi_entregas) com {data_entrega,
                  descricao, ca, quantidade, ...}
        periodo_exposto: Periodo de exposição (admissão → fim)

    Returns:
        CoberturaAgente com análise completa, ou None se agente não está
        na matriz (não correlacionado).
    """
    from .correlacao_epi import get_epi_requirements
    req = get_epi_requirements(agente_text)
    if not req:
        return None

    cobertura = CoberturaAgente(
        agente=req['agente'],
        nr=req['nr'],
        tipo=req['tipo'],
        periodo_exposto=periodo_exposto,
        epis_requeridos=req['epis_requeridos'],
    )

    # Para cada EPI requerido pelo agente, analisa cobertura
    # Agrupamos todos os intervalos descobertos por agente (não por EPI individual)
    # mas mantemos detalhe de quais EPIs faltaram em cada período via observacoes.
    todos_intervalos_descobertos = []

    for epi_req in req['epis_requeridos']:
        entregas_match = filtrar_entregas_para_requirement(entregas, epi_req)
        validade = epi_req.get('validade_default_dias', 180)
        coberturas = construir_coberturas(entregas_match, validade)
        cobertura.entregas_relevantes.extend(coberturas)

        descobertos = calcular_intervalos_descobertos(periodo_exposto, coberturas)
        if not entregas_match:
            cobertura.observacoes.append(
                f"Sem registro de entrega de '{epi_req['tipo']}' "
                f"(requerido pela {req['nr']})"
            )
        else:
            # Detalhe sobre intervalos descobertos deste EPI específico
            dias_descobertos = sum(p.dias for p in descobertos)
            if dias_descobertos > 0:
                cobertura.observacoes.append(
                    f"'{epi_req['tipo']}' tem {dias_descobertos} dias sem registro "
                    f"válido (validade prática: {validade} dias)"
                )
        todos_intervalos_descobertos.extend(descobertos)

    # Se há múltiplos EPIs, o agente está descoberto SEMPRE QUE QUALQUER UM deles
    # falte. União dos intervalos descobertos.
    cobertura.intervalos_descobertos = _merge_periodos(todos_intervalos_descobertos)
    cobertura.dias_total_descobertos = sum(p.dias for p in cobertura.intervalos_descobertos)
    cobertura.dias_total_cobertos = max(
        0, periodo_exposto.dias - cobertura.dias_total_descobertos
    )
    if periodo_exposto.dias > 0:
        cobertura.pct_cobertura = round(
            cobertura.dias_total_cobertos / periodo_exposto.dias * 100, 1
        )

    return cobertura


def _merge_periodos(periodos: list[Periodo]) -> list[Periodo]:
    """Une períodos sobrepostos (utility)."""
    if not periodos:
        return []
    sorted_p = sorted(periodos, key=lambda p: p.inicio)
    merged = [sorted_p[0]]
    for p in sorted_p[1:]:
        last = merged[-1]
        if p.inicio <= last.fim + timedelta(days=1):
            merged[-1] = Periodo(last.inicio, max(last.fim, p.fim))
        else:
            merged.append(p)
    return merged


# ─── Smoke test ──────────────────────────────────────────────────────────────

if __name__ == '__main__':
    from datetime import date as _date

    # Caso real: Processo 1001424-29 (Wellington)
    # Admissão: 06/11/2022 (presumida)
    # Vigente em 2026
    # Agente: Ruído
    # Entrega: 06/11/2023 — Protetor Auricular CA 36817 qtd 1
    periodo = Periodo(_date(2022, 11, 6), _date(2026, 4, 25))
    entregas = [
        {'data_entrega': '2023-11-06', 'descricao': 'Protetor Auricular',
         'ca': '36817', 'quantidade': 1},
    ]
    cob = analisar_cobertura_agente('Ruído', entregas, periodo)
    if cob:
        print(f"Agente: {cob.agente} ({cob.nr})")
        print(f"Período exposto: {cob.periodo_exposto}")
        print(f"Entregas relevantes: {len(cob.entregas_relevantes)}")
        for e in cob.entregas_relevantes:
            print(f"  - {e}")
        print(f"\nIntervalos descobertos: {len(cob.intervalos_descobertos)}")
        for p in cob.intervalos_descobertos:
            print(f"  ⚠ {p}")
        print(f"\nDias cobertos:    {cob.dias_total_cobertos}")
        print(f"Dias descobertos: {cob.dias_total_descobertos}")
        print(f"% cobertura:      {cob.pct_cobertura}%")
        print(f"\nObservações:")
        for obs in cob.observacoes:
            print(f"  • {obs}")
