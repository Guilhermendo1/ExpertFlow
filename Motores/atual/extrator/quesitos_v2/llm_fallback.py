"""LLM fallback (Haiku) para classificação quando regex/signer falham.

Custo: ~$0.0002 por chamada. Só roda em blocos `unmatched`.
Requer ANTHROPIC_API_KEY no env.
"""
import json
import os
from typing import Optional


def classify_block_llm(opener_text: str, block_header: str) -> Optional[tuple[str, float]]:
    """Pergunta ao Haiku qual é a parte do bloco. Retorna (parte, confidence) ou None.

    Só usar quando classifier regex retornou '' (unmatched).
    """
    if not os.environ.get('ANTHROPIC_API_KEY'):
        return None
    try:
        import anthropic
    except ImportError:
        return None

    client = anthropic.Anthropic()
    prompt = f"""Você é um perito trabalhista. Identifique a PARTE que apresentou este bloco de quesitos periciais.

OPENER DA PETIÇÃO (últimos 1500 chars antes do header):
{opener_text[-1500:]}

HEADER DO BLOCO:
{block_header}

Responda APENAS com JSON válido no formato:
{{"party": "reclamante|reclamada|juizo", "confidence": 0.0-1.0}}

Não escreva nada além do JSON."""

    try:
        resp = client.messages.create(
            model='claude-haiku-4-5',
            max_tokens=100,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = resp.content[0].text.strip()
        # extract JSON
        start = text.find('{')
        end = text.rfind('}')
        if start < 0 or end < 0:
            return None
        data = json.loads(text[start:end + 1])
        party = data.get('party', '').lower()
        confidence = float(data.get('confidence', 0.0))
        if party in ('reclamante', 'reclamada', 'juizo') and confidence >= 0.7:
            return (party, confidence)
    except Exception:
        return None
    return None
