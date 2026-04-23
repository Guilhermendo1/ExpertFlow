#!/usr/bin/env python3
"""
================================================================================
MOTOR v6 - GERADOR DE PRÉ-LAUDOS (15 FASES)
================================================================================

Converte checklist em pré-laudo usando:
  - Template NEUTRO (LAUDO_TEMPLATE_NEUTRO_INS.docx) com [PLACEHOLDER] markers
  - Extrator v2 universal (extract_checklist_v2.py) para v1+v2 checklists
  - Adaptação de gênero baseado em nome do reclamante
  - Adaptação de singular/plural para "reclamada(s)"
  - Writeback de dados para Excel
  - Cleanup pós-pack (quesitos, ANEXO I)

USAGE:
  python3 gerar_pre_laudo_v6.py "path/to/checklist.docx"

EXEMPLO:
  cd "[workspace do perito]"
  python3 Motores/atual/laudo/gerar_pre_laudo_v6.py \
    "Checklist/CHECKLIST Proc. 1001913-63.2025.5.02.0221.docx"

ARQUIVOS NECESSÁRIOS:
  - Template: Templates/LAUDO_TEMPLATE_NEUTRO_INS.docx
  - Extrator: Motores/atual/laudo/extract_checklist_v2.py
  - Mapa de marcadores: Templates/MAPA_MARCADORES_TEMPLATE_NEUTRO.md
  - Scripts office: (detectado dinamicamente via glob)
  - Base de dados: (opcional) Dados/Base_Pericias.xlsx

OUTPUT:
  Pre_Laudos/Pre-Laudo_{processo}.docx

AS 15 FASES:

  1. EXTRACT - Lê checklist (auto-detecta v1 ou v2) + lê Excel data
  2. MERGE - Combina checklist + Excel (checklist tem prioridade)
  3. GENDER - Detecta gênero do reclamante
  4. TEMPLATE - Desempacota template neutro, replaces [MARKERS]
  5. ACTIVITIES - Escreve atividades, equipamentos, versão reclamada
  6. COMPANIONS - Preenche tabela de acompanhantes
  7. MEASUREMENTS - Preenche medições (ou "NÃO HÁ EXPOSIÇÃO")
  8. ANALYSIS - Marca insalubridade/periculosidade baseado em dados
  9. QUESITOS - Insere quesitos se disponível
  10. GENDER_ADAPT - Aplica substituições de gênero em todo documento
  11. RECLAMADAS_ADAPT - Adapta singular/plural referências
  12. PACK - Valida XML, empacota docx
  13. CLEANUP - Pós-pack cleanup via python-docx (quesitos, ANEXO I)
  14. WRITEBACK - Escreve dados extraídos de volta para Excel
  15. VERIFY - Validação final de qualidade

DEPENDÊNCIAS:
  - python-docx (pip install python-docx)
  - lxml (pip install lxml)
  - openpyxl (pip install openpyxl)
  - subprocess (acesso aos scripts office: unpack.py, pack.py)

NOTAS:
  - Template neutro usa [PLACEHOLDER] em vez de dados processo anterior
  - Extrator v2 retorna dict flat com auto-detecção de versão
  - Gênero é "feminino" por padrão no template (a Reclamante, a Autora)
  - Singular/plural "reclamada(s)" adaptado baseado em número de reclamadas
  - Quesitos cleanup é feito pós-pack via python-docx manipulation

================================================================================
"""

import os
import sys
import re
import json
import shutil
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, List, Tuple
from lxml import etree

try:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
except ImportError:
    print("Erro: python-docx não instalado. Execute: pip install python-docx")
    sys.exit(1)

try:
    from openpyxl import load_workbook
except ImportError:
    load_workbook = None

# Supabase client
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "database"))
try:
    from supabase_client import (
        get_processo as _sb_get_processo,
        upsert_pericia as _sb_upsert_pericia,
        update_processo_status as _sb_update_status,
        get_processo_id as _sb_get_processo_id,
        buscar_conhecimento as _sb_buscar_conhecimento,
        buscar_processos_similares as _sb_buscar_processos_similares,
    )
    _SUPABASE_AVAILABLE = True
except ImportError:
    _SUPABASE_AVAILABLE = False

# ============================================================================
# CONFIGURAÇÃO
# ============================================================================

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent  # SmartFlow root

# ─── Mapeamento de Perito → Pasta de Templates ──────────────────────────────
# Cada perito tem sua própria pasta em Templates/{Nome_Perito}/
# com 3 arquivos: *_INS.docx, *_PER.docx, *_INS_PER.docx
PERITO_TEMPLATE_MAP = {
    'Anna Paula Marsiglia': {
        'pasta': 'Anna_Paula',
        'prefixo': 'LAUDO_TEMPLATE_NEUTRO',
        # Templates v2 gerados pelo template_builder_v2:
        # 'prefixo': 'LAUDO_TEMPLATE_Anna_Paula_Marsiglia',
    },
    'Gilmara Fais': {
        'pasta': 'Gilmara_Fais',
        'prefixo': 'LAUDO_TEMPLATE_Gilmara_Fais',
    },
}
# Nota: para usar templates v2, alterar o prefixo acima.
# Templates v2 são gerados por: python3 template_builder_v2.py
DEFAULT_PERITO = 'Anna Paula Marsiglia'

# Templates — resolvidos dinamicamente por perito na fase 4
# Fallback para Anna Paula se perito não identificado
def _resolve_templates(perito_nome: str = None) -> Dict[str, Path]:
    """Resolve caminhos dos templates baseado no perito."""
    if not perito_nome:
        perito_nome = DEFAULT_PERITO

    config = PERITO_TEMPLATE_MAP.get(perito_nome)
    if not config:
        # Tentar match parcial (ex: "Anna Paula" → "Anna Paula Marsiglia")
        for nome, cfg in PERITO_TEMPLATE_MAP.items():
            if perito_nome.lower() in nome.lower() or nome.lower() in perito_nome.lower():
                config = cfg
                perito_nome = nome
                break
        if not config:
            # Tentar achar pasta de templates pelo nome normalizado
            pasta_nome = perito_nome.replace(' ', '_')
            template_dir = BASE_DIR / "Templates" / pasta_nome
            if template_dir.exists():
                # Detectar prefixo dos arquivos
                docx_files = list(template_dir.glob("LAUDO_TEMPLATE_*_INS.docx"))
                if docx_files:
                    prefixo = docx_files[0].stem.replace('_INS', '')
                    config = {'pasta': pasta_nome, 'prefixo': prefixo}
            if not config:
                print(f"  ⚠ Perito '{perito_nome}' sem templates — usando {DEFAULT_PERITO}")
                config = PERITO_TEMPLATE_MAP[DEFAULT_PERITO]
                perito_nome = DEFAULT_PERITO

    template_dir = BASE_DIR / "Templates" / config['pasta']
    prefixo = config['prefixo']

    return {
        'perito': perito_nome,
        'pasta': template_dir,
        "Insalubridade":                  template_dir / f"{prefixo}_INS.docx",
        "Periculosidade":                 template_dir / f"{prefixo}_PER.docx",
        "Insalubridade e Periculosidade": template_dir / f"{prefixo}_INS_PER.docx",
    }

OUTPUT_DIR = BASE_DIR / "Pre_Laudos"
RESULTS_JSON = BASE_DIR / "Dados" / "json" / "results.json"
BASE_PERICIAS = BASE_DIR / "Base_Pericias.xlsx"
EXTRACTOR_PATH = Path(__file__).resolve().parent / "extract_checklist_v2.py"

# Detectar scripts office (busca em múltiplos locais possíveis)
import glob as _glob
_pack_search_paths = [
    '/sessions/*/mnt/.skills/skills/docx/scripts/office/pack.py',
    str(Path.home() / '.claude/skills/*/docx/scripts/office/pack.py'),
    str(BASE_DIR / 'scripts/office/pack.py'),
]
_pack_candidates = []
for _pattern in _pack_search_paths:
    _pack_candidates = _glob.glob(_pattern)
    if _pack_candidates:
        break
OFFICE_SCRIPTS = Path(_pack_candidates[0]).parent if _pack_candidates else None

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

NS = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'v': 'urn:schemas-microsoft-com:vml',
    'o': 'urn:schemas-microsoft-com:office:office',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'pic': 'http://schemas.openxmlformats.org/drawingml/2006/picture',
}

# TABELA DE ADAPTAÇÃO DE GÊNERO
# Feminino → Masculino (se reclamante é homem)
GENDER_MAP = {
    # === Artigos definidos ===
    'a Reclamante': 'o Reclamante',
    'A Reclamante': 'O Reclamante',
    'a Autora': 'o Autor',
    'A Autora': 'O Autor',
    'a trabalhadora': 'o trabalhador',
    # === Preposição "de" + artigo ===
    'da Reclamante': 'do Reclamante',
    'da reclamante': 'do reclamante',
    'da Autora': 'do Autor',
    'da autora': 'do autor',
    'da trabalhadora': 'do trabalhador',
    # === Preposição "por" + artigo ===
    'pela Reclamante': 'pelo Reclamante',
    'pela reclamante': 'pelo reclamante',
    'pela Autora': 'pelo Autor',
    'pela autora': 'pelo autor',
    'pela trabalhadora': 'pelo trabalhador',
    # === Preposição "a" + artigo (crase) ===
    'à Reclamante': 'ao Reclamante',
    'à Autora': 'ao Autor',
}

# Nomes tipicamente femininos (APENAS nomes próprios, NÃO sobrenomes)
FEMININE_NAMES = {
    # -a (clássicos)
    'maria', 'carmen', 'ana', 'rosa', 'fernanda', 'patricia', 'sandra', 'claudia',
    'monica', 'carolina', 'gabriela', 'juliana', 'amanda', 'jessica', 'vanessa',
    'mariana', 'beatriz', 'gloria', 'conceicao', 'teresa', 'cristina', 'lucia',
    'adriana', 'simone', 'elaine', 'eliane', 'rosangela', 'aparecida', 'regina',
    'luciana', 'renata', 'viviane', 'fabiana', 'daniela', 'tatiana', 'priscila',
    'aline', 'natalia', 'camila', 'bruna', 'leticia', 'larissa', 'raquel',
    'denise', 'marta', 'sueli', 'sonia', 'vera', 'helena', 'janaina',
    'regiana', 'vitoria', 'tayna', 'josiane', 'naiane', 'solange', 'rose',
    'andrea', 'debora', 'luana', 'bianca', 'daiana', 'paloma', 'lidiane',
    'franciele', 'michele', 'michelle', 'gisele', 'giselle', 'isabela',
    'rafaela', 'carla', 'paula', 'luiza', 'milena', 'suzana', 'nathalia',
    'catarina', 'roberta', 'tania', 'marlene', 'irene', 'neide', 'ines',
    'flavia', 'silvia', 'celia', 'cleide', 'magda', 'edna', 'iara',
    'silvana', 'neura', 'quiteria', 'albertina', 'alzira', 'antonia',
    'belarmina', 'cicera', 'dulcileia', 'edinalva', 'edineusa', 'ginalva',
    'jucimara', 'josiara', 'mainara', 'josefa', 'mayara', 'miria',
    'poliana', 'sabrina', 'sangela', 'tabata', 'tabatha', 'vilma',
    'quezia', 'damabila', 'valdinea', 'vanecia', 'ivanilda',
    # -e (femininos)
    'emanuele', 'rikele', 'rosemere', 'noeme', 'clerice', 'daniele',
    'danielle', 'gabrielle', 'estefani', 'estefany', 'graziele',
    'deise', 'eliete', 'elisabete', 'eunice', 'gleice', 'joice',
    'luciene', 'monique', 'rosane', 'roselene', 'rosaline', 'suelen',
    'ariane', 'caroline', 'cristiane', 'fabiane', 'regiane', 'taciane',
    'mariane', 'juceliane', 'micheliane', 'claudinete', 'luzinete',
    'valdete', 'dayane', 'daysiane', 'deisiane', 'karolainy',
    'alenilde', 'leane', 'josiele', 'railane', 'crislane', 'erilane',
    # -i (femininos)
    'emili', 'ivani', 'sueli', 'mari', 'keli', 'rosi', 'danieli',
    'danielli', 'gislaini', 'livani', 'janainy', 'janiely', 'roseli',
    'marli', 'magali', 'katisilane',
    # -y (femininos)
    'kelly', 'gabrielly', 'nathaly', 'kimberly', 'emily', 'shirley', 'daisy',
    'emilly', 'arielly', 'halyce', 'kizzy', 'ruthellen',
    # -s (femininos)
    'lais', 'isis', 'iris', 'ines', 'agnes', 'dolores', 'thais', 'tamires',
    # terminações diversas
    'ingrid', 'jade', 'jaqueline', 'ester', 'leonor', 'lilian', 'lillian',
    'vivian', 'arly', 'cerize', 'emelin', 'thifany', 'monielle', 'roseani',
    'rosilania', 'hayad', 'tayla',
}

MASCULINE_NAMES = {
    # -o (clássicos)
    'joao', 'jose', 'carlos', 'francisco', 'paulo', 'marcelo', 'rafael', 'andre',
    'douglas', 'fabio', 'claudio', 'sergio', 'ricardo', 'antonio', 'manuel', 'luis',
    'miguel', 'jorge', 'alberto', 'armando', 'germano', 'guilherme', 'emerson',
    'alexandre', 'roberto', 'fernando', 'marcos', 'pedro', 'daniel', 'lucas',
    'gabriel', 'rodrigo', 'felipe', 'thiago', 'tiago', 'leandro', 'anderson',
    'bruno', 'diego', 'gustavo', 'eduardo', 'henrique', 'reginaldo', 'ronaldo',
    'wagner', 'wellington', 'willian', 'william', 'vitor', 'victor', 'alan',
    'ademir', 'adilson', 'adriano', 'agnaldo', 'ailton', 'aldo', 'valdeci',
    'danilo', 'fabiano', 'salomao', 'gilasio', 'jetro', 'kayque', 'caio',
    'matheus', 'murilo', 'nelson', 'oscar', 'raimundo', 'sebastiao', 'vicente',
    'valter', 'walter', 'edson', 'edison', 'nilson', 'wilson', 'cleber',
    'everton', 'jefferson', 'jeferson', 'robson', 'jackson', 'hudson',
    'vinicius', 'vinicios', 'elanio', 'erlanio', 'italo', 'romario',
    'rodolfo', 'flavio', 'silvio', 'luciano', 'mauricio', 'otavio',
    'adeilson', 'ademilson', 'edenilton', 'edelson', 'humberto',
    'celio', 'celso', 'cesar', 'cassio', 'mario', 'deivid',
    # -r (masculinos)
    'gilmar', 'valdemar', 'ademar', 'dagmar', 'edimar', 'elimar', 'itamar',
    'lamar', 'osmar', 'vanderlei', 'artur', 'arthur', 'heitor', 'hector',
    'valmir', 'elcimar', 'leidimar',
    # -n (masculinos)
    'ueliton', 'weliton', 'welliton', 'eliton', 'djalma', 'iran', 'renan',
    'luan', 'juan', 'brian', 'alan', 'allan', 'nelson', 'nilton', 'milton',
    'hamilton', 'washington', 'lincon', 'abraao', 'leon', 'ryan',
    # -i (masculinos)
    'sidinei', 'sidnei', 'valdeci', 'valdinei', 'ednei', 'davi',
    'aldinei', 'ronei', 'valnei',
    # -e (masculinos)
    'jose', 'felipe', 'guilherme', 'henrique', 'jorge', 'filipe',
    'andré', 'geovane', 'wallace', 'donizete',
    # -s (masculinos)
    'lucas', 'mateus', 'matheus', 'moises', 'ulisses', 'carlos', 'marcos',
    'rubens', 'denis', 'charles', 'jonatas', 'esdras', 'adonias',
    # nomes estrangeiros e variantes
    'alex', 'andrew', 'andrey', 'frank', 'francis', 'kevin', 'kennedy',
    'richard', 'samuel', 'sidney', 'wesley', 'yan', 'ivan', 'voltaire',
    'rene', 'abel', 'ageu', 'eliseu', 'manoel', 'joaquim', 'jonathan',
    'erick', 'erik', 'denny', 'cauan', 'kauan', 'kaua', 'gilvan',
    'geovani', 'geovany', 'guthemberg', 'herivan', 'dayvid', 'devid',
    'edivan', 'edvan', 'dimy', 'diogenys', 'euller', 'elyu', 'jovenil',
    'maikon', 'maycon', 'maylon', 'melck', 'rober', 'uilian', 'uarlei',
    'valteir', 'willame', 'wisley', 'andeer', 'philis', 'igle',
    'jhonata', 'weberton', 'weverton', 'lailton', 'ewerthon',
    'ranailton', 'jadeilson', 'jadson', 'jhonatan', 'misael', 'mizael',
    'natanael', 'neilton', 'perisvaldo', 'erisvaldo', 'erivaldo',
    'josivaldo', 'ivanildo', 'clodoaldo', 'everaldo', 'evanil',
    'alevi', 'edmar', 'elió', 'elio', 'igor',
}

# Sufixos tipicamente masculinos no português brasileiro
MASCULINE_SUFFIXES = {'son', 'ton', 'mar', 'val', 'iel', 'ael'}
# Sufixos tipicamente femininos
FEMININE_SUFFIXES = {'ane', 'ene', 'ine', 'ele', 'ile'}

# ============================================================================
# IMPORTAR EXTRATOR V2
# ============================================================================

# Importar extract_checklist_v2 dinamicamente
sys.path.insert(0, str(EXTRACTOR_PATH.parent))
try:
    from extract_checklist_v2 import extract_checklist
except ImportError:
    print(f"Erro: não foi possível importar extract_checklist_v2 de {EXTRACTOR_PATH.parent}")
    sys.exit(1)


# ============================================================================
# CLASSE MANIPULADOR XML
# ============================================================================

class XMLEditor:
    """Editor de XML .docx via lxml"""

    def __init__(self, unpacked_dir: Path):
        self.unpacked = unpacked_dir
        self.doc_xml = unpacked_dir / "word" / "document.xml"
        self.root = None
        self._load()

    def _load(self):
        """Carrega XML"""
        if not self.doc_xml.exists():
            raise FileNotFoundError(f"document.xml não encontrado em {self.unpacked}")

        tree = etree.parse(str(self.doc_xml))
        self.root = tree.getroot()

    def save(self):
        """Salva XML"""
        tree = etree.ElementTree(self.root)
        tree.write(
            str(self.doc_xml),
            encoding='utf-8',
            xml_declaration=True,
            pretty_print=True
        )

    def find_text_elements(self, search_text: str, partial: bool = False) -> List:
        """Encontra elementos <w:t> contendo o texto"""
        results = []
        for elem in self.root.iter(f'{W}t'):
            if elem.text:
                if partial:
                    if search_text in elem.text:
                        results.append(elem)
                else:
                    if elem.text.strip() == search_text.strip():
                        results.append(elem)
        return results

    def replace_text(self, old_text: str, new_text: str, partial: bool = True) -> int:
        """Substitui texto em elementos <w:t>. Default partial=True para marcadores inline."""
        count = 0
        elems = self.find_text_elements(old_text, partial=partial)
        for elem in elems:
            if partial:
                elem.text = elem.text.replace(old_text, new_text)
            else:
                elem.text = new_text
            count += 1
        return count

    def find_paragraph_containing(self, search_text: str) -> List:
        """Encontra paragrafos contendo o texto"""
        results = []
        for para in self.root.iter(f'{W}p'):
            para_text = ''.join([t.text or '' for t in para.iter(f'{W}t')])
            if search_text in para_text:
                results.append(para)
        return results

    def find_table_rows_by_text(self, search_text: str) -> List:
        """Encontra linhas de tabela contendo o texto"""
        results = []
        for row in self.root.iter(f'{W}tr'):
            row_text = ''.join([t.text or '' for t in row.iter(f'{W}t')])
            if search_text in row_text:
                results.append(row)
        return results

    def remove_table_row(self, row_elem):
        """Remove uma linha <w:tr> do documento"""
        parent = row_elem.getparent()
        if parent is not None:
            parent.remove(row_elem)


# ============================================================================
# FUNÇÕES AUXILIARES
# ============================================================================

def _normalize_accents(text: str) -> str:
    """Remove acentos para comparação (José → jose, Elió → elio)."""
    import unicodedata
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


def detect_gender(name: str) -> str:
    """
    Detecta gênero baseado no nome do reclamante.

    Estratégia (em ordem de prioridade):
    1. Primeiro nome em lista de nomes conhecidos → definitivo
    2. Primeiro nome termina em -o/-a → forte sinal (NÃO consulta segundo nome)
    3. Sufixos morfológicos do primeiro nome (son, ton, ane, ene...)
    4. Segundo nome em lista de nomes conhecidos → sinal fraco
    5. Padrão: feminino (template padrão)

    Returns:
        "M" para masculino, "F" para feminino
    """
    if not name:
        return "F"  # padrão

    name_lower = _normalize_accents(name.lower().strip())
    words = [re.sub(r'[^\w]', '', w) for w in name_lower.split()]
    # Filtrar preposições comuns
    skip_words = {'de', 'da', 'do', 'das', 'dos', 'e'}
    significant = [w for w in words if w and w not in skip_words]

    if not significant:
        return "F"

    # 1. Verificar primeiro nome nas listas (match exato — mais confiável)
    first = significant[0]
    if first in MASCULINE_NAMES:
        return "M"
    if first in FEMININE_NAMES:
        return "F"

    # 2. Terminação -o/-a do primeiro nome (forte sinal morfológico)
    #    Prioridade sobre segundo nome para evitar "Silvana Washington" → M
    if first.endswith('o'):
        return "M"
    if first.endswith('a'):
        return "F"

    # 3. Sufixos morfológicos do primeiro nome (ex: -son, -ton → M; -ane, -ene → F)
    for suf in MASCULINE_SUFFIXES:
        if first.endswith(suf):
            return "M"
    for suf in FEMININE_SUFFIXES:
        if first.endswith(suf):
            return "F"

    # 4. Segundo nome em listas (sinal mais fraco, só usado quando primeiro é ambíguo)
    if len(significant) > 1:
        second = significant[1]
        if second in MASCULINE_NAMES:
            return "M"
        if second in FEMININE_NAMES:
            return "F"

    return "F"  # padrão


def capitalize_name(name: str) -> str:
    """Capitaliza nome próprio (cada palavra)"""
    return ' '.join(w.capitalize() for w in name.split())


def uppercase_name(name: str) -> str:
    """Converte nome para MAIÚSCULAS"""
    return name.upper()


def format_month_name(month_num: str) -> str:
    """Converte número do mês para nome (português)"""
    months = {
        '01': 'janeiro', '02': 'fevereiro', '03': 'março', '04': 'abril',
        '05': 'maio', '06': 'junho', '07': 'julho', '08': 'agosto',
        '09': 'setembro', '10': 'outubro', '11': 'novembro', '12': 'dezembro'
    }
    return months.get(month_num.zfill(2), '')


def clean_vara_prefix(vara: str) -> str:
    """Remove prefixo de vara (ex: 'AJUDE 4.0' → '4.0')"""
    # Patterns comuns de vara
    patterns = [
        r'^[A-Z\s]+\s*(\d+\.?\d*)',  # "AJUDE 4.0" → "4.0"
        r'^[A-Z]{2,}\s+(\S+)',        # "TRT 15" → "15"
    ]
    for pattern in patterns:
        m = re.search(pattern, vara.upper())
        if m:
            return m.group(1).strip()
    return vara.strip()


def count_reclamadas(recda1: str, recda2: str, recda3: str) -> int:
    """Conta número de reclamadas informadas"""
    count = 0
    if recda1 and recda1.strip():
        count += 1
    if recda2 and recda2.strip():
        count += 1
    if recda3 and recda3.strip():
        count += 1
    return count


def clean_quesitos(text: str) -> str:
    """Limpa quesitos (remove números, bullets, asteriscos)"""
    # Remove bullets/numbers no início
    text = re.sub(r'^[\d\.\)\-\*\s]+', '', text, flags=re.MULTILINE)
    # Remove asteriscos
    text = re.sub(r'\*+', '', text)
    # Remove linhas em branco extras
    text = '\n'.join(line.strip() for line in text.split('\n') if line.strip())
    return text.strip()


# ============================================================================
# FASE 1: EXTRACT - Lê checklist + Excel
# ============================================================================

def fase_1_extract(checklist_path: str) -> Dict:
    """Extrai dados do checklist usando extract_checklist_v2"""
    print("\n[FASE 1] EXTRACT - Lendo checklist...")

    try:
        dados = extract_checklist(checklist_path)
        print(f"  ✓ Processo: {dados.get('processo', 'N/A')}")
        print(f"  ✓ Reclamante: {dados.get('reclamante', 'N/A')}")
        print(f"  ✓ Acompanhantes: {len(dados.get('acompanhantes', []))} pessoa(s)")
        print(f"  ✓ Atividades: {len(dados.get('atividades', []))} linha(s)")
        return dados
    except Exception as e:
        print(f"  ✗ Erro ao extrair: {e}")
        raise


# ============================================================================
# FASE 2: MERGE - Combina checklist + Excel (opcional)
# ============================================================================

def fase_2_merge(dados_checklist: Dict) -> Dict:
    """
    Mescla dados do checklist com dados da Base_Pericias.xlsx (se existir).

    REGRA DE PRIORIDADE:
    1. Start with Excel data as base (para campos como CNPJ, Ramo de Atividade)
    2. Overlay checklist data (checklist wins para campos confirmedos em campo)
    3. Para campos que existem em AMBOS: checklist vence (foi confirmado pelo perito)
    4. Para campos só em Excel: mantém Excel
    5. Para campos só em checklist: mantém checklist

    CAMPOS CHECKLIST (confirmados em campo, têm prioridade):
      - cargo, endereco, reclamante, reclamada(s)
      - data, hora (da vistoria)
      - acompanhantes, atividades, equipamentos, epis
      - construcao, cobertura, piso, iluminacao, ventilacao, pe_direito, area
      - setor, localizacao, agentes_insalubres, agentes_perigosos

    CAMPOS EXCEL-ONLY (origem PDF, nunca sobrescritos):
      - CNPJ reclamada, Ramo de Atividade, etc.
    """
    print("\n[FASE 2] MERGE - Combinando dados checklist + Excel...")

    dados_excel = {}
    processo = dados_checklist.get('processo', '')

    # Tentar carregar dados do Supabase (prioridade) ou Excel (fallback)
    if _SUPABASE_AVAILABLE:
        try:
            proc_data = _sb_get_processo(processo)
            if proc_data:
                # Converter dados Supabase para formato compatível (headers Excel)
                for key, val in proc_data.items():
                    if val and not key.startswith("_") and key != "id":
                        dados_excel[key] = str(val).strip() if val else ""
                if proc_data.get('perito_responsavel'):
                    dados_excel['perito_responsavel'] = proc_data['perito_responsavel']
                    print(f"  ✓ Perito responsável: {dados_excel['perito_responsavel']}")
                print(f"  ✓ Dados Supabase carregados para processo {processo}")
        except Exception as e:
            print(f"  ⚠ Erro ao ler Supabase: {e}")
    elif load_workbook and BASE_PERICIAS.exists():
        try:
            wb = load_workbook(BASE_PERICIAS)
            ws = wb.active if 'Processos' not in wb.sheetnames else wb['Processos']
            headers = [c.value for c in ws[1]]
            proc_col_idx = None
            try:
                proc_col_idx = headers.index("Número do Processo") + 1
            except ValueError:
                pass
            if proc_col_idx:
                for row_idx in range(2, ws.max_row + 1):
                    cell_val = ws.cell(row=row_idx, column=proc_col_idx).value
                    if cell_val and str(cell_val).strip() == processo:
                        for col_idx, header in enumerate(headers, 1):
                            cell_val = ws.cell(row=row_idx, column=col_idx).value
                            if cell_val:
                                dados_excel[header] = str(cell_val).strip()
                        if 'Perito Responsável' in headers:
                            perito_col = headers.index('Perito Responsável') + 1
                            perito_val = ws.cell(row=row_idx, column=perito_col).value
                            if perito_val:
                                dados_excel['perito_responsavel'] = str(perito_val).strip()
                        print(f"  ✓ Dados Excel carregados para processo {processo}")
                        break
        except Exception as e:
            print(f"  ⚠ Erro ao ler Base_Pericias.xlsx: {e}")

    # MERGE: Excel como base, checklist sobrescreve
    dados_merged = {**dados_excel, **dados_checklist}

    # Log de origem dos campos principais
    fields_from_checklist = []
    fields_from_excel = []

    checklist_fields = {
        'cargo', 'endereco', 'reclamante', 'recda1', 'recda2', 'recda3',
        'data', 'hora', 'acompanhantes', 'atividades', 'equipamentos', 'epis',
        'construcao', 'cobertura', 'piso', 'iluminacao', 'ventilacao',
        'pe_direito', 'area', 'setor', 'setor_local', 'localizacao',
        'agentes_insalubres', 'agentes_perigosos', 'admissao', 'demissao'
    }

    for key in dados_checklist.keys():
        if key in checklist_fields and dados_checklist.get(key):
            fields_from_checklist.append(key)

    for key in dados_excel.keys():
        if key not in dados_checklist or not dados_checklist.get(key):
            if key not in checklist_fields:
                fields_from_excel.append(key)

    # Logging
    if fields_from_checklist:
        print(f"  ✓ Checklist (confirmado em campo): {', '.join(fields_from_checklist[:4])}" +
              (f" (+{len(fields_from_checklist) - 4})" if len(fields_from_checklist) > 4 else ""))

    if fields_from_excel:
        print(f"  ✓ Excel (extraído PDF): {', '.join(fields_from_excel[:4])}" +
              (f" (+{len(fields_from_excel) - 4})" if len(fields_from_excel) > 4 else ""))

    # Validação: nunca deixar Excel sobrescrever checklist
    for key in checklist_fields:
        if key in dados_checklist and dados_checklist[key]:
            # Checklist tem prioridade absoluta
            dados_merged[key] = dados_checklist[key]

    print(f"  ✓ Merge concluído ({len(fields_from_checklist)} de checklist, "
          f"{len(fields_from_excel)} de Excel)")

    return dados_merged


# ============================================================================
# FASE 2.5: KNOWLEDGE - Busca contexto na base de conhecimento (semântica)
# ============================================================================

def fase_2_5_knowledge(dados: Dict) -> Dict:
    """
    Busca laudos de referência e NRs relevantes na base de conhecimento vetorial.
    Enriquece o dict 'dados' com contexto para as fases seguintes.

    Adiciona ao dados:
      - _laudos_referencia: lista de trechos de laudos similares
      - _nrs_relevantes: lista de trechos de NRs aplicáveis
      - _contexto_conhecimento: texto consolidado para uso na análise
    """
    print("\n[FASE 2.5] KNOWLEDGE - Buscando contexto na base de conhecimento...")

    if not _SUPABASE_AVAILABLE:
        print("  ⚠ Supabase não disponível — pulando busca semântica")
        return dados

    try:
        # ---------- Montar query inteligente a partir dos dados do processo ----------
        partes_query = []

        # Cargo/atividades (central para determinar exposição)
        cargo = dados.get('cargo', '') or dados.get('cargo2', '')
        if cargo:
            partes_query.append(cargo)

        # Atividades descritas
        atividades = dados.get('atividades', '')
        if atividades:
            if isinstance(atividades, list):
                atividades = ' '.join(str(a) for a in atividades)
            # Pegar primeiros 200 chars para não poluir a query
            partes_query.append(str(atividades)[:200])

        # Agentes insalubres/perigosos
        insal = dados.get('insal', '') or dados.get('insalubridade_analise', '')
        if insal:
            partes_query.append(f"insalubridade {insal}")

        peric = dados.get('peric', '') or dados.get('periculosidade_analise', '')
        if peric:
            partes_query.append(f"periculosidade {peric}")

        # Setor/local
        setor = dados.get('setor', '') or dados.get('setor_local', '')
        if setor:
            partes_query.append(setor)

        # Ramo de atividade da reclamada
        ramo = dados.get('ramo_atividade', '') or dados.get('Ramo de Atividade', '')
        if ramo:
            partes_query.append(ramo)

        if not partes_query:
            print("  ⚠ Dados insuficientes para busca semântica — pulando")
            return dados

        query_text = ' | '.join(partes_query)
        print(f"  → Query: {query_text[:100]}...")

        # ---------- Buscar laudos de referência similares ----------
        laudos_ref = []
        try:
            laudos_ref = _sb_buscar_conhecimento(
                query=query_text,
                tipo='laudo_referencia',
                top_k=3,
                threshold=0.35
            ) or []
            if laudos_ref:
                print(f"  ✓ {len(laudos_ref)} laudos de referência encontrados")
                for i, doc in enumerate(laudos_ref[:3]):
                    sim = doc.get('similarity', 0)
                    titulo = doc.get('titulo', 'sem título')[:60]
                    print(f"    [{i+1}] {titulo} (sim: {sim:.2f})")
        except Exception as e:
            print(f"  ⚠ Erro na busca de laudos: {e}")

        # ---------- Buscar NRs relevantes ----------
        nrs_ref = []
        try:
            nrs_ref = _sb_buscar_conhecimento(
                query=query_text,
                tipo='norma_regulamentadora',
                top_k=3,
                threshold=0.35
            ) or []
            if nrs_ref:
                print(f"  ✓ {len(nrs_ref)} trechos de NRs encontrados")
                for i, doc in enumerate(nrs_ref[:3]):
                    sim = doc.get('similarity', 0)
                    titulo = doc.get('titulo', 'sem título')[:60]
                    print(f"    [{i+1}] {titulo} (sim: {sim:.2f})")
        except Exception as e:
            print(f"  ⚠ Erro na busca de NRs: {e}")

        # ---------- Buscar guias/boas práticas ----------
        guias_ref = []
        try:
            guias_ref = _sb_buscar_conhecimento(
                query=query_text,
                tipo='guia',
                top_k=2,
                threshold=0.35
            ) or []
            if guias_ref:
                print(f"  ✓ {len(guias_ref)} guias/boas práticas encontrados")
        except Exception as e:
            pass  # guias são opcionais

        # ---------- Buscar casos similares (processos passados) ----------
        casos_similares = []
        numero_processo = dados.get('processo', '') or dados.get('numero_processo', '')
        try:
            casos_similares = _sb_buscar_processos_similares(
                query=query_text,
                numero_processo_excluir=numero_processo,
                top_k=3,
                threshold=0.35
            ) or []
            if casos_similares:
                print(f"  ✓ {len(casos_similares)} casos similares encontrados")
                for i, caso in enumerate(casos_similares[:3]):
                    sim = caso.get('similarity', 0)
                    num = caso.get('numero_processo', '?')
                    print(f"    [{i+1}] Processo {num} (sim: {sim:.2f})")
        except Exception as e:
            print(f"  ⚠ Erro na busca de casos similares: {e}")

        # ---------- Consolidar contexto ----------
        contexto_partes = []

        if laudos_ref:
            contexto_partes.append("=== LAUDOS DE REFERÊNCIA SIMILARES ===")
            for doc in laudos_ref:
                conteudo = doc.get('conteudo', '')[:500]
                contexto_partes.append(f"[{doc.get('titulo', '')}]\n{conteudo}\n")

        if nrs_ref:
            contexto_partes.append("=== NORMAS REGULAMENTADORAS APLICÁVEIS ===")
            for doc in nrs_ref:
                conteudo = doc.get('conteudo', '')[:500]
                contexto_partes.append(f"[{doc.get('titulo', '')}]\n{conteudo}\n")

        if guias_ref:
            contexto_partes.append("=== GUIAS E BOAS PRÁTICAS ===")
            for doc in guias_ref:
                conteudo = doc.get('conteudo', '')[:300]
                contexto_partes.append(f"[{doc.get('titulo', '')}]\n{conteudo}\n")

        if casos_similares:
            contexto_partes.append("=== CASOS SIMILARES (PROCESSOS PASSADOS) ===")
            for caso in casos_similares:
                num = caso.get('numero_processo', '?')
                conteudo = caso.get('conteudo', '')[:400]
                sim = caso.get('similarity', 0)
                contexto_partes.append(f"[Processo {num} | sim: {sim:.2f}]\n{conteudo}\n")

        # Adicionar ao dados
        dados['_laudos_referencia'] = laudos_ref
        dados['_nrs_relevantes'] = nrs_ref
        dados['_guias_referencia'] = guias_ref
        dados['_casos_similares'] = casos_similares
        dados['_contexto_conhecimento'] = '\n'.join(contexto_partes)

        total = len(laudos_ref) + len(nrs_ref) + len(guias_ref) + len(casos_similares)
        print(f"  ✓ Contexto consolidado: {total} documentos, "
              f"{len(dados['_contexto_conhecimento'])} chars")

    except Exception as e:
        print(f"  ⚠ Erro geral na busca semântica: {e}")
        dados['_laudos_referencia'] = []
        dados['_nrs_relevantes'] = []
        dados['_guias_referencia'] = []
        dados['_casos_similares'] = []
        dados['_contexto_conhecimento'] = ''

    return dados


# ============================================================================
# FASE 3: GENDER - Detecta gênero do reclamante
# ============================================================================

def fase_3_gender(dados: Dict) -> Tuple[Dict, str]:
    """Detecta gênero e prepara mapa de substituições"""
    print("\n[FASE 3] GENDER - Detectando gênero...")

    reclamante = dados.get('reclamante', '')
    gender = detect_gender(reclamante)

    print(f"  ✓ Reclamante: {reclamante}")
    print(f"  ✓ Gênero detectado: {'Masculino' if gender == 'M' else 'Feminino'}")

    return dados, gender


# ============================================================================
# FASE 4: TEMPLATE - Desempacota e substitui [MARKERS]
# ============================================================================

def select_template(dados: Dict, perito: str = None) -> Path:
    """
    Seleciona o template correto baseado no perito e no tipo de pedido.
    1. Identifica perito: argumento CLI > dados['perito_responsavel'] > DEFAULT_PERITO
    2. Resolve templates do perito via _resolve_templates()
    3. Seleciona INS, PER ou INS+PER baseado no pedido
    """
    # Identificar perito
    perito_nome = perito or dados.get('perito_responsavel', '') or DEFAULT_PERITO
    templates = _resolve_templates(perito_nome)
    perito_final = templates['perito']

    # Identificar tipo de pedido
    insal = dados.get('insal', '') or dados.get('insalubridade', '') or ''
    peric = dados.get('peric', '') or dados.get('periculosidade', '') or ''
    pedido = dados.get('pedido', '') or ''

    has_ins = bool(insal.strip()) or 'insalubridade' in pedido.lower()
    has_per = bool(peric.strip()) or 'periculosidade' in pedido.lower()

    if has_ins and has_per:
        key = "Insalubridade e Periculosidade"
    elif has_per:
        key = "Periculosidade"
    else:
        key = "Insalubridade"  # default

    template = templates.get(key, templates["Insalubridade"])

    # Fallback: se o template específico não existir, usar INS
    if not template.exists():
        print(f"  ⚠ Template '{key}' não encontrado ({template.name}), usando INS")
        template = templates["Insalubridade"]

    print(f"  Perito: {perito_final}")
    print(f"  Pedido detectado: {key}")
    print(f"  Template: {template.name}")
    return template


def fase_4_template(dados: Dict, gender: str, work_dir: Path, perito: str = None) -> XMLEditor:
    """
    Desempacota template do perito e substitui todos os [MARKER] com valores reais.
    Seleciona automaticamente INS, PER ou INS+PER baseado no pedido.
    O perito é identificado por: argumento CLI > Base_Pericias.xlsx > DEFAULT_PERITO.
    """
    print("\n[FASE 4] TEMPLATE - Selecionando e desempacotando template...")

    # Selecionar template correto (perito-aware)
    template_path = select_template(dados, perito=perito)

    if not template_path.exists():
        raise FileNotFoundError(f"Template não encontrado: {template_path}")

    # Copiar template para diretório de trabalho
    template_copy = work_dir / "template.docx"
    shutil.copy(template_path, template_copy)

    # Desempacotar
    unpack_dir = work_dir / "unpack"
    unpack_dir.mkdir(exist_ok=True)

    if OFFICE_SCRIPTS:
        unpack_script = OFFICE_SCRIPTS / "unpack.py"
        subprocess.run([sys.executable, str(unpack_script), str(template_copy), str(unpack_dir)], check=True)
    else:
        # Fallback: usar python-docx para desempacotar
        import zipfile
        with zipfile.ZipFile(template_copy, 'r') as z:
            z.extractall(unpack_dir)

    # Editar XML
    editor = XMLEditor(unpack_dir)

    # ========== MARCADORES DO PERITO (Supabase) ==========
    perito_nome_final = dados.get('perito_responsavel', '') or perito or DEFAULT_PERITO
    perito_data = None
    try:
        sys.path.insert(0, str(Path(__file__).parent.parent / 'database'))
        from supabase_client import get_perito
        perito_data = get_perito(perito_nome_final)
        if perito_data:
            print(f"  ✓ Dados do perito carregados do Supabase: {perito_data.get('nome')}")
    except Exception as e:
        print(f"  ⚠ Supabase indisponível para perito: {e}")

    if perito_data:
        editor.replace_text('[PERITO_NOME]', perito_data.get('nome_completo') or perito_data.get('nome', ''))
        editor.replace_text('[PERITO_REGISTRO]', perito_data.get('crea', ''))
        editor.replace_text('[PERITO_CONSELHO]', perito_data.get('conselho', 'CREA'))
        editor.replace_text('[PERITO_FORMACAO]', perito_data.get('formacao', ''))
        editor.replace_text('[PERITO_TITULO]', perito_data.get('titulo', ''))
        editor.replace_text('[ASSINATURA_CIDADE]', perito_data.get('assinatura_cidade', ''))

        # TRT — priorizar do processo, fallback do perito
        trt = dados.get('Região TRT', '') or dados.get('regiao_trt', '') or perito_data.get('trt_padrao', '')
        if trt:
            editor.replace_text('[TRT]', trt)

        # Honorários
        hora_val = perito_data.get('honorarios_hora')
        horas_padrao = perito_data.get('honorarios_horas_padrao', 28)
        if hora_val:
            editor.replace_text('[HONORARIOS_HORA]', f'R$ {hora_val:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.'))
            total = float(hora_val) * int(horas_padrao)
            editor.replace_text('[HONORARIOS_TOTAL]', f'R$ {total:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.'))

    # ========== MARCADORES PROCESSÚAIS ==========
    editor.replace_text('[NUMERO_PROCESSO]', dados.get('processo', ''))
    editor.replace_text('[RECLAMANTE_UPPER]', uppercase_name(dados.get('reclamante', '')))
    editor.replace_text('[RECLAMANTE]', capitalize_name(dados.get('reclamante', '')))

    recda1 = dados.get('recda1', '')
    recda2 = dados.get('recda2', '')
    recda3 = dados.get('recda3', '')

    if recda1:
        editor.replace_text('[1a_RECLAMADA_UPPER]', uppercase_name(recda1))
    if recda2:
        editor.replace_text('[2a_RECLAMADA_UPPER]', uppercase_name(recda2))
    if recda3:
        editor.replace_text('[3a_RECLAMADA_UPPER]', uppercase_name(recda3))

    # ========== DATAS E HORÁRIOS ==========
    data_vistoria = dados.get('data', '')
    if data_vistoria:
        editor.replace_text('[DATA_VISTORIA]', data_vistoria)

    hora = dados.get('hora', '')
    if hora:
        editor.replace_text('[HORA_VISTORIA]', hora)

    admissao = dados.get('admissao', '')
    if admissao:
        editor.replace_text('[DATA_ADMISSAO]', admissao)

    demissao = dados.get('demissao', '')
    if demissao:
        editor.replace_text('[DATA_DEMISSAO]', demissao)

    # Data de geração (hoje) — partial=True porque podem estar inline
    hoje = datetime.now()
    editor.replace_text('[DIA]', str(hoje.day), partial=True)
    editor.replace_text('[MES]', format_month_name(str(hoje.month).zfill(2)), partial=True)
    editor.replace_text('[ANO]', str(hoje.year), partial=True)

    # ========== VARA ==========
    vara = dados.get('Vara', '') or dados.get('vara', '')
    if vara:
        editor.replace_text('[VARA]', vara)
    editor.replace_text('[VARA_PREFIXO]', '')  # limpar prefixo (ex: "1º")

    # ========== SETOR ==========
    setor = dados.get('setor', '') or dados.get('setor_local', '')
    if setor:
        editor.replace_text('[SETOR]', setor)
    # Setores adicionais
    setor2 = dados.get('setor_2', '')
    setor3 = dados.get('setor_3', '')
    if setor2:
        editor.replace_text('[SETOR_2]', setor2)
    if setor3:
        editor.replace_text('[SETOR_3]', setor3)

    # ========== LOCAL E ENDEREÇO ==========
    local_vistoria = dados.get('setor_local', '') or dados.get('setor', '')
    if local_vistoria:
        editor.replace_text('[LOCAL_VISTORIA]', local_vistoria)

    endereco = dados.get('endereco', '') or dados.get('Endereço para Perícia', '')
    if endereco:
        editor.replace_text('[ENDERECO_COMPLETO]', endereco)

    # ========== CARGO E ATIVIDADES ==========
    cargo = dados.get('cargo', '')
    if cargo:
        editor.replace_text('[CARGO]', uppercase_name(cargo))

    # Atividades (parcialmente preenchidas aqui, detalhe na Fase 5)
    atividades = dados.get('atividades', [])
    atividades_text = ' '.join(atividades[:3]) if atividades else ''
    if atividades_text:
        editor.replace_text('[DESCRICAO_ATIVIDADES_P1]', atividades_text)

    # ========== EQUIPAMENTOS ==========
    equipamentos = dados.get('equipamentos', [])
    epis = dados.get('epis', [])
    equip_text = ', '.join(equipamentos + epis) if (equipamentos or epis) else ''
    if equip_text:
        editor.replace_text('[EQUIPAMENTOS_UTILIZADOS]', equip_text)

    # ========== ACOMPANHANTES (preenchido na Fase 6) ==========
    # Aqui apenas marca como placeholders vazios

    # ========== MEDIÇÕES ==========
    medicoes = dados.get('insalubridade_analise', [])
    for med in medicoes:
        agente = med.get('agente', '')
        if 'RUÍDO' in agente.upper() or 'RUIDO' in agente.upper():
            valor = med.get('medicao', 'NÃO HÁ EXPOSIÇÃO')
            editor.replace_text('[VALOR_RUIDO]', valor)
        elif 'CALOR' in agente.upper():
            valor = med.get('medicao', 'NÃO HÁ EXPOSIÇÃO')
            editor.replace_text('[VALOR_CALOR]', valor)

    # ========== RAMO DE ATIVIDADE ==========
    # Deixar como placeholder se não houver dados

    # Salvar XML editado
    editor.save()

    print(f"  ✓ Template desempacotado e marcadores substituidoS")

    return editor


# ============================================================================
# FASE 5: ACTIVITIES - Escreve atividades, equipamentos, versão reclamada
# ============================================================================

def fase_5_activities(editor: XMLEditor, dados: Dict):
    """Preenche seção de atividades com detalhes do checklist"""
    print("\n[FASE 5] ACTIVITIES - Escrevendo atividades...")

    atividades = dados.get('atividades', [])
    versao_reclamada = dados.get('versao_reclamada', [])
    equipamentos = dados.get('equipamentos', [])

    # Atividades em 3 parágrafos se houver
    if len(atividades) >= 1:
        editor.replace_text('[DESCRICAO_ATIVIDADES_P1]', atividades[0])
    if len(atividades) >= 2:
        editor.replace_text('[DESCRICAO_ATIVIDADES_P2]', atividades[1])
    if len(atividades) >= 3:
        editor.replace_text('[DESCRICAO_ATIVIDADES_P3]', atividades[2])

    # Versão reclamada
    if versao_reclamada:
        versao_text = ' '.join(versao_reclamada[:2])
        editor.replace_text('[VERSAO_RECLAMADA]', versao_text)

    print(f"  ✓ Atividades preenchidas")


# ============================================================================
# FASE 6: COMPANIONS - Preenche tabela de acompanhantes
# ============================================================================

def fase_6_companions(editor: XMLEditor, dados: Dict):
    """Preenche tabela de acompanhantes"""
    print("\n[FASE 6] COMPANIONS - Preenchendo acompanhantes...")

    acompanhantes = dados.get('acompanhantes', [])
    reclamante = dados.get('reclamante', '')

    # Slot 0: Reclamante
    if reclamante:
        editor.replace_text('[ACOMPANHANTE_1]', capitalize_name(reclamante))
        editor.replace_text('[FUNCAO_ACOMPANHANTE_1]', 'Própria Reclamante')

    # Slots 1-4: Acompanhantes
    for idx, acomp in enumerate(acompanhantes[:4]):
        slot = idx + 2  # começa em 2 (após reclamante)
        nome = acomp.get('nome', '')
        funcao = acomp.get('funcao', '')

        if nome:
            editor.replace_text(f'[ACOMPANHANTE_{slot}]', capitalize_name(nome))
        if funcao:
            editor.replace_text(f'[FUNCAO_ACOMPANHANTE_{slot}]', funcao)

    print(f"  ✓ {len(acompanhantes)} acompanhante(s) preenchido(s)")


# ============================================================================
# FASE 7: MEASUREMENTS - Preenche medições
# ============================================================================

def fase_7_measurements(editor: XMLEditor, dados: Dict):
    """Preenche medições ou marca como "NÃO HÁ EXPOSIÇÃO" """
    print("\n[FASE 7] MEASUREMENTS - Preenchendo medições...")

    insalubridade = dados.get('insalubridade_analise', [])

    ruido_encontrado = False
    calor_encontrado = False

    for analise in insalubridade:
        agente = analise.get('agente', '').upper()
        medicao = analise.get('medicao', '')

        if 'RUÍDO' in agente or 'RUIDO' in agente:
            if medicao:
                editor.replace_text('[VALOR_RUIDO]', medicao)
            ruido_encontrado = True

        elif 'CALOR' in agente or 'TEMPERATURA' in agente:
            if medicao:
                editor.replace_text('[VALOR_CALOR]', medicao)
            calor_encontrado = True

    # Se não encontrou, deixa padrão "NÃO HÁ EXPOSIÇÃO"
    if not ruido_encontrado:
        editor.replace_text('[VALOR_RUIDO]', 'NÃO HÁ EXPOSIÇÃO')
    if not calor_encontrado:
        editor.replace_text('[VALOR_CALOR]', 'NÃO HÁ EXPOSIÇÃO')

    print(f"  ✓ Medições preenchidas")


# ============================================================================
# FASE 8: ANALYSIS - Marca insalubridade/periculosidade
# ============================================================================

def fase_8_analysis(editor: XMLEditor, dados: Dict):
    """Marca seções de análise baseado em checklist + contexto semântico"""
    print("\n[FASE 8] ANALYSIS - Marcando análises...")

    insal = dados.get('insal', '').strip()
    peric = dados.get('peric', '').strip()

    # Determinar objetivo
    if insal and peric:
        objetivo = 'INSALUBRIDADE E PERICULOSIDADE'
    elif peric:
        objetivo = 'PERICULOSIDADE'
    else:
        objetivo = 'INSALUBRIDADE'

    # Substitui marcador de objetivo (se houver)
    editor.replace_text('[OBJETIVO]', objetivo)

    # Marca seções de análise (estas serão ajustadas pelo perito)
    if 'QUÍMICO' in insal.upper():
        editor.replace_text('[MARCADOR_QUIMICO]', '[REVISAR - QUÍMICO DETECTADO]')

    if 'BIOLÓGICO' in insal.upper():
        editor.replace_text('[MARCADOR_BIOLOGICO]', '[REVISAR - BIOLÓGICO DETECTADO]')

    # ─── ENRIQUECIMENTO VIA BASE DE CONHECIMENTO + CASOS SIMILARES ───
    nrs = dados.get('_nrs_relevantes', [])
    laudos_ref = dados.get('_laudos_referencia', [])
    casos_sim = dados.get('_casos_similares', [])

    if nrs or laudos_ref or casos_sim:
        notas = []
        if nrs:
            nr_titulos = [d.get('titulo', '') for d in nrs[:3]]
            notas.append(f"NRs aplicáveis: {', '.join(nr_titulos)}")
        if laudos_ref:
            ref_titulos = [d.get('titulo', '') for d in laudos_ref[:3]]
            notas.append(f"Laudos similares: {', '.join(ref_titulos)}")
        if casos_sim:
            caso_nums = [d.get('numero_processo', '?') for d in casos_sim[:3]]
            notas.append(f"Casos similares: {', '.join(caso_nums)}")

        nota_texto = ' | '.join(notas)
        editor.replace_text('[REFERENCIAS_CONHECIMENTO]', nota_texto)
        print(f"  ✓ Contexto inserido ({len(nrs)} NRs, {len(laudos_ref)} laudos, {len(casos_sim)} casos)")
    else:
        editor.replace_text('[REFERENCIAS_CONHECIMENTO]', '')

    print(f"  ✓ Análise marcada ({objetivo})")


# ============================================================================
# FASE 9: QUESITOS - Insere quesitos se disponível
# ============================================================================

def fase_9_quesitos(editor: XMLEditor, dados: Dict):
    """Insere quesitos se disponível no checklist"""
    print("\n[FASE 9] QUESITOS - Preenchendo quesitos...")

    quesitos_reclamante = dados.get('quesitos_reclamante', [])
    quesitos_1reclamada = dados.get('quesitos_1reclamada', [])

    if quesitos_reclamante:
        texto = '\n'.join(clean_quesitos(q) for q in quesitos_reclamante)
        editor.replace_text('[INSERIR QUESITOS DA RECLAMANTE]', texto)

    if quesitos_1reclamada:
        texto = '\n'.join(clean_quesitos(q) for q in quesitos_1reclamada)
        editor.replace_text('[INSERIR QUESITOS DA RECLAMADA]', texto)

    print(f"  ✓ Quesitos preenchidos")


# ============================================================================
# FASE 10: GENDER_ADAPT - Aplica adaptação de gênero
# ============================================================================

def fase_10_gender_adapt(editor: XMLEditor, gender: str):
    """Aplica substituições de gênero se reclamante é masculino"""
    print("\n[FASE 10] GENDER_ADAPT - Aplicando adaptação de gênero...")

    if gender == "M":
        # Converte de feminino para masculino usando GENDER_MAP global
        for old, new in GENDER_MAP.items():
            count = editor.replace_text(old, new, partial=True)
            if count > 0:
                print(f"  ✓ '{old}' → '{new}' ({count}x)")

    print(f"  ✓ Gênero adaptado ({'Masculino' if gender == 'M' else 'Feminino'})")


# ============================================================================
# FASE 11: RECLAMADAS_ADAPT - Adapta singular/plural
# ============================================================================

def fase_11_reclamadas_adapt(editor: XMLEditor, dados: Dict):
    """Adapta referências singular/plural de "reclamada(s)" baseado no número"""
    print("\n[FASE 11] RECLAMADAS_ADAPT - Adaptando singular/plural...")

    recda1 = dados.get('recda1', '')
    recda2 = dados.get('recda2', '')
    recda3 = dados.get('recda3', '')

    num_reclamadas = count_reclamadas(recda1, recda2, recda3)

    if num_reclamadas == 1:
        # Singular
        editor.replace_text('reclamada(s)', 'reclamada', partial=True)
        editor.replace_text('Reclamada(s)', 'Reclamada', partial=True)
    else:
        # Plural
        editor.replace_text('reclamada(s)', 'reclamadas', partial=True)
        editor.replace_text('Reclamada(s)', 'Reclamadas', partial=True)

    print(f"  ✓ {num_reclamadas} reclamada(s) - adaptado singular/plural")


# ============================================================================
# FASE 12: PACK - Valida XML e empacota docx
# ============================================================================

def fase_12_pack(editor: XMLEditor, dados: Dict, output_path: Path) -> Path:
    """Empacota documento XML de volta para .docx"""
    print("\n[FASE 12] PACK - Empacotando docx...")

    # Salvar XML
    editor.save()

    # Empacotar
    unpack_dir = editor.unpacked
    docx_output = output_path.with_suffix('.docx')

    if OFFICE_SCRIPTS:
        pack_script = OFFICE_SCRIPTS / "pack.py"
        result = subprocess.run(
            [sys.executable, str(pack_script), str(unpack_dir), str(docx_output), '--validate', 'false'],
            capture_output=True,
            text=True
        )
        if result.returncode != 0:
            print(f"  ⚠ Pack warning: {result.stderr}")
    else:
        # Fallback: usar python-docx ou zipfile
        import zipfile
        with zipfile.ZipFile(docx_output, 'w', zipfile.ZIP_DEFLATED) as z:
            for root, dirs, files in os.walk(unpack_dir):
                for file in files:
                    file_path = Path(root) / file
                    arcname = file_path.relative_to(unpack_dir)
                    z.write(file_path, arcname)

    print(f"  ✓ Documento empacotado: {docx_output.name}")
    return docx_output


# ============================================================================
# FASE 13: CLEANUP - Pós-pack cleanup via python-docx
# ============================================================================

def fase_13_cleanup(docx_path: Path):
    """Cleanup pós-pack: remove quesitos vazios, padroniza ANEXO I"""
    print("\n[FASE 13] CLEANUP - Limpando documento pós-pack...")

    try:
        doc = Document(str(docx_path))

        # Remover parágrafos vazios ou que contêm apenas [INSERIR QUESITOS...]
        for para in doc.paragraphs:
            if '[INSERIR QUESITOS' in para.text or para.text.strip() == '':
                p = para._element
                p.getparent().remove(p)

        # Limpar tabelas: remover linhas com placeholders vazios
        for table in doc.tables:
            for row in table.rows:
                row_text = ''.join(cell.text for cell in row.cells)
                if '[ACOMPANHANTE_' in row_text and not any(
                    cell.text.strip() and not cell.text.startswith('[')
                    for cell in row.cells
                ):
                    # Remover linha de acompanhante vazio
                    tbl = table._element
                    tr = row._element
                    tr.getparent().remove(tr)

        # Limpar marcadores não preenchidos [CAMPO] em parágrafos
        import re as _re
        markers_cleaned = 0
        for para in doc.paragraphs:
            if _re.search(r'\[[A-Z_0-9]+\]', para.text):
                for run in para.runs:
                    if run.text and _re.search(r'\[[A-Z_0-9]+\]', run.text):
                        cleaned = _re.sub(r'\[[A-Z_0-9]+\]', '', run.text)
                        if cleaned != run.text:
                            markers_cleaned += 1
                            run.text = cleaned

        # Limpar marcadores em células de tabelas
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    for para in cell.paragraphs:
                        if _re.search(r'\[[A-Z_0-9]+\]', para.text):
                            for run in para.runs:
                                if run.text and _re.search(r'\[[A-Z_0-9]+\]', run.text):
                                    cleaned = _re.sub(r'\[[A-Z_0-9]+\]', '', run.text)
                                    if cleaned != run.text:
                                        markers_cleaned += 1
                                        run.text = cleaned

        if markers_cleaned > 0:
            print(f"  ✓ {markers_cleaned} marcadores não preenchidos removidos")

        doc.save(str(docx_path))
        print(f"  ✓ Limpeza completada")

    except Exception as e:
        print(f"  ⚠ Erro no cleanup (não crítico): {e}")


# ============================================================================
# FASE 14: WRITEBACK - Escreve dados de volta para Excel
# ============================================================================

def fase_14_writeback(dados: Dict, processo: str):
    """Escreve dados extraídos de volta para Supabase (ou Excel como fallback)."""
    print("\n[FASE 14] WRITEBACK - Escrevendo dados...")

    if _SUPABASE_AVAILABLE:
        try:
            from supabase_client import upsert_processo, upsert_pericia, get_processo_id

            pid = get_processo_id(processo)
            if not pid:
                print(f"  ⚠ Processo {processo} não encontrado no Supabase")
                return

            # Atualizar processo
            proc_updates = {}
            for field, key in [('reclamante', 'reclamante'), ('cargo', 'cargo'),
                                ('admissao', 'admissao'), ('demissao', 'demissao')]:
                val = dados.get(key, '')
                if val:
                    proc_updates[field] = val

            if proc_updates:
                proc_updates['numero_processo'] = processo
                upsert_processo(proc_updates)

            # Atualizar perícia
            pericia_updates = {}
            if dados.get('data'):
                pericia_updates['data_vistoria'] = dados['data']
            if dados.get('hora'):
                pericia_updates['hora_vistoria'] = dados['hora']

            if pericia_updates:
                upsert_pericia(pid, pericia_updates)

            print(f"  ✓ Dados escritos no Supabase")

        except Exception as e:
            print(f"  ⚠ Erro no writeback Supabase: {e}")
    else:
        # Fallback: Excel
        if not BASE_PERICIAS.exists():
            print(f"  ⚠ Base_Pericias.xlsx não encontrada e Supabase indisponível")
            return
        try:
            from openpyxl import load_workbook
            wb = load_workbook(str(BASE_PERICIAS))
            ws = wb.active
            headers = [c.value for c in ws[1]]
            proc_col = headers.index('Número do Processo')
            row_idx = None
            for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=False), 2):
                if processo in str(row[proc_col].value or ''):
                    row_idx = idx
                    break
            if not row_idx:
                print(f"  ⚠ Processo {processo} não encontrado")
                return
            field_map = {
                'Reclamante': dados.get('reclamante', ''),
                'Cargo': dados.get('cargo', ''),
                'Admissão': dados.get('admissao', ''),
                'Demissão': dados.get('demissao', ''),
                'Data Vistoria': dados.get('data', ''),
                'Hora Vistoria': dados.get('hora', ''),
            }
            for col_name, value in field_map.items():
                if col_name in headers and value:
                    col_idx = headers.index(col_name) + 1
                    ws.cell(row=row_idx, column=col_idx, value=value)
            wb.save(str(BASE_PERICIAS))
            print(f"  ✓ Dados escritos no Excel (fallback)")
        except Exception as e:
            print(f"  ⚠ Erro no writeback: {e}")


# ============================================================================
# FASE 15: VERIFY - Validação final
# ============================================================================

def fase_15_verify(docx_path: Path) -> bool:
    """Validação final do documento gerado"""
    print("\n[FASE 15] VERIFY - Validando documento...")

    try:
        doc = Document(str(docx_path))

        # Checks básicos
        has_content = len(doc.paragraphs) > 0
        has_tables = len(doc.tables) > 0
        file_size = docx_path.stat().st_size

        print(f"  ✓ Parágrafos: {len(doc.paragraphs)}")
        print(f"  ✓ Tabelas: {len(doc.tables)}")
        print(f"  ✓ Tamanho: {file_size / 1024:.1f} KB")

        # Verificar se há muitos placeholders restantes
        placeholder_count = 0
        for para in doc.paragraphs:
            placeholder_count += para.text.count('[')

        if placeholder_count > 10:
            print(f"  ⚠ Aviso: {placeholder_count} placeholders ainda presentes no documento")
            return False

        print(f"  ✓ Documento validado com sucesso")
        return True

    except Exception as e:
        print(f"  ✗ Erro na validação: {e}")
        return False


# ============================================================================
# MAIN
# ============================================================================

def main():
    """Executa todas as 15 fases"""
    import argparse

    parser = argparse.ArgumentParser(description="Motor v6 - Gerador de Pré-Laudos")
    parser.add_argument("checklist", help="Caminho do checklist preenchido (.docx)")
    parser.add_argument("--perito", default=None,
                        help="Nome do perito responsável (ex: 'Anna Paula Marsiglia', 'Gilmara Fais'). "
                             "Se omitido, detecta automaticamente da Base_Pericias.xlsx.")
    args = parser.parse_args()

    checklist_path = args.checklist
    perito_cli = args.perito

    if not Path(checklist_path).exists():
        print(f"Erro: arquivo não encontrado: {checklist_path}")
        sys.exit(1)

    print("=" * 80)
    print("MOTOR v6 - GERADOR DE PRÉ-LAUDOS")
    if perito_cli:
        print(f"  Perito (CLI): {perito_cli}")
    print("=" * 80)

    # Criar diretório de saída
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Criar diretório temporário
    work_dir = Path(tempfile.mkdtemp(prefix="laudo_v6_"))

    try:
        # ===== FASE 1: EXTRACT =====
        dados = fase_1_extract(checklist_path)
        processo = dados.get('processo', 'UNKNOWN')

        # ===== FASE 2: MERGE =====
        dados = fase_2_merge(dados)

        # ===== FASE 2.5: KNOWLEDGE =====
        dados = fase_2_5_knowledge(dados)

        # ===== FASE 3: GENDER =====
        dados, gender = fase_3_gender(dados)

        # ===== FASE 4: TEMPLATE =====
        editor = fase_4_template(dados, gender, work_dir, perito=perito_cli)

        # ===== FASE 5: ACTIVITIES =====
        fase_5_activities(editor, dados)

        # ===== FASE 6: COMPANIONS =====
        fase_6_companions(editor, dados)

        # ===== FASE 7: MEASUREMENTS =====
        fase_7_measurements(editor, dados)

        # ===== FASE 8: ANALYSIS =====
        fase_8_analysis(editor, dados)

        # ===== FASE 9: QUESITOS =====
        fase_9_quesitos(editor, dados)

        # ===== FASE 10: GENDER_ADAPT =====
        fase_10_gender_adapt(editor, gender)

        # ===== FASE 11: RECLAMADAS_ADAPT =====
        fase_11_reclamadas_adapt(editor, dados)

        # ===== FASE 12: PACK =====
        output_name = f"Pre-Laudo_{processo}.docx"
        output_path = OUTPUT_DIR / output_name
        docx_path = fase_12_pack(editor, dados, output_path.with_suffix(''))

        # ===== FASE 13: CLEANUP =====
        fase_13_cleanup(docx_path)

        # ===== FASE 14: WRITEBACK =====
        fase_14_writeback(dados, processo)

        # ===== FASE 15: VERIFY =====
        success = fase_15_verify(docx_path)

        print("\n" + "=" * 80)
        if success:
            print(f"✓ PRÉ-LAUDO GERADO COM SUCESSO")
            print(f"  Arquivo: {docx_path}")
            print("=" * 80)
            return 0
        else:
            print(f"⚠ PRÉ-LAUDO GERADO COM AVISOS")
            print(f"  Arquivo: {docx_path}")
            print("=" * 80)
            return 1

    except Exception as e:
        print(f"\n✗ ERRO NA EXECUÇÃO: {e}")
        import traceback
        traceback.print_exc()
        return 1

    finally:
        # Limpar diretório temporário
        if work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
