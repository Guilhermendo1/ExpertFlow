#!/usr/bin/env python3
"""
Gera CHECKLIST preenchido para um processo judicial de perícia.
Versão 2: Suporta template com 18 tabelas separadas (CHECKLIST_v2.docx)
Uso: python3 gerar_checklist_v2.py <número_do_processo>
     python3 gerar_checklist_v2.py --listar   (lista todos os processos)
"""

import sys
import os
import re
import shutil
import zipfile
import subprocess
import logging
from datetime import datetime
from lxml import etree
from pathlib import Path

# Adicionar database/ e config ao path
try:
    from config import get_logger
    log = get_logger("gerar_checklist")
except ImportError:
    log = logging.getLogger("smartflow.gerar_checklist")

# ── Caminhos ──────────────────────────────────────────────────────────────────
BASE_DIR       = os.path.dirname(os.path.abspath(__file__))
EXCEL_PATH     = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "Base_Pericias.xlsx")
TEMPLATE_PATH  = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "Templates", "CHECKLIST.docx")
OUTPUT_DIR     = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "Checklist")
WORK_DIR       = os.path.join(BASE_DIR, "work_checklist")
# ── Funções de unpack/pack DOCX (substituem scripts externos) ─────────────────
import zipfile as _zipfile

def _unpack_docx(docx_path, output_dir):
    """Extrai um .docx (ZIP) para um diretório."""
    os.makedirs(output_dir, exist_ok=True)
    with _zipfile.ZipFile(docx_path, 'r') as zf:
        zf.extractall(output_dir)

def _pack_docx(source_dir, output_path, original_docx=None):
    """Recria um .docx a partir de um diretório extraído, preservando a ordem do original."""
    # Usar ordem do original se disponível
    member_order = []
    if original_docx and os.path.exists(original_docx):
        with _zipfile.ZipFile(original_docx, 'r') as zf:
            member_order = [m.filename for m in zf.infolist()]

    with _zipfile.ZipFile(output_path, 'w', _zipfile.ZIP_DEFLATED) as zf:
        # Primeiro, adicionar na ordem original
        added = set()
        for name in member_order:
            fpath = os.path.join(source_dir, name)
            if os.path.isfile(fpath):
                zf.write(fpath, name)
                added.add(name)
        # Depois, adicionar arquivos novos que não estavam no original
        for root_dir, dirs, files in os.walk(source_dir):
            for f in files:
                full = os.path.join(root_dir, f)
                arcname = os.path.relpath(full, source_dir)
                if arcname not in added:
                    zf.write(full, arcname)
                    added.add(arcname)

# Caminho para results.json (fallback quando processo não está na planilha Excel)
RESULTS_JSON   = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "Dados", "json", "results.json")
# Fallback: results.json na raiz da pasta da perita
RESULTS_JSON   = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "Dados", "json", "results.json")

# ── Namespaces ─────────────────────────────────────────────────────────────────
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"

def w(tag):
    return f"{{{W_NS}}}{tag}"


# ── Utilitários ────────────────────────────────────────────────────────────────

def fmt_date(val):
    """Formata datas para DD/MM/YYYY; mantém strings como estão."""
    if val is None or str(val).strip() in ('', '-', 'NaT', 'nan', 'None'):
        return ""
    s = str(val).strip()
    # Já está no formato texto legível (ex: "18/08/22 | 03/02/23")
    if re.match(r'\d{2}/\d{2}', s):
        return s
    # ISO format (YYYY-MM-DD) → DD/MM/YYYY
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    # Tentar datetime
    try:
        from datetime import datetime as _dt
        dt = _dt.strptime(s[:10], "%Y-%m-%d")
        return dt.strftime("%d/%m/%Y")
    except Exception:
        pass
    return s


def clean(val):
    """Limpa valor, retorna string vazia se vazio/nan."""
    s = str(val).strip() if val is not None else ''
    return '' if s in ('nan', 'NaT', 'None', '-') else s


def fmt_time(val):
    """Formata hora para HHhMM (ex: 15h15). Aceita datetime.time, strings HH:MM ou HHhMM."""
    if val is None or str(val).strip() in ('', 'nan', 'NaT', 'None'):
        return ""
    import datetime
    if isinstance(val, datetime.time):
        return f"{val.hour:02d}h{val.minute:02d}"
    s = str(val).strip()
    # Já no formato HHhMM
    if re.match(r'^\d{1,2}h\d{2}$', s, re.IGNORECASE):
        return s
    # HH:MM ou HH:MM:SS
    m = re.match(r'^(\d{1,2}):(\d{2})', s)
    if m:
        return f"{int(m.group(1)):02d}h{m.group(2)}"
    return s


def normalize_case(text):
    """Normaliza capitalização: Title Case inteligente para nomes e textos jurídicos.

    - TUDO MAIÚSCULO → Title Case (ex: "JOAO DA SILVA" → "João da Silva")
    - Preserva siglas conhecidas (LTDA, S/A, S.A., ME, EPP, EIRELI, CEP, SP, etc.)
    - Preserva acrônimos all-caps com 2-5 letras (ex: "SKF", "IBM")
    - Corrige preposições/artigos para minúsculo (de, do, da, dos, das, e, em)
    """
    if not text or not isinstance(text, str):
        return text or ''
    text = text.strip()
    if not text:
        return ''

    # Se já está em mixed case (não é tudo maiúsculo), preservar
    # Ignorar indicadores ordinais (ª, º) na análise de casing
    alpha_chars = [c for c in text if c.isalpha() and c not in ('ª', 'º')]
    if not alpha_chars:
        return text  # Sem letras (só números/símbolos/ordinais)
    has_lower = any(c.islower() for c in alpha_chars)
    has_upper = any(c.isupper() for c in alpha_chars)
    if has_lower and has_upper:
        return text  # Já está formatado (ex: "Operador de Tratamento Térmico 4")
    if not has_upper:
        return text  # Tudo minúsculo — manter

    # Flag: texto inteiro é MAIÚSCULO (não preservar "acrônimos" genéricos)
    all_upper = has_upper and not has_lower

    # Siglas e termos que devem manter casing especial
    _KEEP_UPPER = {
        'LTDA', 'S/A', 'S.A.', 'S.A', 'SA', 'ME', 'EPP', 'EIRELI', 'SS',
        'CEP', 'SP', 'RJ', 'MG', 'PR', 'SC', 'RS', 'BA', 'GO', 'MT',
        'MS', 'ES', 'PE', 'CE', 'PA', 'MA', 'AM', 'PI', 'RN', 'PB',
        'AL', 'SE', 'TO', 'RO', 'AC', 'AP', 'RR', 'DF',
        'TRT', 'TST', 'CLT', 'NR', 'CNPJ', 'CPF', 'CBO',
        'AJUDE', 'PJE', 'CIPA',
        'II', 'III', 'IV', 'VI', 'VII', 'VIII', 'IX', 'XI', 'XII',
    }

    # Nomes que NÃO são siglas (palavras curtas comuns em nomes/textos)
    _NOT_ACRONYM = {
        'luz', 'sol', 'mar', 'rio', 'sul', 'boa', 'lar', 'bar', 'dom',
        'rei', 'dez', 'mil', 'paz', 'lei', 'fim', 'bem', 'mal', 'voz',
        'elo', 'vip', 'top', 'pop',
    }

    # Preposições/artigos em minúsculo (quando não são a primeira palavra)
    _LOWER_WORDS = {'de', 'do', 'da', 'dos', 'das', 'e', 'em', 'na', 'no',
                    'nas', 'nos', 'para', 'por', 'com', 'sem', 'a', 'o',
                    'as', 'os', 'ao', 'à', 'um', 'uma', 'uns', 'umas'}

    words = text.split()
    result = []
    for i, word in enumerate(words):
        word_clean = word.strip('.,;:()-')

        # Preservar siglas conhecidas (funciona em qualquer contexto)
        if word_clean.upper() in _KEEP_UPPER:
            result.append(word.upper() if word_clean == word else
                         word.replace(word_clean, word_clean.upper()))
            continue

        # Preservar possíveis siglas de empresa (2-4 letras, sem ser preposição)
        # Heurística: palavra curta all-alpha que não é preposição nem palavra comum
        if (all_upper and word_clean.isalpha() and 2 <= len(word_clean) <= 4
                and word_clean.lower() not in _LOWER_WORDS
                and word_clean.lower() not in _NOT_ACRONYM):
            # Verificar se parece sigla: poucas vogais, ou no contexto de empresa
            vowels = sum(1 for c in word_clean.lower() if c in 'aeiou')
            # Sigla provável: sem vogal ou só 1 vogal em 3+ letras
            if vowels == 0 or (len(word_clean) >= 3 and vowels <= 1):
                result.append(word_clean.upper())
                continue

        # Números e códigos: preservar formatação
        if any(c.isdigit() for c in word):
            result.append(word.capitalize() if word.isalpha() else word)
            continue

        # Preposições/artigos em minúsculo (exceto primeira palavra)
        if i > 0 and word_clean.lower() in _LOWER_WORDS:
            result.append(word.lower())
            continue

        # Caso geral: Capitalize (primeira maiúscula, resto minúsculo)
        result.append(word.capitalize())

    return ' '.join(result)


def split_demais_reclamadas(text):
    """Divide 'Demais Reclamadas' em 2ª e 3ª recda (separadas por '/')."""
    s = clean(text)
    if not s:
        return "", ""
    parts = [p.strip() for p in s.split('/') if p.strip()]
    r2 = parts[0] if len(parts) > 0 else ""
    r3 = parts[1] if len(parts) > 1 else ""
    return r2, r3


# Palavras-chave NR-15 (Insalubridade)
INSAL_KEYWORDS = [
    'ruído', 'ruido', 'calor', 'frio', 'umidade', 'biológico', 'biologico',
    'químico', 'quimico', 'vibração', 'vibracao', 'radiação não ionizante',
    'pressão hiperbárica', 'agente biológico', 'agente químico', 'temperatura',
]
# Palavras-chave NR-16 (Periculosidade)
PERIC_KEYWORDS = [
    'inflamável', 'inflamavel', 'explosivo', 'explosivos', 'elétrica', 'eletrica',
    'gerador', 'radiação ionizante', 'gás inflamável', 'substância química perigosa',
    'inflamáveis',
]

def classify_tipo(tipo_text):
    """Classifica itens da coluna Tipo em Insalubridade e Periculosidade."""
    if not tipo_text or str(tipo_text).strip() in ('', 'nan', 'NaT'):
        return "", ""
    s = str(tipo_text).strip()
    # Separa por vírgula, ponto e vírgula, ' e ', ou espaços (para itens colados)
    parts = re.split(r'[,;]\s*|\s+e\s+|\s+', s, flags=re.IGNORECASE)
    insal, peric = [], []
    # Reagrupa termos multipalavra conhecidos antes de classificar
    # (ex: "Radiação Ionizante", "Agente Biológico")
    combined = s.lower()
    insal_terms_found, peric_terms_found = [], []

    # Verifica termos de periculosidade (NR-16)
    peric_multi = ['inflamável', 'inflamáveis', 'inflamaveis', 'explosivo', 'explosivos',
                   'elétrica', 'eletrica', 'gerador', 'radiação ionizante', 'gás inflamável']
    for kw in peric_multi:
        if kw in combined:
            peric_terms_found.append(kw)

    # Verifica termos de insalubridade (NR-15)
    insal_multi = ['ruído', 'ruido', 'calor', 'frio', 'umidade', 'biológico', 'biologico',
                   'químico', 'quimico', 'vibração', 'vibracao', 'temperatura',
                   'agente biológico', 'agente químico', 'radiação não ionizante']
    for kw in insal_multi:
        if kw in combined:
            insal_terms_found.append(kw)

    # Formata saída com capitalização original dos itens encontrados
    # Usa tokens originais do texto para preservar grafia
    original_parts = re.split(r'[,;\s]+', s)
    seen_insal, seen_peric = set(), set()

    # Palavras de ligação a ignorar
    STOP_WORDS = {'e', 'ou', 'de', 'do', 'da', 'em', 'no', 'na', 'outros', 'outras', 'outros'}

    for token in original_parts:
        t = token.strip()
        if not t or t.lower() in STOP_WORDS:
            continue
        tl = t.lower()
        is_peric = any(kw in tl or tl in kw for kw in peric_multi)
        is_insal = any(kw in tl or tl in kw for kw in insal_multi)
        if is_peric and tl not in seen_peric:
            peric.append(t)
            seen_peric.add(tl)
        elif is_insal and tl not in seen_insal:
            insal.append(t)
            seen_insal.add(tl)
        elif not is_peric and not is_insal and t not in seen_insal:
            # Não reconhecido → insalubridade como padrão
            insal.append(t)
            seen_insal.add(tl)

    return ", ".join(insal), ", ".join(peric)


# ── Leitura do Excel ───────────────────────────────────────────────────────────
# Nova estrutura da planilha (colunas por nome):
#   B=1  Número do Processo      C=2  Vara           D=3  Reclamante
#   E=4  Reclamada (1ª)          F=5  Demais Reclamadas (2ª/3ª, sep "/")
#   H=7  Data Limite Entrega Laudo (Prazo)
#   J=9  Insalubridade           K=10 Periculosidade
#   L=11 Endereço                M=12 Cargo
#   N=13 Cargo 2                 O=14 Data Mudança Cargo 2
#   P=15 Prescrição              Q=16 Admissão        R=17 Demissão
#   V=21 Data da Perícia         W=22 Hora

# Mapeamento: chave interna → nome do campo no dict retornado por get_processo()
COL = {
    "proc_n"       : "Número do Processo",
    "vara"         : "Vara",
    "rect"         : "Reclamante",
    "recda1"       : "Reclamada",
    "demais_recda" : "Demais Reclamadas",
    "prazo"        : "Data Limite Entrega Laudo",
    "insal"        : "Insalubridade",
    "peric"        : "Periculosidade",
    "end"          : "Endereço",
    "cargo"        : "Cargo",
    "cargo2"       : "Cargo 2",
    "data_mud_cargo2": "Data Mudança Cargo 2",
    "presc"        : "Prescrição",
    "adm"          : "Admissão",
    "dem"          : "Demissão",
    "data_pericia" : "Data Perícia",
    "hora_inicio"  : "Hora Perícia",
}
# Nomes alternativos para colunas com typos conhecidos ou planilhas antigas
COL_ALIASES = {
    "hora_inicio": ["Hora", ":ora"],
    "data_pericia": ["Data"],
}


def _load_from_results_json(numero_processo):
    """Fallback: busca dados no results.json do pipeline de extração."""
    import json as _json
    for path in [RESULTS_JSON, RESULTS_JSON]:
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            data = _json.load(f)
        for rec in data:
            num = rec.get('Número do Processo', '')
            if num.strip() == numero_processo.strip() or numero_processo.strip() in num:
                r2, r3 = split_demais_reclamadas(rec.get('Demais Reclamadas', ''))
                recda1_raw = clean(rec.get('Reclamada', ''))
                if '/' in recda1_raw and not r2:
                    partes = [p.strip() for p in recda1_raw.split('/') if p.strip()]
                    recda1_val = partes[0]
                    r2 = partes[1] if len(partes) > 1 else ""
                    r3 = partes[2] if len(partes) > 2 else ""
                else:
                    recda1_val = recda1_raw
                return {
                    "proc_n"       : clean(rec.get('Número do Processo', '')),
                    "vara"         : clean(rec.get('Vara', '')),
                    "rect"         : clean(rec.get('Reclamante', '')),
                    "recda1"       : recda1_val,
                    "recda2"       : r2,
                    "recda3"       : r3,
                    "prazo"        : fmt_date(rec.get('Data Limite Entrega Laudo', '')),
                    "insal"        : clean(rec.get('Insalubridade', '')),
                    "peric"        : clean(rec.get('Periculosidade', '')),
                    "end"          : clean(rec.get('Endereço para Perícia', '')),
                    "cargo"        : clean(rec.get('Cargo', '')),
                    "cargo2"       : clean(rec.get('Cargo 2', '')),
                    "data_mud_cargo2": fmt_date(rec.get('Data Mudança Cargo 2', '')),
                    "presc"        : fmt_date(rec.get('Data Autuação (-5 anos)', '')),
                    "adm"          : fmt_date(rec.get('Data de Admissão', '')),
                    "dem"          : fmt_date(rec.get('Data de Demissão', '')),
                    "data_pericia" : "",
                    "hora_inicio"  : "",
                    "quesitos_reclamante": clean(rec.get('Quesitos Reclamante', '')),
                    "quesitos_reclamada" : clean(rec.get('Quesitos Reclamada', '')),
                }
    return None


def load_processo(numero_processo):
    """Carrega dados de um processo do Supabase. Fallback: results.json."""
    from database.supabase_client import get_processo

    proc = get_processo(numero_processo)
    if not proc:
        # Fallback: buscar no results.json
        return _load_from_results_json(numero_processo)

    def g(key):
        col_name = COL.get(key)
        if col_name is None:
            return ""
        return clean(proc.get(col_name, ""))

    r2, r3 = "", ""
    demais = clean(proc.get("Demais Reclamadas", ""))
    if demais:
        r2, r3 = split_demais_reclamadas(demais)

    recda1_raw = clean(proc.get("Reclamada", ""))
    # Se não há reclamada principal mas há demais, promover a 1ª
    if not recda1_raw and (r2 or demais):
        if r2:
            recda1_raw = r2
            r2 = r3
            r3 = ""
        else:
            # Pegar primeira das demais
            partes_demais = [p.strip() for p in demais.split('/') if p.strip()]
            recda1_raw = partes_demais[0] if partes_demais else ""
            r2 = partes_demais[1] if len(partes_demais) > 1 else ""
            r3 = partes_demais[2] if len(partes_demais) > 2 else ""
    if '/' in recda1_raw and not r2:
        partes = [p.strip() for p in recda1_raw.split('/') if p.strip()]
        recda1_val = partes[0]
        r2 = partes[1] if len(partes) > 1 else ""
        r3 = partes[2] if len(partes) > 2 else ""
    else:
        recda1_val = recda1_raw

    dados = {
        "proc_n"       : g("proc_n"),
        "vara"         : normalize_case(g("vara")),
        "rect"         : normalize_case(g("rect")),
        "recda1"       : normalize_case(recda1_val),
        "recda2"       : normalize_case(r2),
        "recda3"       : normalize_case(r3),
        "prazo"        : fmt_date(g("prazo")),
        "insal"        : g("insal"),
        "peric"        : g("peric"),
        "end"          : normalize_case(g("end")),
        "cargo"        : normalize_case(g("cargo")),
        "cargo2"       : normalize_case(g("cargo2")),
        "data_mud_cargo2": fmt_date(g("data_mud_cargo2")),
        "presc"        : fmt_date(g("presc")),
        "adm"          : fmt_date(g("adm")),
        "dem"          : fmt_date(g("dem")),
        "data_pericia" : fmt_date(clean(proc.get("Data Perícia", ""))),
        "hora_inicio"  : fmt_time(clean(proc.get("Hora Perícia", ""))),
        # Quesitos
        "quesitos_reclamante": clean(proc.get("Quesitos Reclamante", "")),
        "quesitos_reclamada" : clean(proc.get("Quesitos Reclamada", "")),
    }
    return dados


def list_processos():
    """Lista todos os processos do Supabase."""
    from database.supabase_client import get_all_processos
    procs = get_all_processos()
    return procs


# ── Manipulação XML ────────────────────────────────────────────────────────────

def get_cell_text(cell):
    return "".join(t.text or "" for t in cell.iter(w("t")))


def append_text_to_cell(cell, value):
    """Adiciona texto a uma célula existente (novo run no último parágrafo)."""
    if not value:
        return
    paras = cell.findall(w("p"))
    if paras:
        para = paras[-1]
    else:
        para = etree.SubElement(cell, w("p"))
    run = etree.SubElement(para, w("r"))
    t_elem = etree.SubElement(run, w("t"))
    t_elem.text = str(value)
    if str(value).startswith(" ") or str(value).endswith(" "):
        t_elem.set(f"{{{XML_NS}}}space", "preserve")


def set_next_empty_cell(cells, label_idx, value):
    """Coloca valor na célula vazia a seguir à célula de label."""
    if not value:
        return
    if label_idx + 1 < len(cells):
        next_cell = cells[label_idx + 1]
        if get_cell_text(next_cell).strip() == "":
            append_text_to_cell(next_cell, value)
            return
    # Se não há célula vazia a seguir, adiciona ao próprio label cell
    append_text_to_cell(cells[label_idx], " " + value)


def find_cell_by_label(row, label_text):
    """Encontra uma célula em uma linha pelo texto do label (substring match, case-insensitive)."""
    cells = row.findall(w("tc"))
    for i, cell in enumerate(cells):
        ct = get_cell_text(cell)
        if label_text.upper() in ct.upper():
            return i, cell
    return None, None


def fill_header_table(table, dados):
    """Preenche T1 (Header table com DATA, HORA, PRAZO, PROCESSO, VARA, ENDEREÇO)."""
    rows = table.findall(w("tr"))
    if len(rows) < 3:
        return

    # R0: DATA | val | HORA | val | PRAZO | val
    row0 = rows[0]
    cells0 = row0.findall(w("tc"))

    # Encontra label "DATA" e coloca valor na próxima célula
    idx, _ = find_cell_by_label(row0, "DATA")
    if idx is not None:
        set_next_empty_cell(cells0, idx, dados.get("data_pericia", ""))

    # Encontra label "HORA"
    idx, _ = find_cell_by_label(row0, "HORA")
    if idx is not None:
        set_next_empty_cell(cells0, idx, dados.get("hora_inicio", ""))

    # Encontra label "PRAZO"
    idx, _ = find_cell_by_label(row0, "PRAZO")
    if idx is not None:
        set_next_empty_cell(cells0, idx, dados.get("prazo", ""))

    # R1: PROCESSO | val | VARA | val (colspan)
    row1 = rows[1]
    cells1 = row1.findall(w("tc"))

    idx, _ = find_cell_by_label(row1, "PROCESSO")
    if idx is not None:
        set_next_empty_cell(cells1, idx, dados.get("proc_n", ""))

    idx, _ = find_cell_by_label(row1, "VARA")
    if idx is not None:
        set_next_empty_cell(cells1, idx, dados.get("vara", ""))

    # R2: ENDEREÇO | val (colspan)
    row2 = rows[2]
    cells2 = row2.findall(w("tc"))

    idx, _ = find_cell_by_label(row2, "ENDEREÇO")
    if idx is not None:
        set_next_empty_cell(cells2, idx, dados.get("end", ""))


def fill_partes_table(table, dados):
    """Preenche T3 (Partes table: RECLAMANTE, 1ª RECLAMADA, 2ª RECLAMADA, 3ª RECLAMADA)."""
    rows = table.findall(w("tr"))
    if len(rows) < 4:
        return

    # R0: RECLAMANTE | val
    cells = rows[0].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[0], "RECLAMANTE")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("rect", ""))

    # R1: 1ª RECLAMADA | val
    cells = rows[1].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[1], "1ª RECLAMADA")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("recda1", ""))

    # R2: 2ª RECLAMADA | val
    cells = rows[2].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[2], "2ª RECLAMADA")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("recda2", ""))

    # R3: 3ª RECLAMADA | val
    cells = rows[3].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[3], "3ª RECLAMADA")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("recda3", ""))


def fill_contratuais_table(table, dados):
    """Preenche T5 (Contratuais table com CARGO, CARGO 2, DATA MUD., ADMISSÃO, DEMISSÃO, PRESC., PEDIDO, QUESITOS)."""
    rows = table.findall(w("tr"))
    if len(rows) < 4:
        return

    # R0: CARGO | val (colspan 5)
    cells = rows[0].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[0], "CARGO")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("cargo", ""))

    # R1: CARGO 2 | val | DATA MUD. | val (colspan 3)
    cells = rows[1].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[1], "CARGO 2")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("cargo2", ""))

    idx, _ = find_cell_by_label(rows[1], "DATA MUD")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("data_mud_cargo2", ""))

    # R2: ADMISSÃO | val | DEMISSÃO | val | PRESC. | val
    cells = rows[2].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[2], "ADMISSÃO")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("adm", ""))

    idx, _ = find_cell_by_label(rows[2], "DEMISSÃO")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("dem", ""))

    idx, _ = find_cell_by_label(rows[2], "PRESC")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("presc", ""))

    # R3: PEDIDO | INSALUB.: | val | PERIC.: | val — ambos na mesma linha
    cells = rows[3].findall(w("tc"))
    idx, _ = find_cell_by_label(rows[3], "INSALUBRI")
    if idx is None:
        idx, _ = find_cell_by_label(rows[3], "INSALUB")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("insal", ""))

    idx, _ = find_cell_by_label(rows[3], "PERICULOSI")
    if idx is None:
        idx, _ = find_cell_by_label(rows[3], "PERIC")
    if idx is not None:
        set_next_empty_cell(cells, idx, dados.get("peric", ""))

    # Fallback: se PERIC estiver em R4 (layout antigo com linhas separadas)
    if len(rows) > 4:
        idx_r4, _ = find_cell_by_label(rows[4], "PERICULOSI")
        if idx_r4 is None:
            idx_r4, _ = find_cell_by_label(rows[4], "PERIC")
        if idx_r4 is not None:
            cells4 = rows[4].findall(w("tc"))
            set_next_empty_cell(cells4, idx_r4, dados.get("peric", ""))

    # R5: AUDIÊNCIA | val | DOCS | val (colspan 3)
    # (não preenchemos automaticamente, deixa para manual)

    # R6: QUESITOS | val (colspan 5)
    # (não preenchemos automaticamente, deixa para manual)


def fill_acompanhantes_table(table, dados):
    """Preenche T7 (Acompanhantes table - 12 rows x 6 cols).

    Template tem header row + 10 data rows + note row.
    Não preenchemos automaticamente, deixa para manual.
    """
    pass


def fill_template_v2(root, dados):
    """Preenche as tabelas do template v2 (18 tabelas separadas)."""
    tables = root.findall(f".//{w('tbl')}")

    # Índices das tabelas a preencher:
    # T1 (idx 1): Header
    # T3 (idx 3): Partes
    # T5 (idx 5): Contratuais
    # T7 (idx 7): Acompanhantes

    if len(tables) > 1:
        fill_header_table(tables[1], dados)

    if len(tables) > 3:
        fill_partes_table(tables[3], dados)

    if len(tables) > 5:
        fill_contratuais_table(tables[5], dados)

    if len(tables) > 7:
        fill_acompanhantes_table(tables[7], dados)


def fill_quesitos_body(root, dados):
    """Insere quesitos após o parágrafo 'Outras Inf.' no body do documento.

    Funciona com dois layouts:
      1) 'Outras Inf.' como parágrafo solto após as tabelas (template novo)
      2) 'Outras Inf.' como linha da última tabela (template antigo)
    """
    quesitos_rte = dados.get("quesitos_reclamante", "")
    quesitos_rda = dados.get("quesitos_reclamada", "")
    if not quesitos_rte and not quesitos_rda:
        return

    W_NS_FULL = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = root.find(f'{{{W_NS_FULL}}}body')
    children = list(body)

    # Construir linhas de texto: (text, is_bold, is_title)
    lines = []
    if quesitos_rte:
        lines.append(("QUESITOS DO RECLAMANTE:", True, True))
        for q_line in quesitos_rte.splitlines():
            lines.append((q_line, False, False))
        lines.append(("", False, False))
    if quesitos_rda:
        lines.append(("QUESITOS DA RECLAMADA:", True, True))
        for q_line in quesitos_rda.splitlines():
            lines.append((q_line, False, False))

    # Estratégia 1: Parágrafo solto "Outras Inf." no body
    for i, child in enumerate(children):
        if child.tag == f'{{{W_NS_FULL}}}p':
            t = ''.join(el.text or '' for el in child.iter(f'{{{W_NS_FULL}}}t'))
            if 'outras inf' in t.lower():
                # Inserir parágrafos APÓS este, ANTES do sectPr
                insert_pos = i + 1
                for text, is_bold, is_title in lines:
                    para = _make_paragraph(text, bold=is_bold, is_title=is_title)
                    body.insert(insert_pos, para)
                    insert_pos += 1
                return

    # Estratégia 2: Dentro da última tabela (layout antigo)
    tables = root.findall(f'.//{{{W_NS_FULL}}}tbl')
    if len(tables) > 1:
        fill_quesitos(tables[-1], dados)


def _make_paragraph(text, bold=False, is_title=False):
    """Cria um parágrafo XML standalone para inserir no body.

    Usa margem esquerda de 360 twips (~0.6cm) para recuo dos quesitos,
    e estilo consistente com o template (Times New Roman 10pt).
    Títulos de seção ficam sem recuo, em negrito e sublinhado.
    """
    para = etree.Element(w("p"))
    pPr = etree.SubElement(para, w("pPr"))

    # Espaçamento entre linhas
    spacing = etree.SubElement(pPr, w("spacing"))
    if is_title:
        spacing.set(w("before"), "240")   # espaço antes do título
        spacing.set(w("after"), "80")
    else:
        spacing.set(w("after"), "20")
    spacing.set(w("line"), "264")         # ~1.1x espaçamento
    spacing.set(w("lineRule"), "auto")

    # Margem esquerda (indentação) para quesitos — não para títulos
    if not is_title and text:
        ind = etree.SubElement(pPr, w("ind"))
        ind.set(w("left"), "360")         # ~0.6cm de recuo

    if not text:
        return para

    run = etree.SubElement(para, w("r"))
    rPr = etree.SubElement(run, w("rPr"))

    # Fonte: Times New Roman 10pt (consistente com o template)
    font = etree.SubElement(rPr, w("rFonts"))
    font.set(w("ascii"), "Times New Roman")
    font.set(w("hAnsi"), "Times New Roman")
    font.set(w("eastAsia"), "Times New Roman")
    font.set(w("cs"), "Times New Roman")
    sz = etree.SubElement(rPr, w("sz"))
    sz.set(w("val"), "20")    # 10pt
    szCs = etree.SubElement(rPr, w("szCs"))
    szCs.set(w("val"), "20")

    if bold or is_title:
        b = etree.SubElement(rPr, w("b"))
        bCs = etree.SubElement(rPr, w("bCs"))
    if is_title:
        u = etree.SubElement(rPr, w("u"))
        u.set(w("val"), "single")

    t_elem = etree.SubElement(run, w("t"))
    t_elem.text = str(text)
    t_elem.set(f"{{{XML_NS}}}space", "preserve")
    return para


def fill_quesitos(table, dados):
    """Preenche a seção 'Outras Inf.' (última tabela) com os quesitos do processo."""
    quesitos_rte = dados.get("quesitos_reclamante", "")
    quesitos_rda = dados.get("quesitos_reclamada", "")
    if not quesitos_rte and not quesitos_rda:
        return

    rows = table.findall(w("tr"))

    # Encontrar a ÚLTIMA linha "Outras Inf." (geralmente linha 38)
    outras_inf_row_idx = None
    for j, row in enumerate(rows):
        cells = row.findall(w("tc"))
        for cell in cells:
            ct = get_cell_text(cell)
            if "outras inf" in ct.lower():
                outras_inf_row_idx = j  # continua buscando → pega a última
                break

    if outras_inf_row_idx is None:
        return

    # Construir texto formatado dos quesitos
    lines = []
    if quesitos_rte:
        lines.append("QUESITOS DO RECLAMANTE:")
        lines.append("")
        for q_line in quesitos_rte.splitlines():
            lines.append(q_line)
        lines.append("")

    if quesitos_rda:
        lines.append("QUESITOS DA RECLAMADA:")
        lines.append("")
        for q_line in quesitos_rda.splitlines():
            lines.append(q_line)

    if not lines:
        return

    # Inserir nas linhas vazias a partir de outras_inf_row_idx + 1
    # Cada linha vazia do template recebe uma linha do texto
    empty_rows = []
    for j in range(outras_inf_row_idx + 1, len(rows)):
        cells = rows[j].findall(w("tc"))
        if cells and get_cell_text(cells[0]).strip() == "":
            empty_rows.append(j)

    # Se não há linhas vazias suficientes, colocar tudo na primeira célula
    # disponível após "Outras Inf."
    if not empty_rows:
        # Coloca tudo na própria célula "Outras Inf."
        target_row = rows[outras_inf_row_idx]
        cells = target_row.findall(w("tc"))
        if cells:
            for line in lines:
                _add_paragraph_to_cell(cells[-1], line)
        return

    # Mesclar todas as linhas em um bloco na primeira célula vazia
    target_row = rows[empty_rows[0]]
    cells = target_row.findall(w("tc"))
    if not cells:
        return

    target_cell = cells[0]

    # Criar estilo de fonte pequena para os quesitos
    for line in lines:
        _add_paragraph_to_cell(target_cell, line)


def _add_paragraph_to_cell(cell, text, bold=False):
    """Adiciona um parágrafo com texto a uma célula do Word."""
    para = etree.SubElement(cell, w("p"))
    # Propriedades do parágrafo (espaçamento reduzido)
    pPr = etree.SubElement(para, w("pPr"))
    spacing = etree.SubElement(pPr, w("spacing"))
    spacing.set(w("after"), "0")
    spacing.set(w("line"), "240")  # single spacing
    spacing.set(w("lineRule"), "auto")

    if not text:
        return  # linha em branco

    run = etree.SubElement(para, w("r"))
    # Propriedades do run (fonte)
    rPr = etree.SubElement(run, w("rPr"))
    sz = etree.SubElement(rPr, w("sz"))
    sz.set(w("val"), "16")  # 8pt (val = half-points)
    szCs = etree.SubElement(rPr, w("szCs"))
    szCs.set(w("val"), "16")
    font = etree.SubElement(rPr, w("rFonts"))
    font.set(w("ascii"), "Arial")
    font.set(w("hAnsi"), "Arial")

    # Negrito para títulos de seção
    if text.startswith("QUESITOS"):
        b = etree.SubElement(rPr, w("b"))
        b.set(w("val"), "1")

    t_elem = etree.SubElement(run, w("t"))
    t_elem.text = str(text)
    if text.startswith(" ") or text.endswith(" "):
        t_elem.set(f"{{{XML_NS}}}space", "preserve")


def fill_quesitos_v2(root, dados):
    """Preenche quesitos diretamente na T18 (seções 8a-8d).

    Estrutura da T18:
      R0:  "8a. QUESITOS DO(A) RECLAMANTE:"
      R1-R6: linhas vazias para quesitos do reclamante
      R7:  "8b. QUESITOS DA 1ª RECLAMADA:"
      R8-R13: linhas vazias para quesitos da reclamada
      R14: "8c. QUESITOS DA 2ª RECLAMADA:"
      R15-R20: linhas vazias para 2ª reclamada
      R21: "8d. QUESITOS DO JUÍZO:"
      R22-R25: linhas vazias para juízo

    Se os quesitos não cabem nas linhas disponíveis, todas as linhas
    são mescladas em uma única célula com múltiplos parágrafos.
    """
    quesitos_rte = dados.get("quesitos_reclamante", "")
    quesitos_rda = dados.get("quesitos_reclamada", "")
    if not quesitos_rte and not quesitos_rda:
        return

    W_NS_FULL = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    tables = root.findall(f'.//{{{W_NS_FULL}}}tbl')
    if len(tables) < 18:
        # Fallback: tentar body insertion
        fill_quesitos_body(root, dados)
        return

    t18 = tables[17]  # T18 = Quesitos
    rows = t18.findall(f'{{{W_NS_FULL}}}tr')

    # Mapear seções: detectar headers e linhas vazias após cada um
    sections = {}  # {'8a': {'header_idx': 0, 'empty_rows': [1,2,3,4,5,6]}, ...}
    section_labels = [
        ('8a', 'RECLAMANTE'),
        ('8b', '1ª RECLAMADA'),
        ('8c', '2ª RECLAMADA'),
        ('8d', 'JUÍZO'),
    ]

    for i, row in enumerate(rows):
        cells = row.findall(f'{{{W_NS_FULL}}}tc')
        ct = ''
        for cell in cells:
            ct += ''.join(el.text or '' for el in cell.iter(f'{{{W_NS_FULL}}}t'))
        ct_upper = ct.strip().upper()
        for label_key, label_text in section_labels:
            if label_text.upper() in ct_upper and label_key not in sections:
                sections[label_key] = {'header_idx': i, 'empty_rows': []}
                break

    # Coletar linhas vazias de cada seção
    sorted_keys = sorted(sections.keys())
    for k_idx, key in enumerate(sorted_keys):
        start = sections[key]['header_idx'] + 1
        # Fim: próxima seção ou fim da tabela
        if k_idx + 1 < len(sorted_keys):
            end = sections[sorted_keys[k_idx + 1]]['header_idx']
        else:
            end = len(rows)
        for j in range(start, end):
            cells = rows[j].findall(f'{{{W_NS_FULL}}}tc')
            ct = ''.join(el.text or '' for el in rows[j].iter(f'{{{W_NS_FULL}}}t')).strip()
            if ct == '':
                sections[key]['empty_rows'].append(j)

    def _fill_section(section_key, quesitos_text):
        """Preenche uma seção de quesitos na T18."""
        if not quesitos_text or section_key not in sections:
            return
        sec = sections[section_key]
        empty = sec['empty_rows']
        q_lines = [l for l in quesitos_text.splitlines() if l.strip()]

        if not empty:
            return

        # Colocar todo o conteúdo na primeira célula vazia (mesclado)
        first_empty_row = rows[empty[0]]
        cells = first_empty_row.findall(f'{{{W_NS_FULL}}}tc')
        if not cells:
            return
        target_cell = cells[0]

        for line in q_lines:
            _add_paragraph_to_cell(target_cell, line)

    # Preencher seções
    _fill_section('8a', quesitos_rte)
    _fill_section('8b', quesitos_rda)
    # 8c e 8d ficam vazios por enquanto (2ª reclamada e juízo)


# ── Geração do DOCX ────────────────────────────────────────────────────────────

def generate_checklist(numero_processo, posicao=None):
    """Gera checklist. posicao = ordem da perícia no dia (1, 2, 3...). Se None, não inclui no nome."""
    print(f"\n[CHECKLIST v2] Procurando processo: {numero_processo}")
    dados = load_processo(numero_processo)
    if dados is None:
        print(f"Erro: Processo não encontrado: {numero_processo}")
        return None

    print(f"Dados extraídos:")
    for k, v in dados.items():
        if v:
            print(f"   {k:20s}: {v}")

    # ── Preparar diretórios de trabalho ────────────────────────────────────────
    os.makedirs(WORK_DIR, exist_ok=True)
    safe_proc = re.sub(r'[^\w\-.]', '_', dados["proc_n"])
    work_docx = os.path.join(WORK_DIR, f"checklist_v2_{safe_proc}.docx")
    unpack_dir = os.path.join(WORK_DIR, f"unpacked_v2_{safe_proc}")
    if os.path.exists(unpack_dir):
        shutil.rmtree(unpack_dir, ignore_errors=True)

    shutil.copy2(TEMPLATE_PATH, work_docx)

    # ── Desempacotar ──────────────────────────────────────────────────────────
    try:
        _unpack_docx(work_docx, unpack_dir)
    except Exception as e:
        print(f"Erro ao desempacotar: {e}")
        return None

    # ── Editar XML ────────────────────────────────────────────────────────────
    doc_xml_path = os.path.join(unpack_dir, "word", "document.xml")
    tree = etree.parse(doc_xml_path)
    root = tree.getroot()

    tables = root.findall(f".//{w('tbl')}")
    if not tables:
        print("Erro: Nenhuma tabela encontrada no documento.")
        return None

    fill_template_v2(root, dados)

    # Preencher quesitos: T18 (seções 8a-8d) ou fallback body
    fill_quesitos_v2(root, dados)

    # Serializar de volta
    tree.write(doc_xml_path, xml_declaration=True, encoding="UTF-8", standalone=True)

    # ── Reempacotar ───────────────────────────────────────────────────────────
    # Nomenclatura: Posição - Data - Hora - Checklist - N.Processo.docx
    data_str = dados.get("data_pericia", "").replace("/", "-")
    hora_str = dados.get("hora_inicio", "")
    proc_str = dados.get("proc_n", numero_processo)
    if posicao and data_str and hora_str:
        output_filename = f"{posicao} - {data_str} - {hora_str} - Checklist - {proc_str}.docx"
    elif data_str and hora_str:
        output_filename = f"{data_str} - {hora_str} - Checklist - {proc_str}.docx"
    else:
        output_filename = f"CHECKLIST Proc. {proc_str}.docx"
    output_path = os.path.join(OUTPUT_DIR, output_filename)

    try:
        _pack_docx(unpack_dir, output_path, original_docx=work_docx)
    except Exception as e:
        print(f"Erro ao reempacotar: {e}")
        return None

    # Limpar trabalho temporário
    shutil.rmtree(unpack_dir, ignore_errors=True)
    try:
        os.remove(work_docx)
    except (PermissionError, OSError):
        pass  # arquivo temporário; não é crítico

    print(f"\nChecklist v2 gerado: {output_filename}")
    return output_path


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso:")
        print("  python3 gerar_checklist_v2.py <número_do_processo>")
        print("  python3 gerar_checklist_v2.py --listar")
        sys.exit(1)

    if sys.argv[1] == "--listar":
        df = list_processos()
        print(f"\n{'#':>4}  {'Processo':<35}  {'Reclamada':<40}  Data Perícia")
        print("-" * 100)
        for _, r in df.iterrows():
            data = fmt_date(r.get('Data', ''))
            print(f"       {str(r['Número do Processo']):<35}  {str(r['Reclamada'])[:40]:<40}  {data}")
        print(f"\nTotal: {len(df)} processos")
    else:
        numero = sys.argv[1]
        posicao = sys.argv[2] if len(sys.argv) > 2 else None
        path = generate_checklist(numero, posicao=posicao)
        if path:
            print(f"\nFicheiro guardado em: {path}")
