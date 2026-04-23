"""Parse do sumário PJe (tabela de documentos no fim do PDF).

Formato típico (pdftotext -layout):
    <id_8hex>   <DD/MM/YYYY HH:MM>   <descricao>                  <tipo>

A descrição pode quebrar em múltiplas linhas; o tipo é a coluna mais à direita.
"""
import re
from datetime import date, datetime
from typing import Optional

from .models import PJeDocument


_SUMARIO_LINE = re.compile(
    r'^\s*([0-9a-f]{7,8})\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}:\d{2})\s+(.+)$'
)

# Tipos que são variações de "quesitos"
_QUESITO_TYPE_MARKERS = ('quesito',)

# Tipos que são VARIAÇÕES de réplica/impugnação (NÃO são quesitos mesmo se desc diz "quesitos")
_EXCLUDED_TYPE_MARKERS = ('réplica', 'replica', 'impugna')

# Tipos válidos de laudo pericial do processo atual
_LAUDO_CANONICAL_TYPES = {'laudo pericial', 'apresentação de laudo pericial', 'laudo'}


def parse_sumario(full_text: str) -> list[PJeDocument]:
    """Extrai a lista de documentos do sumário PJe na ordem cronológica."""
    if not full_text:
        return []

    docs: list[PJeDocument] = []
    lines = full_text.splitlines()
    i = 0
    while i < len(lines):
        m = _SUMARIO_LINE.match(lines[i])
        if not m:
            i += 1
            continue

        doc_id = m.group(1)
        dt_str = m.group(2)
        rest = m.group(4).strip()
        descricao, tipo = _split_descricao_tipo(rest)

        # Continuation lines (multi-linha do mesmo documento)
        j = i + 1
        while j < len(lines):
            next_line = lines[j]
            if not next_line.strip():
                j += 1
                continue
            if _SUMARIO_LINE.match(next_line):
                break
            if next_line.startswith(' '):
                cont_desc, cont_tipo = _split_descricao_tipo(next_line.strip())
                if cont_tipo and cont_tipo != cont_desc:
                    descricao = f'{descricao} {cont_desc}'.strip()
                    tipo = f'{tipo} {cont_tipo}'.strip()
                else:
                    descricao = f'{descricao} {next_line.strip()}'.strip()
                j += 1
            else:
                break

        try:
            juntada = datetime.strptime(dt_str, '%d/%m/%Y').date()
        except ValueError:
            juntada = None

        docs.append(PJeDocument(
            id=doc_id,
            tipo=tipo,
            descricao=descricao,
            juntada_date=juntada,
        ))
        i = j

    return docs


def _split_descricao_tipo(rest: str) -> tuple[str, str]:
    """Separa 'descricao    tipo' usando 2+ espaços como delimitador."""
    parts = re.split(r'\s{2,}', rest)
    if len(parts) >= 2:
        return ' '.join(parts[:-1]).strip(), parts[-1].strip()
    return rest, rest


def is_quesito_doc_type(doc: PJeDocument) -> bool:
    """Heurística de tipo: este doc pode conter quesitos?

    Exclui explicitamente tipos réplica/impugnação mesmo que descricao
    mencione "quesitos" (conteúdo principal é outro).
    """
    tipo_lower = doc.tipo.lower()
    desc_lower = doc.descricao.lower()

    if any(exc in tipo_lower for exc in _EXCLUDED_TYPE_MARKERS):
        return False

    if any(marker in tipo_lower for marker in _QUESITO_TYPE_MARKERS):
        return True
    if any(marker in desc_lower for marker in _QUESITO_TYPE_MARKERS):
        return True
    return False


def find_laudo_date(docs: list[PJeDocument]) -> Optional[date]:
    """Data do PRIMEIRO laudo pericial do PROCESSO ATUAL.

    Importante: só conta se o TIPO é canônico de laudo. Não confunde com
    'Prova Emprestada - Laudo pericial paradigma' (laudo de outro processo).
    """
    for d in sorted(docs, key=lambda x: x.juntada_date or date.max):
        tipo_lower = d.tipo.lower()
        if tipo_lower in _LAUDO_CANONICAL_TYPES:
            return d.juntada_date
        if 'laudo' in tipo_lower and 'pericial' in tipo_lower and 'prova' not in tipo_lower:
            return d.juntada_date
    return None
