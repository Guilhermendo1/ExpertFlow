from __future__ import annotations

import re


def extract_email_reclamante(peticao_text='', full_text=''):
    """Extrai email do reclamante da petição inicial.

    Busca padrões como:
      - "endereço eletrônico: email@dominio.com"
      - "e-mail: email@dominio.com" (próximo ao nome do reclamante)
      - "E-mail do reclamante: email@dominio.com"
    """
    for src in [peticao_text, full_text]:
        if not src:
            continue
        # Padrão 1a: "endereço eletrônico: email" (petição, sem intermediário)
        m = re.search(
            r'endere[çc]o\s+eletr[ôo]nico\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE)
        if m:
            return m.group(1).strip()
        # Padrão 1b: "endereço eletrônico da reclamante, e-mail: email"
        m = re.search(
            r'endere[çc]o\s+eletr[ôo]nico[^.]{0,60}?:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()
        # Padrão 2: "e-mail do reclamante: email"
        m = re.search(
            r'e-?\s*mail\s+d[oa]\s+reclamante\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src[:20000], re.IGNORECASE)
        if m:
            return m.group(1).strip()
        # Padrão 3: "E-mail do reclamante:" na ATA (texto completo)
        m = re.search(
            r'e-?\s*mail\s+d[oa]\s+reclamante\s*:\s*([\w.+-]+@[\w.-]+\.\w{2,})',
            src, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ''


def extract_telefones_processo(peticao_text='', full_text=''):
    """Extrai telefones de partes e advogados mencionados na petição/ATA.

    Returns:
        dict: {'tel_reclamada_1': '', 'tel_reclamada_2': '', 'tel_escritorio': ''}
    """
    r = {}
    for src in [peticao_text, full_text]:
        if not src:
            continue
        # TELEFONE DA 1ª RECLAMADA: (11) 3812-5511 / (11) 3814-7810
        for m in re.finditer(
                r'TELEFONE\s+D[OA]\s+(\d[ªº]?\s+)?RECLAMAD[AO]\s*:\s*'
                r'([\d()\s./-]+)',
                src[:30000], re.IGNORECASE):
            key = f'tel_reclamada_{m.group(1).strip() if m.group(1) else "1"}'
            r[key] = m.group(2).strip()
        # TELEFONE DO ESCRITÓRIO: (11) 4747-2929
        m = re.search(
            r'TELEFONE\s+D[OA]\s+ESCRIT[ÓO]RIO\s*:\s*([\d()\s./-]+)',
            src[:30000], re.IGNORECASE)
        if m:
            r['tel_escritorio'] = m.group(1).strip()
        if r:
            break
    return r


def extract_emails(full_text, peticao='', ata='', intimacao='', assistentes=None):
    """Extrai emails relevantes para notificação (advogados, perito, assistente técnico).
    Exclui emails de sistema (automatico@trt, ajude4.0, naoresponder, etc.).

    Prioriza emails dos assistentes técnicos no início da lista (quando fornecidos
    via parâmetro `assistentes`), porque são os contatos mais relevantes para a
    comunicação do perito.

    Retorna emails únicos separados por '; '.
    """
    # Emails de sistema/ruído a descartar
    _NOISE = re.compile(
        r'automatico@trt|ajude\d|naoresponder|nao\.responder|nao_responder'
        r'|NAORESPONDER|assinaturadecontrato@|no.?reply|noreply'
        r'|notificac|certidao@|sigad@|pje@|protocolo@trt',
        re.IGNORECASE)

    # Emails dos assistentes técnicos — prioridade máxima
    assistente_emails = []
    if assistentes:
        for a in assistentes:
            em = (a.get('email') or '').strip()
            if em:
                assistente_emails.append(em)

    # Emails do texto por fonte (prioridade: intimação > ATA > petição > full)
    all_emails = list(assistente_emails)
    for src in [intimacao, ata, peticao, full_text]:
        if not src:
            continue
        found = re.findall(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', src)
        all_emails.extend(found)

    # Limpar artefatos do PJe: "email@dominio.BRTELEFONE" → "email@dominio.BR"
    # e "email@dominio.BRLocal" → "email@dominio.BR"
    cleaned_all = []
    for e in all_emails:
        # Remover sufixos grudados após TLD (.BR, .COM, etc.)
        e = re.sub(r'(\.[A-Za-z]{2,3})(TELEFONE|Local|ENDERE|Fls|MTB|DOU)\b.*', r'\1', e)
        cleaned_all.append(e)
    all_emails = cleaned_all

    # Deduplicar (case-insensitive), manter ordem de aparição, filtrar ruído
    seen = set()
    clean_emails = []
    for e in all_emails:
        key = e.lower()
        if key not in seen and not _NOISE.search(e):
            seen.add(key)
            clean_emails.append(e)

    return '; '.join(clean_emails[:15])  # cap 15 emails por processo
