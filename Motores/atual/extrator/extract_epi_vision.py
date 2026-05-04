#!/usr/bin/env python3
"""
Extração de EPIs via Claude Vision — Módulo independente.

Lê fichas manuscritas de entrega de EPI (escaneadas nos PDFs) usando
a API de visão do Claude. Grava resultados no Supabase (epi_entregas + epi_catalogo).

Uso standalone:
  python3 extract_epi_vision.py --test Processo_1001424-29.2025.5.02.0511

Uso via pipeline (chamado pelo extract_final.py):
  from extract_epi_vision import extract_epis
  result = extract_epis(pdf_path, full_text)
"""

import os
import re
import sys
import json
import base64
import logging
from io import BytesIO
from pathlib import Path

# ============================================================
# CONFIG (centralizado)
# ============================================================


try:
    from config import ANTHROPIC_API_KEY, MODEL_VISION, get_logger
    log = get_logger("epi_vision")
except ImportError:
    _BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
    _env_path = _BASE_DIR / ".env"
    _env_vars = {}
    if _env_path.exists():
        for line in _env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                _env_vars[k.strip()] = v.strip()
    ANTHROPIC_API_KEY = _env_vars.get("ANTHROPIC_API_KEY", os.environ.get("ANTHROPIC_API_KEY", ""))
    MODEL_VISION = "claude-opus-4-20250514"
    log = logging.getLogger("smartflow.epi_vision")

# Diretório de dados (relativo ao extrator)
_EXTRATOR_DIR = Path(__file__).resolve().parent
_PDF_DIR = _EXTRATOR_DIR / "Dados" / "pdf"


# ============================================================
# FUNÇÃO 1: Identificar páginas de EPI no PDF
# ============================================================

def find_epi_pages(full_text: str) -> list[int]:
    """Identifica páginas que contêm fichas de entrega de EPI.

    Usa form-feeds (\\x0c) do pdftotext para contar páginas.

    Estratégia em 3 níveis:
      1. SUMÁRIO: buscar "Ficha de EPI" / "Entrega de EPI" na tabela de conteúdos
      2. Cabeçalho impresso: "DESCRIÇÃO DO EPI" + "PROTEÇÃO INDIVIDUAL" na mesma página
      3. Fallback: "FICHA DE CONTROLE E ENTREGA" genérico (menos preciso)

    Returns:
        Lista de números de página (1-indexed).
    """
    pages = full_text.split('\x0c')
    epi_pages = []

    # Nível 1: Buscar no SUMÁRIO doc_ids de fichas de EPI, depois mapear para páginas
    tail = '\x0c'.join(pages[-6:]) if len(pages) >= 6 else full_text
    _RE_SUMARIO_EPI = re.compile(
        r'Ficha\s+de\s+EPI'
        r'|Entrega\s+de\s+EPI'
        r'|Ficha\s+de\s+(?:Entrega|Fornecimento).*(?:EPI|Prote)'
        r'|EPI\s*[-–]\s*Ficha'
        r'|Prote[çc][ãa]o\s+Individual',
        re.IGNORECASE,
    )
    # Formato PJe do SUMÁRIO: "ID  DATA  DESCRIÇÃO"
    epi_doc_ids = []
    for m in re.finditer(r'([a-f0-9]{7})\s+\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}\s+(.+)', tail):
        desc = m.group(2).strip()
        if _RE_SUMARIO_EPI.search(desc):
            epi_doc_ids.append(m.group(1))

    # Mapear doc_ids → páginas (buscar assinatura eletrônica com o ID)
    if epi_doc_ids:
        sumario_pages = []
        for doc_id in epi_doc_ids:
            for i, page in enumerate(pages):
                if doc_id in page:
                    page_num = i + 1
                    if page_num not in sumario_pages and page_num < len(pages) - 5:
                        sumario_pages.append(page_num)
                        break  # primeira ocorrência é a página do documento
        if sumario_pages:
            return sorted(set(sumario_pages))

    # Nível 2: Páginas com "DESCRIÇÃO DO EPI" + "PROTEÇÃO INDIVIDUAL" (ficha real)
    for i, page in enumerate(pages):
        if re.search(r'DESCRI[ÇC][ÃA]O\s+DO\s+EPI', page, re.IGNORECASE) and \
           re.search(r'PROTE[ÇC][ÃA]O\s+INDIVIDUAL', page, re.IGNORECASE):
            epi_pages.append(i + 1)

    if epi_pages:
        return epi_pages

    # Nível 3: Fallback — "FICHA DE CONTROLE E ENTREGA" com tabela
    _RE_FICHA = re.compile(
        r'FICHA\s+DE\s+CONTROLE\s+E\s+ENTREGA'
        r'|FICHA\s+DE\s+(?:ENTREGA|FORNECIMENTO)\s+DE\s+EPI',
        re.IGNORECASE,
    )
    for i, page in enumerate(pages):
        if _RE_FICHA.search(page) and re.search(r'C\.?\s*A\.?|ASSINATURA', page, re.IGNORECASE):
            epi_pages.append(i + 1)

    return epi_pages


# ============================================================
# FUNÇÃO 2: Converter páginas do PDF em imagens
# ============================================================

def pdf_pages_to_images(pdf_path: str, pages: list[int], dpi: int = 200):
    """Converte páginas específicas do PDF em imagens PIL (generator).

    Yield uma imagem por vez para evitar OOM com muitas páginas.

    Args:
        pdf_path: Caminho para o arquivo PDF.
        pages: Lista de páginas (1-indexed).
        dpi: Resolução das imagens.

    Yields:
        Imagens PIL uma por vez.
    """
    from pdf2image import convert_from_path

    for page_num in pages:
        imgs = convert_from_path(
            pdf_path,
            first_page=page_num,
            last_page=page_num,
            dpi=dpi,
            fmt='jpeg',
        )
        for img in imgs:
            yield img


# ============================================================
# FUNÇÃO 3: Extrair EPIs de uma imagem via Claude Vision
# ============================================================

_VISION_PROMPT = """Analise esta imagem de uma Ficha de Controle e Entrega de EPI (Equipamento de Proteção Individual).

Extraia TODOS os dados em formato JSON com a seguinte estrutura:
{
    "funcionario": "nome completo do funcionário",
    "funcao": "função/cargo",
    "secao": "seção/departamento",
    "epis": [
        {
            "descricao": "nome do EPI (ex: Calçado de Segurança)",
            "quantidade": 1,
            "unidade": "Par ou Peça ou unidade",
            "data": "DD/MM/AAAA",
            "ca": "número do C.A. (Certificado de Aprovação)",
            "assinatura": true
        }
    ]
}

Regras:
- Leia cuidadosamente a caligrafia manuscrita.
- Se não conseguir ler um campo, use null.
- "ca" deve conter APENAS números (sem texto extra).
- "data" no formato DD/MM/AAAA (4 dígitos no ano: 23→2023, 24→2024, 25→2025).
- "assinatura" é true se há uma assinatura/rubrica na linha, false se vazio.
- Ignore linhas completamente vazias da tabela.
- Retorne APENAS o JSON, sem texto adicional."""


def extract_epis_from_image(image, api_key: str = '') -> dict:
    """Extrai dados de EPI de uma imagem via Claude Vision.

    Args:
        image: Imagem PIL.
        api_key: Chave da API Anthropic.

    Returns:
        Dict com funcionario, funcao, secao, epis[].
    """
    api_key = api_key or ANTHROPIC_API_KEY
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY não configurada")

    # Converter imagem PIL → base64 JPEG
    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=85)
    img_b64 = base64.standard_b64encode(buffer.getvalue()).decode('utf-8')

    # Chamar Claude Vision com retry
    import anthropic
    try:
        from utils_llm import call_with_retry, safe_parse_json
    except ImportError:
        from utils_llm import call_with_retry, safe_parse_json

    client = anthropic.Anthropic(api_key=api_key)

    def _do_vision():
        return client.messages.create(
            model=MODEL_VISION,
            max_tokens=2000,
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": img_b64,
                        },
                    },
                    {
                        "type": "text",
                        "text": _VISION_PROMPT,
                    },
                ],
            }],
        )

    response = call_with_retry(_do_vision, max_retries=3, base_delay=2.0)

    raw = response.content[0].text.strip()
    tokens_in = response.usage.input_tokens
    tokens_out = response.usage.output_tokens
    log.info("EPI-Vision: %d tokens in, %d tokens out", tokens_in, tokens_out)

    return safe_parse_json(raw, fallback={})


# ============================================================
# FUNÇÃO 4: Orquestrador principal
# ============================================================

def extract_epis(pdf_path: str, full_text: str, id_map: dict = None) -> dict:
    """Extrai EPIs de fichas manuscritas do PDF.

    Args:
        pdf_path: Caminho para o PDF.
        full_text: Texto completo do processo (pdftotext).
        id_map: Mapa de IDs do SUMÁRIO (opcional, não usado por enquanto).

    Returns:
        Dict com epis[], funcionario, funcao, secao, total_epis.
    """
    # 1. Identificar páginas de EPI
    epi_pages = find_epi_pages(full_text)
    if not epi_pages:
        return {}

    print(f"    [EPI] {len(epi_pages)} página(s) de EPI encontrada(s): {epi_pages}")

    # Limitar a no máximo 5 páginas (custo)
    if len(epi_pages) > 5:
        epi_pages = epi_pages[:5]
        print(f"    [EPI] Limitado a 5 páginas")

    # 2. Converter páginas em imagens
    try:
        images = pdf_pages_to_images(pdf_path, epi_pages)
    except Exception as e:
        print(f"    [EPI] ERRO ao converter páginas: {e}")
        return {}

    if not images:
        return {}

    # 3. Extrair dados de cada imagem
    all_epis = []
    funcionario = ''
    funcao = ''
    secao = ''

    for i, img in enumerate(images):
        try:
            data = extract_epis_from_image(img)
            if not data:
                continue

            # Capturar dados do cabeçalho (primeira página)
            if not funcionario and data.get('funcionario'):
                funcionario = data['funcionario']
            if not funcao and data.get('funcao'):
                funcao = data['funcao']
            if not secao and data.get('secao'):
                secao = data['secao']

            # Acumular EPIs
            for epi in data.get('epis', []):
                # Normalizar CA: remover espaços, pontos
                if epi.get('ca'):
                    epi['ca'] = re.sub(r'[\s.]', '', str(epi['ca']))
                all_epis.append(epi)

        except Exception as e:
            print(f"    [EPI] ERRO na página {epi_pages[i]}: {e}")
            continue

    if not all_epis:
        return {}

    result = {
        'epis': all_epis,
        'funcionario': funcionario,
        'funcao': funcao,
        'secao': secao,
        'total_epis': len(all_epis),
    }

    print(f"    [EPI] {len(all_epis)} EPI(s) extraído(s)")
    return result


# ============================================================
# FUNÇÃO 5: Gravar no Supabase
# ============================================================

def save_epis_to_supabase(numero_processo: str, epis_data: dict, processo_id: str = None):
    """Grava EPIs extraídos nas tabelas epi_entregas e epi_catalogo.

    Args:
        numero_processo: Número do processo (ex: "1001424-29.2025.5.02.0511").
        epis_data: Dict retornado por extract_epis().
        processo_id: UUID do processo no Supabase (preferido sobre numero_processo).
    """
    from database.supabase_client import _get, _post, _upsert, _delete

    if not epis_data or not epis_data.get('epis'):
        return

    # Resolver processo_id se não fornecido
    from urllib.parse import quote
    if not processo_id:
        procs = _get(f"processos?numero_processo=eq.{quote(numero_processo)}&select=id&limit=1")
        processo_id = procs[0]["id"] if procs else None

    # Verificar se já existem EPIs para este processo (usar FK quando possível)
    if processo_id:
        existing = _get(f"epi_entregas?processo_id=eq.{processo_id}&select=id")
    else:
        existing = _get(f"epi_entregas?numero_processo=eq.{quote(numero_processo)}&select=id")
    if existing:
        log.info("Processo já tem %d EPIs cadastrados, pulando", len(existing))
        return

    funcionario = epis_data.get('funcionario', '')
    funcao = epis_data.get('funcao', '')
    secao = epis_data.get('secao', '')

    registros = []
    cas_novos = []

    for epi in epis_data['epis']:
        data_entrega = None
        if epi.get('data'):
            m = re.match(r'(\d{2})/(\d{2})/(\d{4})', epi['data'])
            if m:
                data_entrega = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"

        registro = {
            'numero_processo': numero_processo,
            'descricao': epi.get('descricao', ''),
            'ca': epi.get('ca'),
            'data_entrega': data_entrega,
            'quantidade': epi.get('quantidade', 1),
            'unidade': epi.get('unidade'),
            'assinatura': epi.get('assinatura', False),
            'funcionario': funcionario,
            'funcao': funcao,
            'secao': secao,
        }
        if processo_id:
            registro['processo_id'] = processo_id
        registros.append(registro)

        # Coletar CAs para o catálogo
        if epi.get('ca') and epi.get('descricao'):
            cas_novos.append({
                'ca': epi['ca'],
                'descricao': epi['descricao'],
            })

    # Inserir entregas
    if registros:
        _post('epi_entregas', registros)
        print(f"    [EPI-DB] {len(registros)} entregas gravadas para {numero_processo}")

    # Upsert no catálogo (insere se CA não existe, ignora se já existe)
    for ca_info in cas_novos:
        try:
            _upsert('epi_catalogo', {
                'ca': ca_info['ca'],
                'descricao': ca_info['descricao'],
                'fonte': 'extracao',
            })
        except Exception:
            pass  # CA já existe no catálogo, ok

    if cas_novos:
        print(f"    [EPI-DB] {len(cas_novos)} CA(s) enviados ao catálogo")


# ============================================================
# MAIN (teste standalone)
# ============================================================

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("Uso: python3 extract_epi_vision.py [--test] <nome_processo>")
        print("  Ex: python3 extract_epi_vision.py --test Processo_1001424-29.2025.5.02.0511")
        sys.exit(1)

    test_mode = '--test' in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        print("ERRO: forneça o nome do processo")
        sys.exit(1)

    nome = args[0]
    if not nome.endswith('.pdf'):
        nome_pdf = nome + '.pdf'
    else:
        nome_pdf = nome
        nome = nome.replace('.pdf', '')

    pdf_path = _PDF_DIR / nome_pdf
    txt_path = _EXTRATOR_DIR / "Dados" / "txt" / (nome + '.txt')

    if not pdf_path.exists():
        print(f"ERRO: PDF não encontrado: {pdf_path}")
        sys.exit(1)

    if not txt_path.exists():
        print(f"ERRO: TXT não encontrado: {txt_path}")
        sys.exit(1)

    print(f"Processando: {nome}")
    print(f"  PDF: {pdf_path}")
    print(f"  TXT: {txt_path}")

    with open(txt_path, 'r') as f:
        full_text = f.read()

    result = extract_epis(str(pdf_path), full_text)

    if result:
        print(f"\n=== Resultado ===")
        print(f"Funcionário: {result.get('funcionario', '')}")
        print(f"Função: {result.get('funcao', '')}")
        print(f"Seção: {result.get('secao', '')}")
        print(f"Total EPIs: {result.get('total_epis', 0)}")
        print()
        for i, epi in enumerate(result.get('epis', []), 1):
            print(f"  {i}. {epi.get('descricao', '?')} | CA: {epi.get('ca', '?')} | "
                  f"Data: {epi.get('data', '?')} | Qtd: {epi.get('quantidade', '?')} | "
                  f"Assinatura: {'✅' if epi.get('assinatura') else '❌'}")

        # Salvar no Supabase se não é teste
        if not test_mode:
            numero = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', nome)
            if numero:
                save_epis_to_supabase(numero.group(1), result)
        else:
            print("\n(Modo teste: não gravou no Supabase)")
    else:
        print("\nNenhum EPI encontrado neste processo.")
