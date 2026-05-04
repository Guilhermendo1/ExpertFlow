"""Validação e deduplicação do pipeline de extração.

Módulo isolado (zero deps do pipeline) que contém:
  - Validação de CNPJ: formato + dígito verificador
  - Busca de CNPJs em texto com contexto
  - Validação semântica do resultado final (alertas de qualidade)
  - Deduplicação de resultados por número do processo
  - Detecção de TXTs duplicados por hash (head+tail+size)

Extraído de extract_final.py no Tier 5 da 4ª auditoria.
Pode ser importado por CLI, testes e hooks sem pegar todo o pipeline.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime

log = logging.getLogger('smartflow.extractor')


# ─── CNPJ ───────────────────────────────────────────────────────────────────

def validate_cnpj_format(cnpj_raw: str) -> str:
    """Valida formato de CNPJ e retorna formatado XX.XXX.XXX/XXXX-XX, ou '' se inválido.

    Rejeita 13 dígitos (provável erro de OCR) e qualquer entrada com != 14 dígitos
    após remoção de não-números.
    """
    digits = re.sub(r'\D', '', cnpj_raw)
    if len(digits) == 13:
        return ''  # Reject 13-digit CNPJs — likely OCR error
    if len(digits) != 14:
        return ''
    return f'{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:14]}'


def validate_cnpj_checksum(cnpj_str: str) -> bool:
    """Valida CNPJ por dígito verificador (módulo 11 com pesos 5..2 e 6..2).

    Vazio ou tipo inesperado retorna True (não valida) — para não bloquear
    campos opcionais.
    """
    if not cnpj_str:
        return True
    if not isinstance(cnpj_str, str):
        return True
    digits = re.sub(r'[^\d]', '', cnpj_str)
    if len(digits) != 14:
        return False
    if digits == digits[0] * 14:
        return False

    def _calc(d: str, weights: list[int]) -> int:
        s = sum(int(d[i]) * w for i, w in enumerate(weights))
        r = s % 11
        return 0 if r < 2 else 11 - r

    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return _calc(digits, w1) == int(digits[12]) and _calc(digits, w2) == int(digits[13])


_CNPJ_PATTERN = re.compile(
    r'CNPJ(?:/MF)?\s*(?:(?:sob|de)\s+(?:o\s+)?)?(?:n[ºo°]?\s*\.?\s*)?[:\s]*'
    r'(\d{2}[.\s]?\d{3}[.\s]?\d{3}[/\\]\d{3,4}[-]?\d{2})',
    re.IGNORECASE
)


def find_all_cnpjs_in_text(text: str) -> list[dict]:
    """Encontra todos os CNPJs num texto e retorna com 300 chars de contexto.

    Returns:
        Lista de dicts: [{'cnpj': 'XX.XXX.XXX/XXXX-XX', 'context': str, 'pos': int}, ...]
    """
    matches = []
    for m in _CNPJ_PATTERN.finditer(text):
        cnpj_fmt = validate_cnpj_format(m.group(1))
        if not cnpj_fmt:
            continue
        start = max(0, m.start() - 300)
        context = text[start:m.start()]
        matches.append({'cnpj': cnpj_fmt, 'context': context, 'pos': m.start()})
    return matches


# ─── Validação semântica do resultado final ─────────────────────────────────

def validate_result(result: dict) -> list[str]:
    """Valida dados extraídos e adiciona alertas de qualidade.

    Checa:
      1. CNPJ inválido (dígito verificador)
      2. Data de admissão > demissão
      3. Cargo = nome do reclamante (OCR confundiu)
      4. Número do processo incompleto
      5. Data de autuação no futuro
      6. Vara com OCR suspeito ('ej', 'd o', etc no meio)
      7. Cargo genérico ou muito longo (>80 chars)
      8. Pedido inclui agente mas campo de agentes vazio (incoerência)
      9. Endereço para perícia muito curto (<15 chars)

    Side-effect: se há alertas, adiciona result['alertas_validacao'] = alertas.

    Returns:
        Lista de strings de alerta (vazio = tudo ok).
    """
    alertas: list[str] = []

    # 1. CNPJ inválido
    cnpj = result.get('CNPJ Reclamada', '')
    if cnpj and isinstance(cnpj, str) and not validate_cnpj_checksum(cnpj):
        alertas.append(f'CNPJ inválido: {cnpj}')

    # 2. Data de admissão > demissão
    adm = result.get('Data de Admissão', '')
    dem = result.get('Data de Demissão', '')
    if adm and dem:
        try:
            d_adm = datetime.strptime(adm, '%d/%m/%Y')
            d_dem = datetime.strptime(dem, '%d/%m/%Y')
            if d_adm > d_dem:
                alertas.append(f'Admissão ({adm}) posterior à demissão ({dem})')
        except ValueError:
            pass

    # 3. Cargo = nome do reclamante (OCR confundiu)
    cargo = (result.get('Cargo') or '').lower()
    reclamante = (result.get('Reclamante') or '').lower()
    if cargo and reclamante and (cargo in reclamante or reclamante in cargo):
        alertas.append(f'Cargo parece ser nome do reclamante: {cargo}')

    # 4. Número do processo incompleto
    numero = result.get('Número do Processo', '')
    if numero and len(numero) < 20:
        alertas.append(f'Número incompleto: {numero}')

    # 5. Data de autuação no futuro
    aut = result.get('Data de Autuação', '')
    if aut:
        try:
            d_aut = datetime.strptime(aut, '%d/%m/%Y')
            if d_aut.year > 2027:
                alertas.append(f'Data de autuação no futuro: {aut}')
        except ValueError:
            pass

    # 6. Vara com OCR suspeito (palavras espúrias no meio do nome)
    vara = result.get('Vara') or ''
    if re.search(r'\b(ej|do d|d o)\b', vara, re.IGNORECASE):
        alertas.append(f'Vara com OCR suspeito: {vara!r}')

    # 7. Cargo muito longo ou genérico (provável extração errada)
    cargo_raw = (result.get('Cargo') or '').strip()
    if cargo_raw:
        if len(cargo_raw) > 80:
            alertas.append(f'Cargo muito longo ({len(cargo_raw)} chars): {cargo_raw[:50]!r}')
        elif cargo_raw.lower() in {'reclamante', 'autora', 'autor', 'empregado', 'empregada'}:
            alertas.append(f'Cargo genérico (não é função real): {cargo_raw!r}')

    # 8. Incoerência pedido vs agentes
    pedido = (result.get('Pedido (Ata de Audiência)') or '').lower()
    insal = result.get('Insalubridade')
    peric = result.get('Periculosidade')
    insal_empty = not insal or (isinstance(insal, list) and not insal) or not str(insal).strip()
    peric_empty = not peric or (isinstance(peric, list) and not peric) or not str(peric).strip()
    if 'insalubridade' in pedido and insal_empty:
        alertas.append('Pedido inclui Insalubridade mas agentes não foram detectados')
    if 'periculosidade' in pedido and peric_empty:
        alertas.append('Pedido inclui Periculosidade mas agentes não foram detectados')

    # 9. Endereço de perícia muito curto (provavelmente incompleto)
    endereco = (result.get('Endereço para Perícia') or '').strip()
    if endereco and len(endereco) < 15:
        alertas.append(f'Endereço para perícia muito curto: {endereco!r}')

    if alertas:
        result['alertas_validacao'] = alertas

    return alertas


# ─── Deduplicação ───────────────────────────────────────────────────────────

def deduplicate_results(results: list[dict]) -> list[dict]:
    """Remove duplicatas por Número do Processo (normalizado sem sufixo -N).

    Estratégia: quando dois resultados têm o mesmo número base, manter o que
    tem menos campos faltando (extração de maior qualidade).
    """
    by_numero: dict[str, dict] = {}
    for r in results:
        num = r.get('Número do Processo', '')
        if not num:
            continue
        num_base = re.sub(r'-\d+$', '', num)
        if num_base in by_numero:
            existing = by_numero[num_base]
            faltando_existing = len(existing.get('campos_faltando', []))
            faltando_new = len(r.get('campos_faltando', []))
            if faltando_new < faltando_existing:
                by_numero[num_base] = r
        else:
            by_numero[num_base] = r
    return list(by_numero.values())


def detect_duplicate_txts(txt_dir: str, names: list[str]) -> list[str]:
    """Detecta TXTs com conteúdo idêntico e retorna lista filtrada (sem duplicatas).

    Usa hash MD5 sobre primeiros + últimos 64KB do arquivo (rápido mas confiável
    para processos que têm preâmbulo e cabeçalho distintos quando diferentes).

    Estratégia de escolha quando há duplicata:
      1. Preferir nome canônico (sem sufixo -N)
      2. Se ambos têm sufixo, manter o menor índice
      3. Se ambos sem sufixo, manter alfabeticamente primeiro

    Args:
        txt_dir: diretório dos TXTs
        names: lista de nomes base (sem .txt)

    Returns:
        Lista de nomes sem duplicatas (conteúdo único).
    """
    hash_to_names: dict[str, list[str]] = {}
    for name in names:
        path = os.path.join(txt_dir, f'{name}.txt')
        try:
            with open(path, 'rb') as f:
                head = f.read(65536)
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size > 131072:
                    f.seek(-65536, os.SEEK_END)
                    tail = f.read()
                else:
                    tail = b''
            h = hashlib.md5(head + tail + str(size).encode()).hexdigest()
        except OSError as e:
            log.warning('Falha ao hash %s: %s', name, e)
            continue
        hash_to_names.setdefault(h, []).append(name)

    def _score(name: str) -> tuple:
        """Menor score vence. Sem sufixo > com sufixo, sufixo menor > maior."""
        m = re.search(r'-(\d+)$', name)
        if m:
            return (1, int(m.group(1)), name)
        return (0, 0, name)

    to_keep: set[str] = set()
    duplicates_found: list[tuple[str, list[str]]] = []
    for h, group in hash_to_names.items():
        if len(group) == 1:
            to_keep.add(group[0])
        else:
            chosen = min(group, key=_score)
            to_keep.add(chosen)
            discarded = [n for n in group if n != chosen]
            duplicates_found.append((chosen, discarded))

    if duplicates_found:
        log.warning('⚠ Detectadas %d duplicata(s) de conteúdo em %s:',
                    len(duplicates_found), txt_dir)
        for chosen, discarded in duplicates_found:
            log.warning('  Mantendo: %s', chosen)
            for d in discarded:
                log.warning('  Ignorando (conteúdo idêntico): %s', d)

    return sorted(to_keep)
