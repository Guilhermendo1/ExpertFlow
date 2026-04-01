#!/usr/bin/env python3
"""
style_analyzer.py — Analisador de Estilo de Laudos Periciais (v1.0)

Analisa N laudos .docx de um perito para extrair:
  1. Mapa de seções (ordem, obrigatoriedade)
  2. Estilos XML (fontes, tamanhos, espaçamentos)
  3. Texto boilerplate (frases fixas vs dinâmicas)
  4. Estrutura de tabelas

Reutiliza constantes e funções do template_builder.py v1.1.
"""

import os, re, zipfile, json
import xml.etree.ElementTree as ET
from collections import OrderedDict, Counter
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional, Tuple
from pathlib import Path

# ─── Namespaces XML ──────────────────────────────────────────────────────────
NS = {
    'w':  'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r':  'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'a':  'http://schemas.openxmlformats.org/drawingml/2006/main',
}
W = NS['w']

# ─── Seções-padrão (ampliadas) ───────────────────────────────────────────────
SECOES_PADRAO = [
    ('CAPA',         [r'^excelent[ií]ssim', r'^laudo\s+t[eé]cnico',
                      r'^laudo\s+pericial', r'^processo\s*(?:n[ºo°]?)?\s*:?\s*\d{7}'],  True),
    ('HONORARIOS',   [r'honor[aá]rios?\s+(?:perici|propost|profission)',
                      r'custo\s+(?:do\s+)?laudo', r'proposta\s+de\s+honor'],            False),
    ('TITULO_LAUDO', [r'^laudo\s+t[eé]cnico\s+pericial\s+de\s+',
                      r'^laudo\s+pericial\s+de\s+(?:insalubridade|periculosidade)'],     True),
    ('OBJETIVO',     [r'objetivo\s+(?:da\s+)?per[ií]cia',
                      r'objetivo\s+(?:do\s+)?laudo',
                      r'escopo\s+(?:da\s+)?per[ií]cia'],                                True),
    ('VISTORIA',     [r'vistoria\s*/?\s*dilig[êe]ncia',
                      r'local\s+da\s+vistoria',
                      r'data\s+e\s+hor[aá]rio',
                      r'acompanhantes.*entrevistados',
                      r'instrumental\s+t[eé]cnico'],                                    True),
    ('FUNCOES',      [r'fun[çc][oõ]es\s+e\s+atividades',
                      r'fun[çc][aã]o\s*:', r'cargo\s*:',
                      r'per[ií]odo\s+(?:do\s+)?contrato',
                      r'descri[çc][aã]o\s+das?\s+atividades',
                      r'equipamentos?\s+utilizados'],                                   True),
    ('RECLAMADA',    [r'identifica[çc][aã]o\s+da\s+reclamada',
                      r'informa[çc][oõ]es\s+gerais',
                      r'ramo\s+de\s+atividade',
                      r'descri[çc][aã]o\s+do\s+local\s+de\s+trabalho',
                      r'condi[çc][oõ]es\s+ambientais',
                      r'equipamentos?\s+de\s+prote[çc][aã]o'],                          True),
    ('ANALISE',      [r'an[aá]lise\s+(?:de\s+)?(?:insalubridade|periculosidade)',
                      r'an[aá]lise\s+t[eé]cnica',
                      r'anexo\s+n[ºo°]\s*\d+',
                      r'(?:quanto\s+a[oa]?\s+)?(?:ru[ií]do|calor|frio|agentes?\s+)'],   True),
    ('CONCLUSAO',    [r'conclus[aã]o\s+t[eé]cnica',
                      r'conclus[aã]o\s+da\s+avalia[çc][aã]o',
                      r'conclus[aã]o'],                                                 True),
    ('QUESITOS',     [r'respostas?\s+(?:de\s+|aos?\s+)?quesitos',
                      r'quesitos?\s+(?:do\s+reclamante|da?\s+reclamad)',
                      r'quesitos?\s+(?:complement|perici)'],                            False),
    ('FOTOS',        [r'(?:anexo\s+)?(?:i\s*[-–—]\s*)?ilustra[çc][oõ]es\s+fotogr',
                      r'(?:registro\s+)?fotogr[aá]fico',
                      r'levantamento\s+fotogr[aá]fico'],                                False),
    ('FINALIZACAO',  [r'considerando\s+que\s+o\s+exposto',
                      r'termos?\s+em\s+que',
                      r'nada\s+mais\s+havendo'],                                        True),
]


# ─── Data Classes ────────────────────────────────────────────────────────────

@dataclass
class SectionInfo:
    """Informação de uma seção detectada."""
    nome: str
    inicio: int  # parágrafo de início
    fim: int = -1  # parágrafo de fim
    titulo: str = ""
    estilo: Dict = field(default_factory=dict)
    texto: str = ""
    num_tabelas: int = 0
    page_break_before: bool = False


@dataclass
class TableInfo:
    """Informação de uma tabela no documento."""
    posicao: int  # índice do elemento no body
    linhas: int = 0
    colunas: int = 0
    secao: str = ""


@dataclass
class LaudoProfile:
    """Perfil completo de um laudo analisado."""
    arquivo: str
    tipo: str = ""  # INS, PER, INS+PER
    secoes: List[SectionInfo] = field(default_factory=list)
    tabelas: List[TableInfo] = field(default_factory=list)
    paragrafos: List[str] = field(default_factory=list)
    estilos_globais: Dict = field(default_factory=dict)
    total_paragrafos: int = 0
    total_tabelas: int = 0

    def to_dict(self):
        return {
            'arquivo': self.arquivo,
            'tipo': self.tipo,
            'total_paragrafos': self.total_paragrafos,
            'total_tabelas': self.total_tabelas,
            'secoes': [
                {'nome': s.nome, 'inicio': s.inicio, 'fim': s.fim,
                 'titulo': s.titulo, 'estilo': s.estilo,
                 'num_tabelas': s.num_tabelas, 'page_break_before': s.page_break_before}
                for s in self.secoes
            ],
            'tabelas': [
                {'posicao': t.posicao, 'linhas': t.linhas,
                 'colunas': t.colunas, 'secao': t.secao}
                for t in self.tabelas
            ],
        }


@dataclass
class PeritoStyle:
    """Estilo consolidado de um perito (resultado da comparação de N laudos)."""
    perito: str
    laudos_analisados: int = 0
    secoes_fixas: List[Dict] = field(default_factory=list)
    secoes_opcionais: List[Dict] = field(default_factory=list)
    ordem_secoes: List[str] = field(default_factory=list)
    boilerplate: Dict[str, str] = field(default_factory=dict)
    formatacao: Dict = field(default_factory=dict)
    page_breaks: Dict[str, bool] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


# ─── Funções de Extração ─────────────────────────────────────────────────────

def _extract_xml(docx_path: str) -> ET.Element:
    """Extrai o XML do document.xml de um .docx."""
    with zipfile.ZipFile(docx_path) as z:
        xml_content = z.read('word/document.xml')
    return ET.fromstring(xml_content)


def _extract_paragraphs(root: ET.Element) -> List[str]:
    """Extrai texto de todos os parágrafos e células de tabelas."""
    paragraphs = []
    body = root.find(f'{{{W}}}body')
    if body is None:
        return paragraphs

    for elem in body:
        tag = elem.tag.split('}')[-1] if '}' in elem.tag else elem.tag
        if tag == 'p':
            texts = []
            for t in elem.iter(f'{{{W}}}t'):
                if t.text:
                    texts.append(t.text)
            paragraphs.append(''.join(texts).strip())
        elif tag == 'tbl':
            # Extrair texto de cada célula da tabela (para detecção de campos)
            table_texts = []
            for cell in elem.iter(f'{{{W}}}tc'):
                cell_text = []
                for t in cell.iter(f'{{{W}}}t'):
                    if t.text:
                        cell_text.append(t.text)
                ct = ''.join(cell_text).strip()
                if ct:
                    table_texts.append(ct)
            # Adicionar sentinel + texto concatenado das células
            paragraphs.append(f'__TABLE_{len(paragraphs)}__ ' + ' | '.join(table_texts))

    return paragraphs


def _extract_paragraph_style(p_elem: ET.Element) -> Dict:
    """Extrai estilos de um elemento parágrafo."""
    style = {}

    # Propriedades do parágrafo (pPr)
    pPr = p_elem.find(f'{{{W}}}pPr')
    if pPr is not None:
        # Estilo nomeado
        pStyle = pPr.find(f'{{{W}}}pStyle')
        if pStyle is not None:
            style['style'] = pStyle.get(f'{{{W}}}val', '')

        # Alinhamento
        jc = pPr.find(f'{{{W}}}jc')
        if jc is not None:
            style['alignment'] = jc.get(f'{{{W}}}val', '')

        # Espaçamento
        spacing = pPr.find(f'{{{W}}}spacing')
        if spacing is not None:
            for attr in ['before', 'after', 'line']:
                val = spacing.get(f'{{{W}}}{attr}')
                if val:
                    style[f'spacing_{attr}'] = int(val)

        # Page break before
        pb = pPr.find(f'{{{W}}}pageBreakBefore')
        if pb is not None:
            style['page_break_before'] = True

        # Section properties (within paragraph)
        sectPr = pPr.find(f'{{{W}}}sectPr')
        if sectPr is not None:
            style['section_break'] = True

    # Propriedades do run (rPr) — pegar do primeiro run
    for rPr in p_elem.iter(f'{{{W}}}rPr'):
        # Fonte
        rFonts = rPr.find(f'{{{W}}}rFonts')
        if rFonts is not None:
            for attr in ['ascii', 'hAnsi', 'cs']:
                val = rFonts.get(f'{{{W}}}{attr}')
                if val:
                    style['font'] = val
                    break

        # Tamanho
        sz = rPr.find(f'{{{W}}}sz')
        if sz is not None:
            style['size'] = int(sz.get(f'{{{W}}}val', '24')) // 2  # half-points → pt

        # Bold
        b = rPr.find(f'{{{W}}}b')
        if b is not None:
            val = b.get(f'{{{W}}}val', 'true')
            style['bold'] = val != 'false'

        # Italic
        i = rPr.find(f'{{{W}}}i')
        if i is not None:
            style['italic'] = True

        # Underline
        u = rPr.find(f'{{{W}}}u')
        if u is not None:
            style['underline'] = u.get(f'{{{W}}}val', 'single')

        break  # Só pegar do primeiro run

    return style


def _extract_tables(root: ET.Element) -> List[TableInfo]:
    """Extrai informações de todas as tabelas."""
    tables = []
    body = root.find(f'{{{W}}}body')
    if body is None:
        return tables

    elem_idx = 0
    for elem in body:
        tag = elem.tag.split('}')[-1] if '}' in elem.tag else elem.tag
        if tag == 'tbl':
            rows = list(elem.iter(f'{{{W}}}tr'))
            cols = 0
            if rows:
                cells = list(rows[0].iter(f'{{{W}}}tc'))
                cols = len(cells)
            tables.append(TableInfo(
                posicao=elem_idx,
                linhas=len(rows),
                colunas=cols,
            ))
        elem_idx += 1

    return tables


def _detect_tipo(paragraphs: List[str]) -> str:
    """Detecta o tipo do laudo (INS, PER, INS+PER)."""
    text_lower = ' '.join(paragraphs[:100]).lower()

    has_ins = bool(re.search(r'insalubridade', text_lower))
    has_per = bool(re.search(r'periculosidade', text_lower))

    if has_ins and has_per:
        return 'INS+PER'
    elif has_per:
        return 'PER'
    return 'INS'


def _detect_sections(paragraphs: List[str]) -> List[SectionInfo]:
    """Detecta seções no documento."""
    found = []

    for i, para in enumerate(paragraphs):
        if not para or para.startswith('__TABLE_'):
            continue
        para_lower = para.lower().strip()
        if len(para_lower) < 3 or len(para_lower) > 300:
            continue

        for secao_nome, patterns, _obr in SECOES_PADRAO:
            # Para seções únicas, pegar só a primeira
            already = [s for s in found if s.nome == secao_nome]
            if already and secao_nome not in ('ANALISE', 'QUESITOS', 'VISTORIA', 'FUNCOES', 'RECLAMADA'):
                continue

            matched = False
            for pat in patterns:
                if re.search(pat, para_lower):
                    matched = True
                    break

            if matched:
                found.append(SectionInfo(
                    nome=secao_nome,
                    inicio=i,
                    titulo=para[:120],
                ))
                break

    # Calcular fim de cada seção
    for idx, sec in enumerate(found):
        if idx + 1 < len(found):
            sec.fim = found[idx + 1].inicio - 1
        else:
            sec.fim = len(paragraphs) - 1

    return found


# ─── Classe Principal ────────────────────────────────────────────────────────

class StyleAnalyzer:
    """Analisa estilo de laudos .docx para extrair perfil do perito."""

    def analyze(self, docx_path: str) -> LaudoProfile:
        """Analisa um laudo e retorna seu perfil completo."""
        path = Path(docx_path)
        print(f"  Analisando: {path.name}")

        root = _extract_xml(str(path))
        paragraphs = _extract_paragraphs(root)
        tables = _extract_tables(root)
        sections = _detect_sections(paragraphs)
        tipo = _detect_tipo(paragraphs)

        # Extrair estilos dos parágrafos de título de cada seção
        body = root.find(f'{{{W}}}body')
        p_elems = list(body.iter(f'{{{W}}}p')) if body is not None else []

        for sec in sections:
            if sec.inicio < len(p_elems):
                sec.estilo = _extract_paragraph_style(p_elems[sec.inicio])

            # Extrair texto da seção
            sec_text = []
            for j in range(sec.inicio, min(sec.fim + 1, len(paragraphs))):
                if not paragraphs[j].startswith('__TABLE_'):
                    sec_text.append(paragraphs[j])
            sec.texto = '\n'.join(sec_text)

            # Contar tabelas na seção
            sec.num_tabelas = sum(
                1 for t in tables
                if sec.inicio <= t.posicao <= sec.fim
            )

        # Detectar page breaks
        for p_elem in p_elems:
            pPr = p_elem.find(f'{{{W}}}pPr')
            if pPr is not None:
                pb = pPr.find(f'{{{W}}}pageBreakBefore')
                if pb is not None:
                    # Encontrar qual seção este parágrafo pertence
                    p_text = ''.join(t.text or '' for t in p_elem.iter(f'{{{W}}}t')).strip()
                    for sec in sections:
                        if sec.titulo and p_text and sec.titulo[:50] in p_text[:50]:
                            sec.page_break_before = True

        # Extrair estilos globais (font/size mais comuns)
        font_counter = Counter()
        size_counter = Counter()
        for p_elem in p_elems:
            style = _extract_paragraph_style(p_elem)
            if 'font' in style:
                font_counter[style['font']] += 1
            if 'size' in style:
                size_counter[style['size']] += 1

        estilos_globais = {}
        if font_counter:
            estilos_globais['font_mais_comum'] = font_counter.most_common(1)[0][0]
        if size_counter:
            estilos_globais['size_mais_comum'] = size_counter.most_common(1)[0][0]

        profile = LaudoProfile(
            arquivo=path.name,
            tipo=tipo,
            secoes=sections,
            tabelas=tables,
            paragrafos=paragraphs,
            estilos_globais=estilos_globais,
            total_paragrafos=len(paragraphs),
            total_tabelas=len(tables),
        )

        print(f"    Tipo: {tipo} | Seções: {len(sections)} | Tabelas: {len(tables)} | Parágrafos: {len(paragraphs)}")

        return profile

    def compare(self, profiles: List[LaudoProfile], perito_nome: str = "") -> PeritoStyle:
        """Compara N perfis para extrair o estilo consolidado do perito."""
        n = len(profiles)
        print(f"\n  Comparando {n} laudos para estilo do perito...")

        # 1. Mapear frequência de seções
        section_freq = Counter()
        section_order_votes = {}  # {nome_secao: [posições]}

        for profile in profiles:
            seen = set()
            for idx, sec in enumerate(profile.secoes):
                if sec.nome not in seen:
                    section_freq[sec.nome] += 1
                    seen.add(sec.nome)
                    if sec.nome not in section_order_votes:
                        section_order_votes[sec.nome] = []
                    section_order_votes[sec.nome].append(idx)

        # 2. Seções fixas (presentes em >50% dos laudos) vs opcionais
        secoes_fixas = []
        secoes_opcionais = []
        threshold = max(1, n * 0.5)

        for nome, freq in section_freq.most_common():
            avg_pos = sum(section_order_votes[nome]) / len(section_order_votes[nome])
            info = {
                'nome': nome,
                'frequencia': freq,
                'posicao_media': round(avg_pos, 1),
                'obrigatoria': freq >= threshold,
            }
            if freq >= threshold:
                secoes_fixas.append(info)
            else:
                secoes_opcionais.append(info)

        # 3. Ordem consensual das seções
        all_sections_sorted = sorted(
            [(nome, sum(positions) / len(positions))
             for nome, positions in section_order_votes.items()],
            key=lambda x: x[1]
        )
        ordem_secoes = [s[0] for s in all_sections_sorted]

        # 4. Extrair boilerplate (texto que aparece em >50% dos laudos)
        boilerplate = {}
        for secao_nome in ordem_secoes:
            textos = []
            for profile in profiles:
                for sec in profile.secoes:
                    if sec.nome == secao_nome and sec.texto:
                        textos.append(sec.texto)
                        break

            if len(textos) >= 2:
                # Encontrar parágrafos comuns
                common_paragraphs = _find_common_text(textos, threshold=0.6)
                if common_paragraphs:
                    boilerplate[secao_nome] = '\n'.join(common_paragraphs[:5])

        # 5. Page breaks consensuais
        page_breaks = {}
        for nome in ordem_secoes:
            pb_count = 0
            total = 0
            for profile in profiles:
                for sec in profile.secoes:
                    if sec.nome == nome:
                        total += 1
                        if sec.page_break_before:
                            pb_count += 1
                        break
            if total > 0:
                page_breaks[nome] = pb_count >= total * 0.5

        # 6. Formatação consensual
        fonts = Counter()
        sizes = Counter()
        for profile in profiles:
            if 'font_mais_comum' in profile.estilos_globais:
                fonts[profile.estilos_globais['font_mais_comum']] += 1
            if 'size_mais_comum' in profile.estilos_globais:
                sizes[profile.estilos_globais['size_mais_comum']] += 1

        formatacao = {}
        if fonts:
            formatacao['font_corpo'] = fonts.most_common(1)[0][0]
        if sizes:
            formatacao['size_corpo'] = sizes.most_common(1)[0][0]

        style = PeritoStyle(
            perito=perito_nome,
            laudos_analisados=n,
            secoes_fixas=secoes_fixas,
            secoes_opcionais=secoes_opcionais,
            ordem_secoes=ordem_secoes,
            boilerplate=boilerplate,
            formatacao=formatacao,
            page_breaks=page_breaks,
        )

        print(f"    Seções fixas: {len(secoes_fixas)} | Opcionais: {len(secoes_opcionais)}")
        print(f"    Ordem: {' → '.join(ordem_secoes)}")
        print(f"    Boilerplate detectado em: {list(boilerplate.keys())}")

        return style


def _find_common_text(texts: List[str], threshold: float = 0.6) -> List[str]:
    """Encontra parágrafos que aparecem em >threshold dos textos.

    Usa comparação fuzzy simplificada (primeiros 50 chars de cada parágrafo).
    """
    if not texts:
        return []

    n = len(texts)
    min_count = max(2, int(n * threshold))

    # Dividir cada texto em parágrafos
    all_paras = []
    for text in texts:
        paras = [p.strip() for p in text.split('\n') if p.strip() and len(p.strip()) > 20]
        all_paras.append(paras)

    # Contar ocorrências por "fingerprint" (primeiros 50 chars normalizados)
    fingerprint_count = Counter()
    fingerprint_to_text = {}

    for paras in all_paras:
        seen_fps = set()
        for p in paras:
            fp = re.sub(r'\s+', ' ', p[:80].lower().strip())
            if fp not in seen_fps:
                fingerprint_count[fp] += 1
                seen_fps.add(fp)
                if fp not in fingerprint_to_text or len(p) > len(fingerprint_to_text[fp]):
                    fingerprint_to_text[fp] = p

    # Retornar os comuns
    common = []
    for fp, count in fingerprint_count.most_common():
        if count >= min_count:
            common.append(fingerprint_to_text[fp])

    return common


# ─── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import sys

    if len(sys.argv) < 2:
        print("Uso: python3 style_analyzer.py <pasta_laudos> [--perito 'Nome']")
        sys.exit(1)

    laudos_dir = sys.argv[1]
    perito = "Desconhecido"
    if '--perito' in sys.argv:
        idx = sys.argv.index('--perito')
        perito = sys.argv[idx + 1]

    # Coletar .docx
    docx_files = sorted(Path(laudos_dir).glob('*.docx'))
    if not docx_files:
        print(f"Nenhum .docx encontrado em {laudos_dir}")
        sys.exit(1)

    print(f"Analisando {len(docx_files)} laudos de {perito}...")

    analyzer = StyleAnalyzer()
    profiles = []
    for f in docx_files:
        try:
            profile = analyzer.analyze(str(f))
            profiles.append(profile)
        except Exception as e:
            print(f"  ERRO em {f.name}: {e}")

    if len(profiles) < 2:
        print("Precisamos de pelo menos 2 laudos para comparação")
        sys.exit(1)

    style = analyzer.compare(profiles, perito)

    # Salvar resultado
    output_dir = Path(laudos_dir)
    output_file = output_dir / 'perfil_estrutura.json'
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump({
            'perito': style.perito,
            'laudos_analisados': style.laudos_analisados,
            'secoes_fixas': style.secoes_fixas,
            'secoes_opcionais': style.secoes_opcionais,
            'ordem_secoes': style.ordem_secoes,
            'page_breaks': style.page_breaks,
            'formatacao': style.formatacao,
            'profiles': [p.to_dict() for p in profiles],
        }, f, indent=2, ensure_ascii=False)

    print(f"\n  Perfil salvo em: {output_file}")
