#!/usr/bin/env python3
"""
================================================================================
MOTOR v7 - GERADOR DE PRÉ-LAUDOS (SUPABASE-FIRST)
================================================================================

Gera pré-laudos buscando TODOS os dados do Supabase como fonte única.
Não depende mais de checklist .docx nem de Excel para gerar o laudo.

FLUXO DE DADOS:
  PDF processo → pipeline_extracao → Supabase (processos)
  Checklist preenchido → writeback_checklist → Supabase (pericias)
  gerar_pre_laudo_v7 → Supabase (leitura) → pré-laudo .docx

USAGE:
  python3 gerar_pre_laudo_v7.py "1001832-20.2025.5.02.0511"
  python3 gerar_pre_laudo_v7.py "1001832-20.2025.5.02.0511" --perito "Anna Paula"

AS 13 FASES:
  1. LOAD      - Busca TODOS os dados do Supabase (processo+perícia+quesitos+perito)
  2. KNOWLEDGE - Busca contexto na base de conhecimento (semântica)
  3. GENDER    - Detecta gênero do reclamante
  4. TEMPLATE  - Desempacota template, replaces [MARKERS]
  5. ACTIVITIES - Escreve atividades, equipamentos, versão reclamada
  6. COMPANIONS - Preenche tabela de acompanhantes
  7. MEASUREMENTS - Preenche medições
  8. ANALYSIS  - Marca insalubridade/periculosidade
  9. QUESITOS  - Insere quesitos
  10. GENDER_ADAPT - Aplica substituições de gênero
  11. RECLAMADAS_ADAPT - Adapta singular/plural
  12. PACK      - Empacota docx
  13. CLEANUP   - Limpeza final + validação

DIFERENÇAS v6 → v7:
  - Fonte única: Supabase (sem checklist .docx, sem Excel)
  - Entrada: número do processo (não caminho de checklist)
  - Sem fase MERGE/WRITEBACK (dados já consolidados no Supabase)
  - Normalização Supabase → formato interno unificado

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

# Pacote `smartflow` instalado em editable mode (pip install -e .)
try:
    from database.supabase_client import (
        get_processo as _sb_get_processo,
        upsert_pericia as _sb_upsert_pericia,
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
# Carregado de Templates/peritos_config.json (externalisado).
# Para adicionar novo perito: editar o JSON, não este código.

_PERITOS_CONFIG_PATH = BASE_DIR / "Templates" / "peritos_config.json"

def _load_peritos_config() -> tuple:
    """Carrega config de peritos do JSON externo. Retorna (map, default, aliases)."""
    config_map = {}
    alias_map = {}
    default = 'Anna Paula Marsiglia'

    if _PERITOS_CONFIG_PATH.exists():
        import json
        data = json.loads(_PERITOS_CONFIG_PATH.read_text(encoding='utf-8'))
        default = data.get('default_perito', default)
        for p in data.get('peritos', []):
            nome = p['nome']
            config_map[nome] = {'pasta': p['pasta'], 'prefixo': p['prefixo']}
            for alias in p.get('aliases', []):
                alias_map[alias.lower()] = nome
    else:
        # Fallback hardcoded caso JSON não exista
        config_map = {
            'Anna Paula Marsiglia': {'pasta': 'Anna_Paula', 'prefixo': 'LAUDO_TEMPLATE_NEUTRO'},
            'Gilmara Fais': {'pasta': 'Gilmara_Fais', 'prefixo': 'LAUDO_TEMPLATE_Gilmara_Fais'},
        }

    return config_map, default, alias_map

PERITO_TEMPLATE_MAP, DEFAULT_PERITO, _PERITO_ALIASES = _load_peritos_config()

# Templates — resolvidos dinamicamente por perito na fase 4
# Fallback para Anna Paula se perito não identificado
def _resolve_templates(perito_nome: str = None) -> Dict[str, Path]:
    """Resolve caminhos dos templates baseado no perito."""
    if not perito_nome:
        perito_nome = DEFAULT_PERITO

    config = PERITO_TEMPLATE_MAP.get(perito_nome)
    if not config:
        # Tentar match por alias (do peritos_config.json)
        resolved = _PERITO_ALIASES.get(perito_nome.lower())
        if resolved:
            config = PERITO_TEMPLATE_MAP.get(resolved)
            perito_nome = resolved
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
    '/sessions/*/mnt/.skills/skills/docx/scripts/office/pack.py',  # Claude Code sandbox
    str(Path.home() / '.claude/skills/*/docx/scripts/office/pack.py'),  # Local skills
    str(BASE_DIR / 'scripts/office/pack.py'),  # Projeto local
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

# Pacote smartflow instalado: import direto.
# Fallback para invocação direta (python3 laudo/gerar_pre_laudo_v7.py):
# adiciona o diretório pai ao sys.path para resolver o import.
try:
    from laudo.extract_checklist_v2 import extract_checklist
except ImportError:
    try:
        # Quando rodado como script direto, sys.path não inclui Motores/atual/.
        # Adiciona dinamicamente para que "from laudo.*" funcione.
        _parent = Path(__file__).resolve().parent.parent
        if str(_parent) not in sys.path:
            sys.path.insert(0, str(_parent))
        from laudo.extract_checklist_v2 import extract_checklist
    except ImportError as e:
        print(f"Erro: não foi possível importar laudo.extract_checklist_v2: {e}")
        print(f"Tente: cd Motores/atual && PYTHONPATH=. python3 laudo/gerar_pre_laudo_v7.py ...")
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


def format_date_br(date_str: str) -> str:
    """Converte data ISO (2022-04-12) para formato BR (12/04/2022)."""
    if not date_str:
        return ''
    date_str = str(date_str).strip()
    # Já está em formato BR?
    if '/' in date_str:
        return date_str
    # ISO: YYYY-MM-DD
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', date_str)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return date_str


def strip_cep(endereco: str) -> str:
    """Remove CEP do endereço (ex: ', cep 06696-901' ou ', CEP: 12345-678')."""
    if not endereco:
        return ''
    # Remove padrões de CEP no final
    cleaned = re.sub(r',?\s*[Cc][Ee][Pp]:?\s*\d{5}-?\d{3}\s*$', '', endereco)
    return cleaned.strip().rstrip(',')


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
# FASE 1: LOAD - Busca TODOS os dados do Supabase
# ============================================================================

def fase_1_load(numero_processo: str) -> Dict:
    """
    Busca todos os dados do Supabase num único request.
    Retorna dict normalizado compatível com as fases 3-13.

    Supabase retorna: processo + perícia + quesitos + perito (JOIN inline).
    Esta função normaliza para o formato flat que o motor espera.
    """
    print("\n[FASE 1] LOAD - Buscando dados do Supabase...")

    if not _SUPABASE_AVAILABLE:
        raise RuntimeError("Supabase não disponível. Configure SUPABASE_URL e SUPABASE_SERVICE_KEY no .env")

    proc = _sb_get_processo(numero_processo)
    if not proc:
        raise ValueError(f"Processo {numero_processo} não encontrado no Supabase")

    # ─── Normalizar para formato interno (compatível com fases 3-13) ───
    dados = {}

    # Identificação do processo
    dados['processo'] = proc.get('Número do Processo', '') or proc.get('numero_processo', '')
    dados['reclamante'] = proc.get('Reclamante', '') or proc.get('reclamante_nome', '')
    dados['vara'] = proc.get('Vara', '') or proc.get('vara', '')
    dados['Vara'] = dados['vara']
    dados['Região TRT'] = proc.get('Região TRT', '') or proc.get('regiao_trt', '')
    dados['regiao_trt'] = dados['Região TRT']

    # Reclamadas
    reclamadas = proc.get('_reclamadas', [])
    principal = next((r for r in reclamadas if r.get('principal')), None)
    demais = [r for r in reclamadas if not r.get('principal')]

    dados['recda1'] = principal.get('nome', '') if principal else (proc.get('Reclamada', '') or proc.get('reclamada_nome', ''))
    dados['recda2'] = demais[0].get('nome', '') if len(demais) > 0 else ''
    dados['recda3'] = demais[1].get('nome', '') if len(demais) > 1 else ''

    # Gap 1: Evitar duplicação — se recda2 == recda1, limpar
    if dados['recda2'] and dados['recda2'].strip().upper() == dados['recda1'].strip().upper():
        dados['recda2'] = ''
    if dados['recda3'] and dados['recda3'].strip().upper() == dados['recda1'].strip().upper():
        dados['recda3'] = ''
    dados['Ramo de Atividade'] = principal.get('ramo_atividade', '') if principal else (proc.get('Ramo de Atividade', '') or proc.get('ramo_atividade', ''))
    dados['ramo_atividade'] = dados['Ramo de Atividade']
    dados['CNPJ Reclamada'] = principal.get('cnpj', '') if principal else (proc.get('CNPJ Reclamada', '') or proc.get('cnpj_reclamada', ''))

    # Emprego — Gap 4: incluir cargo_2 se existir
    cargo1 = proc.get('Cargo', '') or proc.get('cargo', '')
    cargo2 = proc.get('Cargo 2', '') or proc.get('cargo_2', '')
    if cargo2 and cargo2.strip():
        dados['cargo'] = f"{cargo1} / {cargo2}"
    else:
        dados['cargo'] = cargo1

    # Gap 5: converter datas ISO → dd/mm/yyyy
    dados['admissao'] = format_date_br(proc.get('Admissão', '') or proc.get('data_admissao', ''))
    dados['demissao'] = format_date_br(proc.get('Demissão', '') or proc.get('data_demissao', ''))
    dados['pedido'] = proc.get('Pedido', '') or proc.get('pedido', '')

    # Tipo de perícia
    dados['insal'] = proc.get('Insalubridade', '') or proc.get('insalubridade', '')
    dados['peric'] = proc.get('Periculosidade', '') or proc.get('periculosidade', '')
    dados['insalubridade'] = dados['insal']
    dados['periculosidade'] = dados['peric']

    # Endereço — Gap 2: remover CEP
    endereco_raw = proc.get('Endereço', '') or proc.get('endereco_pericia', '')
    dados['endereco'] = strip_cep(endereco_raw)
    dados['Endereço para Perícia'] = dados['endereco']

    # Perito
    dados['perito_responsavel'] = proc.get('perito_responsavel', '') or proc.get('Perito Responsável', '')

    # Honorários
    dados['honorarios'] = proc.get('Honorários (R$)', '') or proc.get('honorarios', '')
    dados['valor_causa'] = proc.get('Valor da Causa', '') or proc.get('valor_causa', '')

    # ─── Dados da Perícia (tabela pericias) ───
    dados['data'] = format_date_br(proc.get('Data Vistoria', '') or proc.get('Data Perícia', ''))
    dados['hora'] = proc.get('Hora Vistoria', '') or proc.get('Hora Perícia', '')
    dados['setor'] = proc.get('Setor', '')
    dados['setor_local'] = proc.get('Local Vistoria', '')
    dados['localizacao'] = proc.get('Localização', '')
    dados['construcao'] = proc.get('Construção', '')
    dados['cobertura'] = proc.get('Cobertura', '')
    dados['piso'] = proc.get('Piso', '')
    dados['iluminacao'] = proc.get('Iluminação', '')
    dados['ventilacao'] = proc.get('Ventilação', '')

    # Acompanhantes (JSON string → lista de dicts)
    acomp_raw = proc.get('Acompanhantes', '')
    dados['acompanhantes'] = _parse_acompanhantes(acomp_raw)

    # Atividades (texto → lista de parágrafos)
    ativ_raw = proc.get('Atividades Descritas', '')
    dados['atividades'] = _parse_atividades(ativ_raw)

    # Versão reclamada
    versao_raw = proc.get('Versão Reclamada', '')
    dados['versao_reclamada'] = [versao_raw] if versao_raw else []

    # Equipamentos e EPIs
    equip_raw = proc.get('Equipamentos Utilizados', '')
    dados['equipamentos'] = [e.strip() for e in equip_raw.split(',') if e.strip()] if equip_raw else []

    epis_raw = proc.get('EPIs Fornecidos', '')
    dados['epis'] = [e.strip() for e in epis_raw.split(',') if e.strip()] if epis_raw else []

    # Produtos químicos
    quim_raw = proc.get('Produtos Químicos', '')
    dados['produtos_quimicos'] = [q.strip() for q in quim_raw.split(',') if q.strip()] if quim_raw else []

    # Análises de insalubridade/periculosidade (JSONB → lista de dicts)
    dados['insalubridade_analise'] = _parse_analise_json(proc, 'insalubridade_analise')
    dados['periculosidade_analise'] = _parse_analise_json(proc, 'periculosidade_analise')

    # Agentes (campo texto)
    dados['agentes_insalubres'] = proc.get('Agentes Insalubres Avaliados', '')
    dados['agentes_periculosos'] = proc.get('Agentes Periculosos Avaliados', '')

    # Grau de risco
    dados['grau_risco'] = proc.get('Grau de Risco NR4', '')

    # ─── Quesitos ───
    quesitos_recl = proc.get('Quesitos Reclamante', '')
    quesitos_recda = proc.get('Quesitos Reclamada', '')
    dados['quesitos_reclamante'] = [q.strip() for q in quesitos_recl.split('\n') if q.strip()] if quesitos_recl else []
    dados['quesitos_1reclamada'] = [q.strip() for q in quesitos_recda.split('\n') if q.strip()] if quesitos_recda else []

    # ─── Manter referência ao proc original para campos extras ───
    for key, val in proc.items():
        if key not in dados and not key.startswith('_') and val:
            dados[key] = str(val).strip() if val else ''

    # ─── Log ───
    campos_preenchidos = sum(1 for v in dados.values() if v and str(v).strip())
    print(f"  ✓ Processo: {dados['processo']}")
    print(f"  ✓ Reclamante: {dados['reclamante']}")
    print(f"  ✓ Reclamada: {dados['recda1']}")
    print(f"  ✓ Cargo: {dados['cargo']}")
    print(f"  ✓ Perito: {dados['perito_responsavel']}")
    print(f"  ✓ Acompanhantes: {len(dados['acompanhantes'])} pessoa(s)")
    print(f"  ✓ Atividades: {len(dados['atividades'])} linha(s)")
    print(f"  ✓ Quesitos reclamante: {len(dados['quesitos_reclamante'])} pergunta(s)")
    print(f"  ✓ Quesitos reclamada: {len(dados['quesitos_1reclamada'])} pergunta(s)")
    print(f"  ✓ Total campos preenchidos: {campos_preenchidos}")

    return dados


def _parse_acompanhantes(raw: str) -> list:
    """Converte campo acompanhantes (JSON ou texto) em lista de dicts."""
    if not raw:
        return []

    # Tentar JSON primeiro
    try:
        import json as _json
        parsed = _json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except (ValueError, TypeError):
        pass

    # Texto livre: "Nome1 - Função1; Nome2 - Função2" ou "Nome1 (Função1), Nome2 (Função2)"
    result = []
    separators = [';', '\n']
    items = [raw]
    for sep in separators:
        new_items = []
        for item in items:
            new_items.extend(item.split(sep))
        items = new_items

    for item in items:
        item = item.strip()
        if not item:
            continue

        # Padrão "Nome - Função" ou "Nome (Função)"
        m = re.match(r'^(.+?)\s*[-–]\s*(.+)$', item)
        if m:
            result.append({'nome': m.group(1).strip(), 'funcao': m.group(2).strip()})
            continue

        m = re.match(r'^(.+?)\s*\((.+?)\)\s*$', item)
        if m:
            result.append({'nome': m.group(1).strip(), 'funcao': m.group(2).strip()})
            continue

        # Só nome
        result.append({'nome': item, 'funcao': ''})

    return result


def _parse_atividades(raw: str) -> list:
    """Converte campo atividades (texto) em lista de parágrafos."""
    if not raw:
        return []

    # Tentar JSON
    try:
        import json as _json
        parsed = _json.loads(raw)
        if isinstance(parsed, list):
            return [str(a).strip() for a in parsed if str(a).strip()]
    except (ValueError, TypeError):
        pass

    # Texto livre: dividir por parágrafos ou ponto-final
    paragrafos = [p.strip() for p in raw.split('\n') if p.strip()]
    if len(paragrafos) <= 1 and len(raw) > 200:
        # Texto longo num único parágrafo: dividir por sentenças
        sentences = re.split(r'(?<=[.!?])\s+', raw)
        # Agrupar em blocos de ~3 sentenças
        paragrafos = []
        for i in range(0, len(sentences), 3):
            bloco = ' '.join(sentences[i:i+3])
            if bloco.strip():
                paragrafos.append(bloco.strip())

    return paragrafos


def _parse_analise_json(proc: dict, field: str) -> list:
    """Converte campo de análise JSONB do Supabase em lista de dicts."""
    # O campo pode estar como JSONB (já dict/list) ou como string JSON
    raw = None

    # Buscar na perícia embutida
    for key in [field, field.replace('_', ' ').title()]:
        if key in proc and proc[key]:
            raw = proc[key]
            break

    if not raw:
        return []

    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        return [raw]

    # String JSON
    try:
        import json as _json
        parsed = _json.loads(str(raw))
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
    except (ValueError, TypeError):
        pass

    return []


# ============================================================================
# FASE 2 REMOVIDA no v7 — dados já consolidados no Supabase
# ============================================================================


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

    dados['_gender'] = gender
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
        from database.supabase_client import get_perito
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
    else:
        # Gap 1: Limpar placeholder e linha "2ª:" quando só tem 1 reclamada
        editor.replace_text('[2a_RECLAMADA_UPPER]', '')
        # Remover linhas com "2ª:" em tabelas
        for para in editor.find_paragraph_containing('2ª:'):
            for t_elem in para.iter(f'{W}t'):
                if t_elem.text and '2ª:' in t_elem.text:
                    t_elem.text = ''
    if recda3:
        editor.replace_text('[3a_RECLAMADA_UPPER]', uppercase_name(recda3))
    else:
        editor.replace_text('[3a_RECLAMADA_UPPER]', '')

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

    # ========== LOCAL E ENDEREÇO (Gap 2) ==========
    local_vistoria = dados.get('setor_local', '') or dados.get('setor', '')
    if local_vistoria:
        editor.replace_text('[LOCAL_VISTORIA]', strip_cep(local_vistoria))

    endereco = dados.get('endereco', '') or dados.get('Endereço para Perícia', '')
    if endereco:
        editor.replace_text('[ENDERECO_COMPLETO]', strip_cep(endereco))

    # ========== CARGO E ATIVIDADES ==========
    cargo = dados.get('cargo', '')
    if cargo:
        editor.replace_text('[CARGO]', uppercase_name(cargo))

    # Atividades — delegado inteiramente à Fase 5 (que lida com marcadores com texto descritivo)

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

    # ========== RAMO DE ATIVIDADE (Gap 9) ==========
    ramo = dados.get('Ramo de Atividade', '') or dados.get('ramo_atividade', '')
    if ramo:
        editor.replace_text('[RAMO_ATIVIDADE_1a_RECLAMADA]', ramo)
    else:
        editor.replace_text('[RAMO_ATIVIDADE_1a_RECLAMADA]', '[A PREENCHER]')

    editor.replace_text('[RAMO_ATIVIDADE_2a_RECLAMADA]', '')  # Limpar 2a se não houver

    # Grau de risco
    grau_risco = dados.get('grau_risco', '') or dados.get('Grau de Risco NR4', '')
    if grau_risco:
        editor.replace_text('[GRAU_RISCO]', grau_risco)

    # Salvar XML editado
    editor.save()

    print(f"  ✓ Template desempacotado e marcadores substituidoS")

    return editor


# ============================================================================
# FASE 5: ACTIVITIES - Escreve atividades, equipamentos, versão reclamada
# ============================================================================

def fase_5_activities(editor: XMLEditor, dados: Dict):
    """Preenche seção de atividades (Gap 6 fix: buscar marcador com texto descritivo)"""
    print("\n[FASE 5] ACTIVITIES - Escrevendo atividades...")

    atividades = dados.get('atividades', [])
    versao_reclamada = dados.get('versao_reclamada', [])

    # Gap 6: Os placeholders no template podem ter texto descritivo:
    # "[DESCRICAO_ATIVIDADES_P1 - Descrever as atividades do Reclamante...]"
    # Precisamos encontrar e substituir o parágrafo inteiro que contém o marcador
    atividades_text = ' '.join(atividades) if atividades else ''

    if atividades_text:
        # Buscar parágrafos contendo os marcadores de atividades
        for suffix in ['P1', 'P2', 'P3']:
            marker = f'[DESCRICAO_ATIVIDADES_{suffix}'
            paras = editor.find_paragraph_containing(marker)
            for para in paras:
                # Substituir TODO o conteúdo do parágrafo pelo texto das atividades
                # (apenas no P1, os outros ficam com continuação ou são removidos)
                for t_elem in para.iter(f'{W}t'):
                    if t_elem.text and marker in t_elem.text:
                        if suffix == 'P1':
                            t_elem.text = atividades_text
                        else:
                            t_elem.text = ''  # Limpar P2 e P3 (texto já completo em P1)
                    elif t_elem.text and suffix != 'P1':
                        t_elem.text = ''  # Limpar restos de texto do template nos P2/P3

        print(f"  ✓ Atividades preenchidas ({len(atividades_text)} chars)")
    else:
        print(f"  ⚠ Sem atividades para preencher")

    # Versão reclamada
    if versao_reclamada:
        versao_text = ' '.join(versao_reclamada[:2])
        editor.replace_text('[VERSAO_RECLAMADA]', versao_text)

    print(f"  ✓ Fase 5 concluída")


# ============================================================================
# FASE 6: COMPANIONS - Preenche tabela de acompanhantes
# ============================================================================

def fase_6_companions(editor: XMLEditor, dados: Dict):
    """
    Preenche tabela de acompanhantes.
    Estrutura do template:
      Row 0: [RECLAMANTE] - Própria Reclamante  (já preenchido na fase 4)
      Row 1: [ACOMPANHANTE_1] (*) - [FUNCAO_ACOMPANHANTE_1]
      Row 2: [ACOMPANHANTE_2] - [FUNCAO_ACOMPANHANTE_2]
      Row 3: [ACOMPANHANTE_3] - [FUNCAO_ACOMPANHANTE_3]
      Row 4: [ACOMPANHANTE_4] - [FUNCAO_ACOMPANHANTE_4]
    """
    print("\n[FASE 6] COMPANIONS - Preenchendo acompanhantes...")

    acompanhantes = dados.get('acompanhantes', [])
    reclamante = dados.get('reclamante', '')

    # Filtrar: remover o reclamante da lista de acompanhantes
    reclamante_upper = reclamante.strip().upper() if reclamante else ''
    acomp_filtrados = [
        a for a in acompanhantes
        if a.get('nome', '').strip().upper() != reclamante_upper
    ]

    # [ACOMPANHANTE_1] a [ACOMPANHANTE_4]: preencher com acompanhantes
    for idx, acomp in enumerate(acomp_filtrados):
        slot = idx + 1
        nome = acomp.get('nome', '')
        funcao = acomp.get('funcao', '')
        # Limpar metadados extras (ex: "2 anos") da função
        funcao_clean = re.sub(r',?\s*\d+\s*(anos?|meses?)\s*$', '', funcao).strip()

        if nome:
            # Marcar contemporâneos/paradigmas com (*)
            contemporaneo = acomp.get('contemporaneo', '')
            marca = ' (*)' if contemporaneo and 'sim' in str(contemporaneo).lower() else ''
            editor.replace_text(f'[ACOMPANHANTE_{slot}]', f'{capitalize_name(nome)}{marca}')
        if funcao_clean:
            editor.replace_text(f'[FUNCAO_ACOMPANHANTE_{slot}]', funcao_clean)

    print(f"  ✓ {len(acomp_filtrados)} acompanhante(s) preenchido(s)")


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

    insal = (dados.get('insal', '') or '').strip()
    peric = (dados.get('peric', '') or '').strip()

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
# FASE 14 REMOVIDA no v7 — dados já estão no Supabase (fonte única)
# Registra apenas o laudo gerado na tabela laudos
# ============================================================================

def fase_14_registrar_laudo(processo: str, docx_path: Path):
    """Registra o pré-laudo gerado na tabela laudos do Supabase."""
    print("\n[FASE 14] REGISTRAR - Registrando laudo no Supabase...")

    if not _SUPABASE_AVAILABLE:
        print("  ⚠ Supabase indisponível — registro pulado")
        return

    try:
        from database.supabase_client import get_processo_id, registrar_laudo

        pid = get_processo_id(processo)
        if not pid:
            print(f"  ⚠ Processo {processo} não encontrado")
            return

        registrar_laudo(pid, 'pre_laudo', str(docx_path))
        # Nota: campo processos.status DEPRECATED. A fase é setada pelo hook
        # no final do main() via update_fase_for_numero() após este bloco.
        print(f"  ✓ Pré-laudo registrado no Supabase")

    except Exception as e:
        print(f"  ⚠ Erro ao registrar: {e}")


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
    """Executa todas as 13 fases (Supabase-first)"""
    import argparse

    parser = argparse.ArgumentParser(description="Motor v7 - Gerador de Pré-Laudos (Supabase-First)")
    parser.add_argument("processo", help="Número do processo (ex: 1001832-20.2025.5.02.0511)")
    parser.add_argument("--perito", default=None,
                        help="Nome do perito responsável. Se omitido, detecta do Supabase.")
    args = parser.parse_args()

    numero_processo = args.processo.strip()
    perito_cli = args.perito

    print("=" * 80)
    print("MOTOR v7 - GERADOR DE PRÉ-LAUDOS (SUPABASE-FIRST)")
    print(f"  Processo: {numero_processo}")
    if perito_cli:
        print(f"  Perito (CLI): {perito_cli}")
    print("=" * 80)

    # Criar diretório de saída
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Criar diretório temporário
    work_dir = Path(tempfile.mkdtemp(prefix="laudo_v7_"))

    try:
        # ===== FASE 1: LOAD (Supabase) =====
        dados = fase_1_load(numero_processo)
        processo = dados.get('processo', numero_processo)

        # Marca fase='laudo' (módulo pay-per-use iniciado)
        try:
            from database.fases import update_fase as _uf
            from database.supabase_client import get_processo_id as _gpi
            _pid = _gpi(numero_processo)
            if _pid:
                _uf(_pid, 'laudo')
                print(f"[FASE] → 'laudo' (iniciando geração de pré-laudo)")
        except Exception as _e:
            print(f"[FASE] ⚠ não foi possível marcar fase='laudo': {_e}")

        # ===== FASE 2: KNOWLEDGE =====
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

        # ===== FASE 13: CLEANUP + VERIFY =====
        fase_13_cleanup(docx_path)
        success = fase_15_verify(docx_path)

        # ===== REGISTRAR =====
        fase_14_registrar_laudo(processo, docx_path)

        # Re-deriva fase (laudos.status='gerado' → aguardando_decisao automaticamente)
        try:
            from database.fases import update_fase_for_numero as _uff
            _nova_fase = _uff(numero_processo)
            print(f"[FASE] → '{_nova_fase}' (laudo registrado)")
        except Exception as _e:
            print(f"[FASE] ⚠ não foi possível re-derivar fase: {_e}")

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
