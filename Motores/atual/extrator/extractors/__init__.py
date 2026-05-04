"""SmartFlow — Extractors modulares.

Cada módulo extrai um tipo de dado do texto completo do processo PJe:

    from extrator.extractors.capa import extract_cover
    from extrator.extractors.ata import extract_ata
    from extrator.extractors.contatos import extract_emails, extract_telefones_processo

Os helpers compartilhados (clean, normalize_date, fmt, etc.) estão em `_helpers.py`.
"""
