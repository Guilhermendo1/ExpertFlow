#!/usr/bin/env python3
"""
SmartFlow — Máquina de Fases do Processo (8 estados).

Define a fase corrente de um processo a partir do estado dos seus dados.
A fase é DERIVADA dos campos existentes e de tabelas satélites.

Estados (escopo de cada um):
  1. entrada            → captura inicial das informações do processo
  2. agendamento        → perito faz rota e envia emails (emails já capturados)
  3. pericia            → gera checklist + quesitos; perícia marcada ou em análise
  4. laudo              → PAY-PER-USE: gerador de pré-laudo/EPI em execução
  5. esclarecimentos    → PAY-PER-USE: módulo de esclarecimentos em execução
  6. aguardando_decisao → laudo entregue, esperando decisão/sentença
  7. pagamento          → sentença prolatada, aguardando recebimento
  8. arquivado          → pagamento confirmado

Princípio central: NÃO AVANÇAMOS FASE DE FORMA HEURÍSTICA.
Transições são disparadas APENAS por:
  - Hook explícito (pay-per-use laudo/esclarecimentos)
  - Inserção de dado canônico (upsert_honorario, registrar_laudo com status='gerado')
  - Ação manual do perito (confirmar-pagamento)
  - Captura inicial do extrator (eleva o processo do nada para pericia/agendamento)

Fontes de verdade (ordem de prioridade):
  8. honorarios.data_pagamento                        → arquivado
  7. honorarios.valor_arbitrado                       → pagamento
  5. fase_atual='esclarecimentos' (sticky)            → esclarecimentos
  6. laudos.status='gerado'                           → aguardando_decisao
     fase_atual='aguardando_decisao' (sticky)         → aguardando_decisao
  4. fase_atual='laudo' (sticky)                      → laudo
  3. pericias.data_pericia setada (futura OU passada) → pericia
     fase_atual='pericia' (sticky)                    → pericia
     processos.data_audiencia_instrucao (legado)      → pericia
  2. reclamante_nome + (cargo OU endereco)            → agendamento
  1. caso contrário                                   → entrada

IMPORTANTE: pericia.data_pericia no PASSADO não migra automaticamente para
aguardando_decisao. O perito precisa ENTREGAR O LAUDO (via hook registrar_laudo
ou registrar_laudo manual) para que derive para aguardando_decisao.
"""

from __future__ import annotations

from typing import Optional

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from config import get_logger
    log = get_logger("fases")
except ImportError:
    import logging
    log = logging.getLogger("smartflow.fases")


# ============================================================
# CONSTANTES
# ============================================================

FASES_VALIDAS = (
    'entrada',
    'agendamento',
    'pericia',
    'laudo',
    'esclarecimentos',
    'aguardando_decisao',
    'pagamento',
    'arquivado',
)

# Ordem das fases (para comparação de "avanço")
FASE_ORDEM = {f: i for i, f in enumerate(FASES_VALIDAS)}

# Labels amigáveis para UI
FASE_LABELS = {
    'entrada': 'Entrada',
    'agendamento': 'Agendamento',
    'pericia': 'Perícia',
    'laudo': 'Laudo',
    'esclarecimentos': 'Esclarecimentos',
    'aguardando_decisao': 'Aguard. Decisão',
    'pagamento': 'Pagamento',
    'arquivado': 'Arquivo',
}


# ============================================================
# DERIVAÇÃO
# ============================================================

def _is_truthy(value) -> bool:
    """True se o valor é não-vazio (string, número, data)."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, bool):
        return value
    return bool(value)


def _parse_iso_date(s) -> Optional['date']:
    """Converte string ISO (YYYY-MM-DD) em date. Retorna None se inválido."""
    from datetime import date, datetime
    if not s:
        return None
    if isinstance(s, date):
        return s
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def derive_fase(
    processo: dict,
    honorario: Optional[dict] = None,
    pericia: Optional[dict] = None,
    laudos: Optional[list] = None,
) -> str:
    """Deriva a fase corrente de um processo a partir dos seus dados.

    Args:
        processo: registro da tabela `processos`
        honorario: registro da tabela `honorarios` (se houver)
        pericia:   registro da tabela `pericias` (se houver)
        laudos:    lista de registros da tabela `laudos` desse processo

    Returns:
        Uma das 8 fases válidas (string).
    """
    if not processo:
        return 'entrada'

    honorario = honorario or {}
    pericia = pericia or {}
    laudos = laudos or []

    # ── 8. ARQUIVADO ──
    # SÓ considera arquivado quando há data_pagamento confirmada no honorário.
    # O campo legado processos.status='Arquivado' não é mais usado como fonte
    # de verdade (era setado manualmente sem garantia de pagamento real).
    status = (processo.get('status') or '').lower()
    if _is_truthy(honorario.get('data_pagamento')):
        return 'arquivado'

    # ── 7. PAGAMENTO ──
    # Sentença prolatada (honorário arbitrado) e ainda não pago
    if _is_truthy(honorario.get('valor_arbitrado')) or _is_truthy(honorario.get('data_sentenca')):
        return 'pagamento'

    # ── 5. ESCLARECIMENTOS ──
    # Marcador explícito — só respeitamos se já está set
    fase_atual = (processo.get('fase') or '').lower()
    if fase_atual == 'esclarecimentos':
        return 'esclarecimentos'

    # ── 6. AGUARDANDO_DECISAO ──
    # SÓ quando o laudo foi EXPLICITAMENTE entregue (registrado na tabela laudos
    # com status='gerado'). Não é sticky — precisa de evidência canônica.
    tem_laudo_gerado = any(
        (l.get('status') or '').lower() in ('gerado', 'entregue', 'enviado', 'pronto')
        for l in laudos
    )
    if tem_laudo_gerado:
        return 'aguardando_decisao'
    # Nota: NÃO avançamos por pericia.data_pericia<hoje. O perito move manualmente
    # via hook registrar_laudo quando entrega o laudo.

    # ── 4. LAUDO ──
    # Sticky: marcado pelo hook pay-per-use (gerar_pre_laudo_v7)
    if fase_atual == 'laudo':
        return 'laudo'

    # ── 3. PERÍCIA ──
    # Perícia marcada em pericias.data_pericia (futura OU passada, sem limite)
    # OU fase sticky, OU data_audiencia_instrucao (legado).
    # Fica aqui até o perito registrar o laudo explicitamente.
    dp = _parse_iso_date(pericia.get('data_pericia'))
    if dp:
        return 'pericia'
    if fase_atual == 'pericia':
        return 'pericia'
    if _is_truthy(processo.get('data_audiencia_instrucao')):
        return 'pericia'

    # ── 2. AGENDAMENTO ──
    # Dados básicos capturados (reclamante + cargo OU endereço)
    tem_basicos = (
        _is_truthy(processo.get('reclamante_nome'))
        and (
            _is_truthy(processo.get('cargo'))
            or _is_truthy(processo.get('endereco_pericia'))
        )
    )
    if tem_basicos:
        return 'agendamento'

    # ── 1. ENTRADA ──
    return 'entrada'


# ============================================================
# UPDATES NO SUPABASE
# ============================================================

def update_fase(processo_id: str, fase: str) -> bool:
    """Atualiza a fase de um processo no Supabase.

    Idempotente: só faz UPDATE se a fase mudou.
    """
    if fase not in FASES_VALIDAS:
        log.warning("Fase inválida ignorada: %s (válidas: %s)", fase, FASES_VALIDAS)
        return False

    try:
        from database.supabase_client import _get, _patch
    except ImportError:
        return False

    try:
        rows = _get(f"processos?id=eq.{processo_id}&select=fase")
        if not rows:
            return False
        atual = rows[0].get('fase')
        if atual == fase:
            return True  # já está correta
        _patch(f"processos?id=eq.{processo_id}", {"fase": fase})
        log.debug("Fase atualizada: %s → %s (id=%s)", atual or 'NULL', fase, processo_id[:8])
        return True
    except Exception as e:
        log.warning("Falha ao atualizar fase de %s: %s", processo_id, e)
        return False


def update_fase_for_numero(numero_processo: str) -> Optional[str]:
    """Recalcula e atualiza a fase de um processo dado seu número.

    Returns:
        A nova fase, ou None se falhou.
    """
    try:
        from database.supabase_client import _get
    except ImportError:
        return None

    import urllib.parse
    encoded = urllib.parse.quote(numero_processo, safe='')
    rows = _get(f"processos?numero_processo=eq.{encoded}&limit=1")
    if not rows:
        return None
    processo = rows[0]
    pid = processo['id']

    # Buscar satélites
    hons = _get(f"honorarios?processo_id=eq.{pid}&limit=1")
    honorario = hons[0] if hons else None

    pers = _get(f"pericias?processo_id=eq.{pid}&limit=1")
    pericia = pers[0] if pers else None

    laudos = _get(f"laudos?processo_id=eq.{pid}&select=status,tipo")

    fase = derive_fase(processo, honorario, pericia, laudos)
    update_fase(pid, fase)
    return fase


# ============================================================
# BACKFILL (rodar uma única vez após adicionar a coluna)
# ============================================================

def backfill_fases(verbose: bool = True) -> dict:
    """Recalcula a fase de TODOS os processos do Supabase.

    Returns:
        dict com contagens por fase.
    """
    from collections import Counter
    try:
        from database.supabase_client import _get, _patch
    except ImportError:
        return {}

    if verbose:
        print("Buscando todos os processos...")

    # Pega todos processos (paginado se necessário)
    all_processos: list[dict] = []
    page_size = 1000
    offset = 0
    while True:
        chunk = _get(
            f"processos?select=id,fase,status,reclamante_nome,cargo,"
            f"endereco_pericia,data_audiencia_instrucao,laudo_status"
            f"&limit={page_size}&offset={offset}"
        )
        if not chunk:
            break
        all_processos.extend(chunk)
        if len(chunk) < page_size:
            break
        offset += page_size

    if verbose:
        print(f"  → {len(all_processos)} processos encontrados")
        print("Buscando honorários, perícias e laudos...")

    # Index honorários por processo_id
    all_honorarios = _get(
        "honorarios?select=processo_id,valor_arbitrado,data_sentenca,data_pagamento&limit=10000"
    )
    hon_by_pid = {h['processo_id']: h for h in all_honorarios}

    # Index perícias por processo_id (satélite — fonte real de data_pericia)
    all_pericias = _get(
        "pericias?select=processo_id,data_pericia,data_vistoria&limit=10000"
    )
    per_by_pid = {p['processo_id']: p for p in all_pericias}

    # Index laudos por processo_id (múltiplos laudos possíveis)
    all_laudos = _get("laudos?select=processo_id,status,tipo&limit=10000")
    laudos_by_pid: dict = {}
    for l in all_laudos:
        laudos_by_pid.setdefault(l['processo_id'], []).append(l)

    if verbose:
        print(f"  → {len(all_honorarios)} honorários")
        print(f"  → {len(all_pericias)} perícias")
        print(f"  → {len(all_laudos)} laudos")
        print("Calculando fases...")

    contagens = Counter()
    mudancas = 0
    erros = 0

    for proc in all_processos:
        pid = proc['id']
        atual = proc.get('fase')
        honorario = hon_by_pid.get(pid)
        pericia = per_by_pid.get(pid)
        laudos = laudos_by_pid.get(pid, [])
        nova = derive_fase(proc, honorario, pericia, laudos)
        contagens[nova] += 1

        if atual != nova:
            try:
                _patch(f"processos?id=eq.{pid}", {"fase": nova})
                mudancas += 1
            except Exception as e:
                erros += 1
                if verbose and erros < 5:
                    print(f"  ERRO {pid[:8]}: {e}")

    if verbose:
        print()
        print(f"═══ BACKFILL CONCLUÍDO ═══")
        print(f"Total processos:    {len(all_processos)}")
        print(f"Mudanças aplicadas: {mudancas}")
        print(f"Erros:              {erros}")
        print()
        print("Distribuição final por fase:")
        for fase in FASES_VALIDAS:
            n = contagens[fase]
            label = FASE_LABELS[fase]
            bar = "█" * min(50, n // 10) if n > 0 else ""
            print(f"  {label:<20s} {n:>4d}  {bar}")

    return dict(contagens)


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import json

    if len(sys.argv) < 2:
        print("Uso:")
        print("  python3 fases.py backfill                  # Recalcula tudo")
        print("  python3 fases.py update <numero_processo>  # Atualiza um")
        print("  python3 fases.py derive <numero_processo>  # Calcula sem gravar")
        print("  python3 fases.py stats                     # Distribuição atual")
        sys.exit(0)

    cmd = sys.argv[1]

    if cmd == "backfill":
        backfill_fases(verbose=True)
    elif cmd == "update" and len(sys.argv) >= 3:
        fase = update_fase_for_numero(sys.argv[2])
        print(f"Fase: {fase}")
    elif cmd == "derive" and len(sys.argv) >= 3:
        from database.supabase_client import _get
        import urllib.parse
        encoded = urllib.parse.quote(sys.argv[2], safe='')
        rows = _get(f"processos?numero_processo=eq.{encoded}&limit=1")
        if not rows:
            print("Processo não encontrado")
            sys.exit(1)
        proc = rows[0]
        pid = proc['id']
        hons = _get(f"honorarios?processo_id=eq.{pid}&limit=1")
        honorario = hons[0] if hons else None
        pers = _get(f"pericias?processo_id=eq.{pid}&limit=1")
        pericia = pers[0] if pers else None
        laudos = _get(f"laudos?processo_id=eq.{pid}&select=status,tipo")
        fase = derive_fase(proc, honorario, pericia, laudos)
        print(json.dumps({
            "numero": sys.argv[2], "fase": fase, "label": FASE_LABELS[fase],
            "signals": {
                "status": proc.get('status'),
                "honorario_valor": honorario.get('valor_arbitrado') if honorario else None,
                "data_pericia": pericia.get('data_pericia') if pericia else None,
                "laudos_count": len(laudos),
                "laudo_gerado": any((l.get('status') or '').lower() == 'gerado' for l in laudos),
            },
        }, indent=2, default=str))
    elif cmd == "stats":
        from database.supabase_client import _get
        from collections import Counter
        rows = _get("processos?select=fase&limit=10000")
        c = Counter(r.get('fase') or 'NULL' for r in rows)
        print(f"Total: {sum(c.values())}")
        for fase in FASES_VALIDAS:
            n = c[fase]
            label = FASE_LABELS[fase]
            print(f"  {label:<20s} {n:>4d}")
        if c['NULL']:
            print(f"  {'(sem fase)':<20s} {c['NULL']:>4d}")
    else:
        print("Comando desconhecido")
        sys.exit(1)
