#!/usr/bin/env python3
"""
Extrai dados da sentença judicial: valor de honorários, pagador e resultado.

Estratégia:
  1. Localizar seção DISPOSITIVO (ou equivalente) — âncora principal
  2. Normalizar quebras de linha dentro de valores ("R$3\\n000,00" → "R$3000,00")
  3. Aplicar patterns de extração priorizando o dispositivo
  4. Fallback: busca global se dispositivo não identificado
"""

from __future__ import annotations

import re
from datetime import datetime
from dateutil.relativedelta import relativedelta


# ============================================================
# NORMALIZAÇÃO DE TEXTO
# ============================================================

def _normalize_text(texto: str) -> str:
    """Normaliza texto da sentença para extração.

    - Remove quebras dentro de valores monetários (R$3\\n000,00 → R$3000,00)
    - Une hifens no fim de linha
    - Colapsa whitespace múltiplo (mantém newlines)
    """
    if not texto:
        return texto

    # Une valores monetários quebrados por newline/whitespace
    # "R$3\n000,00" → "R$3000,00"
    texto = re.sub(
        r'(R\$\s*\d+[\.,]?)\s*[\n\r]+\s*(\d)',
        r'\1\2',
        texto,
    )
    # "R$ 1\n000,00" (com espaço após R$)
    texto = re.sub(
        r'(R\$\s*\d+)[\n\r\s]+(\d{3}[,.]\d{2})',
        r'\1\2',
        texto,
    )

    # Hífen no fim de linha
    texto = re.sub(r'(\w)-\n\s*(\w)', r'\1\2', texto)

    return texto


# ============================================================
# LOCALIZAR DISPOSITIVO DA SENTENÇA
# ============================================================

_DISPOSITIVO_MARKERS = [
    r'III\s*[-–]\s*DISPOSITIVO',
    r'\bDISPOSITIVO\s*\n',
    r'Ante\s+o\s+(?:todo\s+)?exposto',
    r'Posto\s+isso',
    r'Isso\s+posto',
    r'Por\s+tais\s+raz[ãõoes]{1,3}',
]

_DISPOSITIVO_END_MARKERS = [
    r'Intimem-?se\s+as\s+partes',
    r'Ci[eê]ncia\s+(?:\w+\s+)?\s*\d',
    r'Publique-?se',
    r'Cumpra-?se',
    r'Registre-?se',
    r'Documento\s+assinado\s+eletronicamente',
    r'Assinado\s+eletronicamente',
]


def _find_dispositivo(texto: str) -> str | None:
    """Retorna apenas o texto da seção DISPOSITIVO (+ próximos ~3000 chars)."""
    if not texto:
        return None

    start = None
    for pat in _DISPOSITIVO_MARKERS:
        m = re.search(pat, texto, re.IGNORECASE)
        if m:
            start = m.start()
            break

    if start is None:
        return None

    # Limita a 5000 chars após o marcador (dispositivo raramente é maior)
    sub = texto[start:start + 5000]

    # Corta no primeiro end marker
    for pat in _DISPOSITIVO_END_MARKERS:
        m = re.search(pat, sub, re.IGNORECASE)
        if m:
            sub = sub[:m.start() + 50]
            break

    return sub


# ============================================================
# EXTRAÇÃO DE VALOR
# ============================================================

_VALOR_PATTERNS = [
    # "arbitro honorários periciais em R$ XXX,XX"
    r'arbitro\s+(?:os\s+)?honor[aá]rios\s+(?:periciais?\s+)?(?:em|no\s+valor\s+de|de)\s+R\$\s*([\d.]+,\d{2})',
    # "fixo os honorários periciais em R$ XXX,XX"
    r'fixo\s+(?:os\s+)?honor[aá]rios\s+(?:periciais?\s+)?(?:em|no\s+valor\s+de|de)\s+R\$\s*([\d.]+,\d{2})',
    # "honorários periciais arbitrados em R$ XXX,XX"
    r'honor[aá]rios\s+periciais?\s+arbitrad[oa]s?\s+(?:em|no\s+valor\s+de)\s+R\$\s*([\d.]+,\d{2})',
    # "honorários periciais ora fixados em R$ XXX,XX"
    r'honor[aá]rios\s+periciais?\s+(?:ora\s+)?fixad[oa]s?\s+em\s+R\$\s*([\d.]+,\d{2})',
    # "honorários periciais no valor de R$ XXX,XX"
    r'honor[aá]rios\s+periciais?\s+(?:em|no\s+valor\s+de|de)\s+R\$\s*([\d.]+,\d{2})',
    # "honorários periciais técnicos no valor de R$ XXX,XX"
    r'honor[aá]rios\s+periciais?\s+t[eé]cnicos?\s+(?:no\s+valor\s+de|em)\s+R\$\s*([\d.]+,\d{2})',
    # "honorários do perito em/de R$ XXX,XX"
    r'honor[aá]rios\s+(?:d[oa]\s+)?perito\s+(?:em|no\s+valor\s+de|de)\s+R\$\s*([\d.]+,\d{2})',
    # "R$ XXX,XX a título de honorários periciais"
    r'R\$\s*([\d.]+,\d{2})[\s,]*(?:a\s+t[ií]tulo\s+de\s+)?honor[aá]rios\s+periciais',
    # "R$ XXX,XX, a título de honorários do perito"
    r'R\$\s*([\d.]+,\d{2})[\s,]*(?:a\s+t[ií]tulo\s+de\s+)?honor[aá]rios\s+(?:d[oa]\s+)?perito',
]


def _extrair_valor(texto: str) -> float | None:
    """Extrai valor dos honorários periciais com múltiplos patterns."""
    for pat in _VALOR_PATTERNS:
        m = re.search(pat, texto, re.IGNORECASE)
        if m:
            valor_str = m.group(1).replace('.', '').replace(',', '.')
            try:
                return float(valor_str)
            except ValueError:
                continue
    return None


# ============================================================
# EXTRAÇÃO DE PAGADOR
# ============================================================

def _extrair_pagador(texto: str) -> str | None:
    """Identifica quem paga os honorários periciais.

    Ordem de precedência:
      1. Menção explícita a "União" (art. 790-B, justiça gratuita)
      2. "reclamada ... honorários periciais"
      3. "reclamante/autora ... honorários periciais"
      4. Acordo com liberação de depósito → reclamada (depósito em acordo)
    """
    texto_lower = texto.lower()

    # Acordo com liberação de depósito à perita → reclamada (depositou)
    if re.search(
        r'libere-?se\s+[àa]\s+perita?.{0,60}dep[oó]sito'
        r'|libere-?se\s+(?:o\s+)?dep[oó]sito\s+[àa]\s+perita?',
        texto_lower):
        return "reclamada"

    # RECLAMADA explícita — tem precedência sobre 790-B/União (caso
    # 1000666-93: "art. 790-B, fixo honorários em R$ X, a cargo da reclamada")
    # Nota: uso [^\n;]{0,120} (em vez de [^.]) porque R$1.000,00 contém ponto
    if re.search(
        r'honor[aá]rios\s+periciais?\s+(?:ser[aã]o\s+)?(?:a\s+)?(?:à\s+)?(?:cargo|de\s+responsabilidade)\s+d[ao]\s+reclamad'
        r'|honor[aá]rios\s+periciais?[^\n;]{0,120}a\s+cargo\s+d[ao]\s+reclamad'
        r'|honor[aá]rios\s+periciais?\s+(?:a\s+serem\s+)?(?:pagos?|suportados?|arcados?)\s+(?:pela\s+|por\s+)?reclamad'
        r'|condeno\s+a\s+reclamad[ao].{0,100}honor[aá]rios\s+pericia'
        r'|reclamad[ao].{0,30}sucumbente.{0,200}honor[aá]rios\s+pericia'
        r'|reclamad[ao].{0,30}respons[aá]vel\s+pelos?\s+honor[aá]rios\s+pericia'
        r'|reclamad[ao].{0,30}sucumbente.{0,60}(?:no\s+)?objeto\s+da\s+per[ií]cia',
        texto_lower):
        return "reclamada"

    # RECLAMANTE explícito
    if re.search(
        r'honor[aá]rios\s+periciais?\s+(?:ser[aã]o\s+)?(?:a\s+)?(?:à\s+)?cargo\s+d[ao]\s+(?:reclamante|autor)'
        r'|(?:reclamante|autor)\s*,?\s*sucumbente.{0,200}honor[aá]rios\s+pericia'
        r'|condeno\s+(?:a|o)\s+(?:reclamante|autor).{0,100}honor[aá]rios\s+pericia',
        texto_lower):
        return "reclamante"

    # União (art. 790-B CLT, beneficiário da justiça gratuita sem crédito)
    if re.search(
        r'honor[aá]rios.{0,100}(?:pela\s+)?uni[aã]o'
        r'|uni[aã]o.{0,100}honor[aá]rios\s+periciais'
        r'|art(?:igo)?\.?\s*790-?b.{0,100}honor'
        r'|honor.{0,100}art(?:igo)?\.?\s*790-?b'
        r'|benefici[aá]ri[oa]\s+d[ae]\s+justi[çc]a\s+gratuita.{0,200}honor',
        texto_lower):
        return "uniao"

    return None


# ============================================================
# EXTRAÇÃO DE RESULTADO
# ============================================================

def _extrair_resultado(texto: str) -> str | None:
    """Identifica o resultado da perícia (deferido/indeferido/parcial/acordo).

    APENAS olha o dispositivo — evita falsos positivos de citações
    e jurisprudência que aparecem no relatório/fundamentação.
    """
    # Detecta indicador de acordo para uso DEPOIS da verificação de perícia
    texto_lower_all = texto.lower()
    tem_acordo = bool(re.search(
        r'declaro\s+extinta\s+a\s+execu[çc][ãa]o.{0,100}(?:acordo|cumprimento)'
        r'|extin[çc][ãa]o.{0,50}por\s+cumprimento\s+(?:integral\s+)?do\s+acordo'
        r'|cumprimento\s+integral\s+do\s+acordo'
        r'|homologa[çc][ãa]o\s+de\s+acordo'
        r'|homologo\s+o\s+acordo'
        r'|julga[rd]o?\s+extinto\s+o\s+feito.{0,100}acordo',
        texto_lower_all))

    # 1. Se há "adicional de insalubridade" OU "adicional de periculosidade"
    #    mencionado dentro do dispositivo em contexto de condenação → deferido
    # 2. Se dispositivo diz "improcedente" (sem qualificador) → indeferido
    # 3. Se diz "parcialmente procedente" ou condena em um agente e não outro → parcial

    dispositivo = _find_dispositivo(texto) or texto
    disp_lower = dispositivo.lower()

    # Sinais positivos de deferimento
    sig_deferiu_ins = bool(re.search(
        r'condenar?.{0,200}adicional\s+de\s+insalubridade'
        r'|deferi[dr][oa].{0,50}(?:adicional\s+de\s+)?insalubridade'
        r'|insalubridade.{0,80}deferid',
        disp_lower,
    ))
    sig_deferiu_per = bool(re.search(
        r'condenar?.{0,200}adicional\s+de\s+periculosidade'
        r'|deferi[dr][oa].{0,50}(?:adicional\s+de\s+)?periculosidade'
        r'|periculosidade.{0,80}deferid',
        disp_lower,
    ))

    # Sinais de improcedência (no dispositivo!)
    sig_improc_ins = bool(re.search(
        r'(?:indefiro|indeferi[dr][oa]|improcedente).{0,100}insalubridade'
        r'|insalubridade.{0,80}(?:indefiro|indeferi[dr][oa]|improcedente)',
        disp_lower,
    ))
    sig_improc_per = bool(re.search(
        r'(?:indefiro|indeferi[dr][oa]|improcedente).{0,100}periculosidade'
        r'|periculosidade.{0,80}(?:indefiro|indeferi[dr][oa]|improcedente)',
        disp_lower,
    ))

    # "parcialmente procedente" no dispositivo
    parcial_global = bool(re.search(r'parcialmente\s+procedente', disp_lower))

    # "reclamada sucumbente no objeto da perícia" → deferido (acordo pós-perícia)
    sig_reclamada_suc = bool(re.search(
        r'reclamad[ao].{0,30}sucumbente.{0,60}(?:no\s+)?objeto\s+da\s+per[ií]cia',
        texto_lower_all,  # pode estar fora do dispositivo em acordo
    ))
    sig_reclamante_suc = bool(re.search(
        r'(?:reclamante|autor).{0,30}sucumbente.{0,60}(?:no\s+)?objeto\s+da\s+per[ií]cia',
        texto_lower_all,
    ))

    deferiu = sig_deferiu_ins or sig_deferiu_per or sig_reclamada_suc
    indeferiu = sig_improc_ins or sig_improc_per or sig_reclamante_suc

    if deferiu and indeferiu:
        return "parcial"
    if parcial_global:
        return "parcial"
    if deferiu:
        return "deferido"
    if indeferiu:
        return "indeferido"

    # Fallback: se só há "improcedente" no dispositivo sem qualificador
    if re.search(r'\bjulgo\s+improcedente', disp_lower):
        return "indeferido"
    if re.search(r'\bjulgo\s+procedente', disp_lower):
        return "deferido"

    # Acordo sem decisão pericial (acordo puro pré-mérito)
    if tem_acordo:
        return "acordo"

    return None


# ============================================================
# DATA DA SENTENÇA
# ============================================================

_MONTHS_PT = {
    'janeiro': 1, 'fevereiro': 2, 'março': 3, 'marco': 3,
    'abril': 4, 'maio': 5, 'junho': 6, 'julho': 7, 'agosto': 8,
    'setembro': 9, 'outubro': 10, 'novembro': 11, 'dezembro': 12,
}


def _extrair_data_sentenca(texto: str) -> str | None:
    """Detecta data da sentença via padrão 'São Paulo, DD de MÊS de YYYY'.

    Prioriza a data mais próxima do fim do dispositivo (última do texto).
    """
    # Busca todas as ocorrências
    matches = list(re.finditer(
        r'(?:São\s+Paulo|Campinas|Rio\s+de\s+Janeiro|[A-ZÁÉÍÓÚ][a-záéíóú]+)'
        r',?\s*(\d{1,2})\s+de\s+(\w+)\s+de\s+(\d{4})',
        texto,
    ))
    if not matches:
        return None

    # Pega a última (mais próxima do dispositivo)
    m = matches[-1]
    dia = m.group(1).zfill(2)
    mes_str = m.group(2).lower()
    ano = m.group(3)
    mes_num = _MONTHS_PT.get(mes_str)
    if not mes_num:
        return None
    return f"{dia}/{mes_num:02d}/{ano}"


# ============================================================
# PREVISÃO DE PAGAMENTO
# ============================================================

def _calcular_previsao(pagador: str | None, data_sentenca: str | None) -> str | None:
    """Calcula data prevista de pagamento.

    Regras:
      - União: sentença + 6 meses (pagamento via RPV pela Vara do Trabalho)
      - Reclamada: sentença + 2 meses (após trânsito em julgado)
      - Reclamante: não aplicável (desconto do crédito quando houver)
    """
    if not pagador or not data_sentenca:
        return None
    try:
        dt = datetime.strptime(data_sentenca, "%d/%m/%Y")
    except ValueError:
        return None

    if pagador == "uniao":
        return (dt + relativedelta(months=6)).strftime("%d/%m/%Y")
    if pagador == "reclamada":
        return (dt + relativedelta(months=2)).strftime("%d/%m/%Y")
    return None


# ============================================================
# API PÚBLICA
# ============================================================

def extrair_dados_sentenca(texto: str, data_sentenca: str | None = None) -> dict:
    """Extrai dados completos da sentença.

    Args:
        texto: texto da sentença (já isolado do processo completo)
        data_sentenca: data da sentença (DD/MM/YYYY), opcional — auto-detectada

    Returns:
        dict com chaves:
            valor_arbitrado (float ou None)
            pagador (str ou None)
            resultado_pericia (str ou None)
            data_sentenca (str DD/MM/YYYY ou None)
            data_previsao_pagamento (str DD/MM/YYYY ou None)
    """
    if not texto:
        return {
            "valor_arbitrado": None, "pagador": None, "resultado_pericia": None,
            "data_sentenca": data_sentenca, "data_previsao_pagamento": None,
        }

    # Normaliza o texto (une valores quebrados)
    texto_norm = _normalize_text(texto)

    # Auto-detecta data se não fornecida
    if not data_sentenca:
        data_sentenca = _extrair_data_sentenca(texto_norm)

    # Prefere dispositivo para extração de valor/pagador
    dispositivo = _find_dispositivo(texto_norm)
    escopo_valor = dispositivo or texto_norm
    escopo_pagador = dispositivo or texto_norm

    valor = _extrair_valor(escopo_valor) or _extrair_valor(texto_norm)
    pagador = _extrair_pagador(escopo_pagador) or _extrair_pagador(texto_norm)
    resultado = _extrair_resultado(texto_norm)

    # LLM fallback — completa gaps quando regex falha em algum campo
    if valor is None or pagador is None or resultado is None:
        try:
            from honorarios.llm_sentenca import extrair_via_llm
        except ImportError:
            try:
                from llm_sentenca import extrair_via_llm  # type: ignore
            except ImportError:
                extrair_via_llm = None  # type: ignore

        if extrair_via_llm is not None:
            try:
                llm_result = extrair_via_llm(texto_norm)
                if llm_result:
                    if valor is None and llm_result.get("valor_arbitrado") is not None:
                        valor = llm_result["valor_arbitrado"]
                    if pagador is None and llm_result.get("pagador"):
                        pagador = llm_result["pagador"]
                    if resultado is None and llm_result.get("resultado_pericia"):
                        resultado = llm_result["resultado_pericia"]
            except Exception as _llm_err:
                import logging
                logging.getLogger("smartflow.honorarios").debug(
                    "LLM fallback silently failed: %s", _llm_err
                )

    previsao = _calcular_previsao(pagador, data_sentenca)

    return {
        "valor_arbitrado": valor,
        "pagador": pagador,
        "resultado_pericia": resultado,
        "data_sentenca": data_sentenca,
        "data_previsao_pagamento": previsao,
    }


# ============================================================
# API DE ALTO NÍVEL — localiza + extrai automaticamente
# ============================================================

# Descrições no sumário PJe que NÃO são sentença de mérito
_SENTENCA_NAO_MERITO_MARKERS = (
    'paradigma', 'jurisprud', 'precedente', 'correção',
    'correcao', 'requisição', 'requisicao', 'certidão',
    'certidao', 'trânsito', 'transito', 'embargos',
)


def localizar_sentenca_no_processo(full_text: str) -> 'tuple[str, str | None]':
    """Localiza o texto da sentença de mérito dentro do texto completo do processo.

    Usa o sumário PJe para identificar o documento tipo 'Sentença' mais antigo
    (primeira sentença = mérito; sentenças posteriores são correções/embargos).

    Returns:
        (texto_sentenca, data_juntada_str)
        Ambos None se não encontrado.
    """
    if not full_text:
        return ('', None)

    try:
        # Pacote `smartflow` instalado em editable mode (pip install -e .)
        from extrator.quesitos_v2.pje.sumario import parse_sumario
        from extrator.quesitos_v2.pje.segmenter import segment_documents
    except ImportError:
        return ('', None)

    from datetime import date

    docs = parse_sumario(full_text)
    if not docs:
        return ('', None)

    # Filtra: tipo "Sentença" E descrição não é correção/paradigma.
    # Tolerante a extrações sem colunas preservadas (pypdfium2): o
    # parser pode concatenar descricao+tipo quando não há espaçamento.
    def _is_sentenca(d) -> bool:
        tipo_lower = (d.tipo or '').lower().strip()
        desc_lower = (d.descricao or '').lower().strip()
        # Tipo canônico ou começa com "sentença" (ex: "Sentença Sentença")
        tipo_match = (
            tipo_lower == 'sentença'
            or tipo_lower == 'sentenca'
            or tipo_lower.startswith('sentença ')
            or tipo_lower.startswith('sentenca ')
            or tipo_lower.endswith(' sentença')
            or tipo_lower.endswith(' sentenca')
        )
        # Exclui se alguma palavra-chave de não-mérito aparece
        excluido = any(
            m in tipo_lower or m in desc_lower
            for m in _SENTENCA_NAO_MERITO_MARKERS
        )
        return tipo_match and not excluido

    sentencas = [d for d in docs if _is_sentenca(d)]

    if not sentencas:
        return ('', None)

    # Primeira sentença = mérito
    sentenca_doc = sorted(sentencas, key=lambda d: d.juntada_date or date.max)[0]

    # Segment text
    segs = segment_documents(full_text, [sentenca_doc])
    if not segs or not segs[0].text:
        return ('', None)

    data_str = None
    if sentenca_doc.juntada_date:
        data_str = sentenca_doc.juntada_date.strftime("%d/%m/%Y")

    return (segs[0].text, data_str)


# Fallback global: busca arbitração no processo inteiro quando a sentença
# detectada é acordo/extinção e não tem valor. Exemplo (proc. 1000437-80):
#   "Honorários periciais arbitrados em R$ 1.000,00 a serem recolhidos
#    pela 1ª reclamada até o dia 04/10/2024, sob pena de execução."
_ARBITRATION_PATTERN = re.compile(
    r'honor[aá]rios\s+periciais?\s+arbitrad[oa]s?\s+em\s+R\$\s*([\d.]+,\d{2})'
    r'(?:\s+a\s+serem\s+recolhidos?\s+(?:pel[ao]\s+)?(?:\d+[ªa]\s*)?'
    r'(reclamad[ao]|reclamante|autor|uni[aã]o)'
    r'(?:[^.]{0,120}?at[eé]\s+o\s+dia\s+(\d{2}/\d{2}/\d{4}))?)?',
    re.IGNORECASE,
)


def _extrair_arbitracao_global(full_text: str) -> dict:
    """Fallback: busca 'honorários periciais arbitrados em R$ X pela RECLAMADA até DD/MM/YYYY'
    no texto completo do processo (não só na sentença).

    Útil para processos de acordo pós-perícia, onde a arbitração está em
    documento diferente da sentença de extinção.
    """
    result: dict = {}
    if not full_text:
        return result
    m = _ARBITRATION_PATTERN.search(full_text)
    if not m:
        return result

    # Valor
    valor_str = m.group(1).replace('.', '').replace(',', '.')
    try:
        result['valor_arbitrado'] = float(valor_str)
    except ValueError:
        pass

    # Pagador
    pag_raw = (m.group(2) or '').lower()
    if 'reclamad' in pag_raw:
        result['pagador'] = 'reclamada'
    elif 'reclamante' in pag_raw or 'autor' in pag_raw:
        result['pagador'] = 'reclamante'
    elif 'uniao' in pag_raw or 'união' in pag_raw:
        result['pagador'] = 'uniao'

    # Data de recolhimento (previsao_pagamento)
    if m.group(3):
        result['data_previsao_pagamento'] = m.group(3)

    return result


def extrair_sentenca_do_processo(full_text: str) -> dict:
    """Localiza e extrai dados da sentença a partir do texto completo do processo.

    Wrapper que combina `localizar_sentenca_no_processo` + `extrair_dados_sentenca`.
    Retorna dict vazio de dados se não houver sentença.

    Fallback: se a sentença encontrada não tem valor (caso típico: acordo pós-perícia,
    onde a arbitração foi em doc anterior), busca a arbitração no processo inteiro.
    """
    texto_sentenca, data_juntada = localizar_sentenca_no_processo(full_text)
    if not texto_sentenca:
        return {
            "valor_arbitrado": None, "pagador": None, "resultado_pericia": None,
            "data_sentenca": None, "data_previsao_pagamento": None,
            "sentenca_encontrada": False,
        }

    dados = extrair_dados_sentenca(texto_sentenca, data_sentenca=data_juntada)
    dados["sentenca_encontrada"] = True

    # Fallback global para casos de acordo pós-perícia sem valor na sentença
    if not dados.get('valor_arbitrado'):
        arb = _extrair_arbitracao_global(full_text)
        if arb.get('valor_arbitrado'):
            dados['valor_arbitrado'] = arb['valor_arbitrado']
            # Só sobrescreve pagador se veio vazio
            if not dados.get('pagador') and arb.get('pagador'):
                dados['pagador'] = arb['pagador']
            # Previsão explícita do "até o dia X" vence o calculado (+6m/+2m)
            if arb.get('data_previsao_pagamento'):
                dados['data_previsao_pagamento'] = arb['data_previsao_pagamento']

    return dados
