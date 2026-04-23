"""Rules para filtrar noise (linhas que NÃO são quesitos)."""
import re


# Noise: trechos de petição, cabeçalho, assinatura, jurisprudência, refs legais
NOISE_RULES = re.compile(
    '|'.join([
        r'pede\s+(?:o\s+)?deferimento',
        r'termos\s+em\s+que',
        r'OAB[/\s]\w+\s+\d',
        r'AGRAVO\s+DE\s+INSTRUMENTO',
        r'RECURSO\s+DE\s+REVISTA',
        r'INDICA[ÇC][ÃA]O\s+DO\s+TRECHO',
        r'^Assinado\s+eletronicamente',
        r'^Documento\s+assinado\s+eletronicamente',
        r'^Fls\.?\s*:?\s*\d',
        r'^N[úu]mero\s+do\s+(?:processo|documento)',
        r'^https?://',
        r'^EXCELENT[IÍ]SSIM[OA]',
    ]),
    re.IGNORECASE,
)

# Items do corpo do laudo (respostas do perito, não quesitos originais)
ANSWERED_RULES = re.compile(
    r'Resposta:\s*(?:Favor\s+verificar|Sim[\s,\.]|N[ãa]o[\s,\.]|Conforme|De\s+acordo|Vide|Item\s+\d)'
    r'|deste\s+Laudo\s+T[ée]cnico',
    re.IGNORECASE,
)


def is_noise(text: str) -> bool:
    """Verifica se um texto é noise (não-quesito)."""
    if not text or len(text) < 10:
        return True
    if NOISE_RULES.search(text):
        return True
    if ANSWERED_RULES.search(text):
        return True
    return False
