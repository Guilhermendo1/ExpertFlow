"""Serializa relatório de EPI para JSON."""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path


def _default(obj):
    """JSON encoder para date/datetime."""
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if hasattr(obj, '__dict__'):
        return obj.__dict__
    raise TypeError(f'Não serializável: {type(obj)}')


def write_json(relatorio: dict, output_path: Path) -> Path:
    """Grava relatório em JSON formatado."""
    output_path.write_text(
        json.dumps(relatorio, indent=2, ensure_ascii=False, default=_default),
        encoding='utf-8',
    )
    return output_path
