"""Gerador DOCX do Relatório Pericial de EPIs.

Linguagem visual alinhada ao CHECKLIST DE PERÍCIA JUDICIAL:
  - Fonte Segoe UI
  - Título principal: tabela 1x1, fundo #333333, texto branco bold 15pt
  - Cabeçalho de seção: tabela 1x1, fundo #595959, texto branco bold 11pt
  - Labels: bg #E8E8E8 (cinza claro)
  - Cabeçalho de tabelas de dados: bg #595959, texto branco bold 8pt
  - Conteúdo: 8pt, zebrado branco/#F5F5F5

Layout em 4 seções:
  1. IDENTIFICAÇÃO
  2. EPIS REQUERIDOS POR AGENTE
  3. EPIS ENTREGUES
  4. ANÁLISE DE COBERTURA POR AGENTE
"""
from __future__ import annotations

from datetime import datetime, date
from pathlib import Path

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Cm, Pt, RGBColor


# ─── Paleta (do checklist) ──────────────────────────────────────────────────

FONT_NAME = 'Segoe UI'

COLOR_TITLE_BG = '333333'       # cinza escuro — título principal
COLOR_SECTION_BG = '595959'     # cinza médio — cabeçalho de seção/tabela
COLOR_LABEL_BG = 'E8E8E8'       # cinza claro — labels
COLOR_ROW_ALT_BG = 'F5F5F5'     # cinza muito claro — zebrado
COLOR_WHITE = 'FFFFFF'
COLOR_TEXT_DARK = RGBColor(0x1A, 0x1A, 0x1A)
COLOR_TEXT_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
COLOR_GAP = RGBColor(0xC0, 0x00, 0x00)  # vermelho para alertas de gap

SIZE_TITLE = Pt(15)
SIZE_SECTION = Pt(11)
SIZE_HEADER = Pt(8)
SIZE_BODY = Pt(8)
SIZE_BODY_SMALL = Pt(8)  # unificado em 8pt — antes 7pt em listas/disclaimers


# ─── Helpers de baixo nível (formatação direta no XML) ───────────────────────

def _set_cell_shading(cell, color_hex: str):
    """Define cor de fundo da célula (XML direto)."""
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn('w:shd'))
    if shd is None:
        shd = OxmlElement('w:shd')
        tc_pr.append(shd)
    shd.set(qn('w:fill'), color_hex)
    shd.set(qn('w:val'), 'clear')


def _set_cell_text(cell, text: str, *, bold=False, size=SIZE_BODY,
                    color=None, align=None, font=FONT_NAME):
    """Limpa e define o conteúdo formatado da célula."""
    # Limpar parágrafos existentes (mantém o primeiro)
    cell.text = ''
    p = cell.paragraphs[0]
    if align is not None:
        p.alignment = align
    run = p.add_run(str(text or ''))
    run.font.name = font
    run.font.size = size
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    else:
        run.font.color.rgb = COLOR_TEXT_DARK
    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    return run


def _set_table_borders(table, color='BFBFBF'):
    """Aplica bordas finas em toda a tabela."""
    tbl_pr = table._element.find(qn('w:tblPr'))
    if tbl_pr is None:
        tbl_pr = OxmlElement('w:tblPr')
        table._element.insert(0, tbl_pr)
    tbl_borders = OxmlElement('w:tblBorders')
    for edge in ['top', 'left', 'bottom', 'right', 'insideH', 'insideV']:
        b = OxmlElement(f'w:{edge}')
        b.set(qn('w:val'), 'single')
        b.set(qn('w:sz'), '4')
        b.set(qn('w:space'), '0')
        b.set(qn('w:color'), color)
        tbl_borders.append(b)
    # Substituir se já existir
    existing = tbl_pr.find(qn('w:tblBorders'))
    if existing is not None:
        tbl_pr.remove(existing)
    tbl_pr.append(tbl_borders)


def _format_date(iso_str):
    """ISO → DD/MM/YYYY."""
    if not iso_str:
        return '—'
    try:
        if isinstance(iso_str, (date, datetime)):
            return iso_str.strftime('%d/%m/%Y')
        return datetime.fromisoformat(str(iso_str)[:10]).strftime('%d/%m/%Y')
    except (ValueError, TypeError):
        return str(iso_str)


def _format_period(periodo_dict):
    """{inicio, fim, dias} → '06/11/2022 → 25/04/2026 (1.266 dias)'."""
    if not periodo_dict:
        return '—'
    ini = _format_date(periodo_dict.get('inicio'))
    fim = _format_date(periodo_dict.get('fim'))
    dias = periodo_dict.get('dias', 0)
    return f"{ini} → {fim} ({dias} dias)"


# ─── Componentes do checklist ────────────────────────────────────────────────

def _add_titulo_principal(doc, texto: str):
    """Tabela 1x1 com fundo escuro e texto branco bold (igual checklist T0)."""
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cell = table.rows[0].cells[0]
    _set_cell_shading(cell, COLOR_TITLE_BG)
    _set_cell_text(cell, texto, bold=True, size=SIZE_TITLE,
                    color=COLOR_TEXT_WHITE,
                    align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_table_borders(table, color=COLOR_TITLE_BG)
    return table


def _add_secao_header(doc, texto: str):
    """Tabela 1x1 com fundo cinza médio e texto branco bold (igual T2)."""
    table = doc.add_table(rows=1, cols=1)
    cell = table.rows[0].cells[0]
    _set_cell_shading(cell, COLOR_SECTION_BG)
    _set_cell_text(cell, texto, bold=True, size=SIZE_SECTION,
                    color=COLOR_TEXT_WHITE)
    _set_table_borders(table, color=COLOR_SECTION_BG)
    return table


def _add_subtitulo(doc, texto: str):
    """Linha de texto pequena, em itálico (para descrições/disclaimers)."""
    p = doc.add_paragraph()
    run = p.add_run(texto)
    run.font.name = FONT_NAME
    run.font.size = SIZE_BODY_SMALL
    run.font.italic = True
    run.font.color.rgb = COLOR_TEXT_DARK
    return p


def _add_table_identificacao(doc, proc, relatorio):
    """Tabela 2 colunas LABEL:VALOR (igual T1 do checklist)."""
    rows = []

    # Vara + TRT
    vara = proc.get('vara') or '—'
    trt = proc.get('trt') or ''
    vara_trt = f"{vara} — {trt}" if trt else vara

    periodo = relatorio.get('periodo_exposto', {})
    periodo_str = _format_period(periodo)
    if proc.get('contrato_vigente'):
        periodo_str += '   [CONTRATO VIGENTE]'

    rows.append(('PROCESSO:', proc.get('numero')))
    rows.append(('VARA / TRT:', vara_trt))
    rows.append(('JUIZ:', proc.get('juiz')))
    rows.append(('RECLAMANTE:', proc.get('reclamante')))
    rows.append(('RECLAMADA:', proc.get('reclamada')))
    rows.append(('CARGO:', proc.get('cargo')))
    if proc.get('perito'):
        rows.append(('PERITO:', proc.get('perito')))
    rows.append(('PERÍODO EXPOSTO:', periodo_str))

    # Agentes
    insal = ', '.join(proc.get('insalubridade') or []) or 'Não declarada'
    peric = ', '.join(proc.get('periculosidade') or []) or 'Não declarada'
    rows.append(('INSALUBRIDADE (NR-15):', insal))
    rows.append(('PERICULOSIDADE (NR-16):', peric))
    nao_corr = relatorio.get('agentes_nao_correlacionados', [])
    if nao_corr:
        rows.append(('SEM CORRELAÇÃO¹:', ', '.join(nao_corr)))

    table = doc.add_table(rows=len(rows), cols=2)
    # Larguras
    for row in table.rows:
        row.cells[0].width = Cm(5.0)
        row.cells[1].width = Cm(12.0)
    for i, (label, value) in enumerate(rows):
        c0 = table.rows[i].cells[0]
        c1 = table.rows[i].cells[1]
        _set_cell_shading(c0, COLOR_LABEL_BG)
        _set_cell_text(c0, label, bold=True, size=SIZE_BODY)
        _set_cell_shading(c1, COLOR_WHITE)
        _set_cell_text(c1, value if value not in (None, '') else '—',
                        size=SIZE_BODY)
    _set_table_borders(table)

    if nao_corr:
        _add_subtitulo(doc,
            '¹ Agente identificado mas sem correlação automática '
            'na matriz NR — exige avaliação manual.')


def _add_table_matriz_epi(doc, coberturas):
    """Tabela 3 colunas: AGENTE / NR / EPIs requeridos."""
    if not coberturas:
        _add_subtitulo(doc, 'Nenhum agente correlacionado na matriz.')
        return

    # 1 linha cabeçalho + N agentes
    table = doc.add_table(rows=1 + len(coberturas), cols=3)
    headers = ['AGENTE', 'NR / ANEXO', 'EPI(S) REQUERIDO(S)']
    for ci, h in enumerate(headers):
        c = table.rows[0].cells[ci]
        _set_cell_shading(c, COLOR_SECTION_BG)
        _set_cell_text(c, h, bold=True, size=SIZE_HEADER,
                        color=COLOR_TEXT_WHITE)

    for ri, cob in enumerate(coberturas, start=1):
        row = table.rows[ri].cells
        bg = COLOR_ROW_ALT_BG if ri % 2 == 0 else COLOR_WHITE
        for c in row:
            _set_cell_shading(c, bg)
        _set_cell_text(row[0], cob['agente'].upper(), bold=True, size=SIZE_BODY)
        _set_cell_text(row[1], cob['nr'], size=SIZE_BODY)
        epis_str = '\n'.join(
            f"• {e['tipo']}" for e in cob.get('epis_requeridos', [])
        )
        _set_cell_text(row[2], epis_str, size=SIZE_BODY)

    _set_table_borders(table)


def _add_table_entregas(doc, entregas, enriched_cas=None):
    """Tabela cronológica das entregas com dados enriquecidos do catálogo.

    Quando enriched_cas tem dados para o CA, adiciona FABRICANTE e indica
    se a VALIDADE legal do CA está vencida (vermelho).
    """
    if not entregas:
        _add_subtitulo(doc, 'Nenhuma entrega de EPI registrada.')
        return

    enriched_cas = enriched_cas or {}
    sorted_e = sorted(entregas, key=lambda x: str(x.get('data_entrega', '')))

    # 6 colunas com fabricante e validade do CA (era 5)
    table = doc.add_table(rows=1 + len(sorted_e), cols=6)
    headers = ['DATA', 'DESCRIÇÃO', 'CA', 'FABRICANTE', 'VAL. CA', 'QTD']
    for ci, h in enumerate(headers):
        c = table.rows[0].cells[ci]
        _set_cell_shading(c, COLOR_SECTION_BG)
        _set_cell_text(c, h, bold=True, size=SIZE_HEADER,
                        color=COLOR_TEXT_WHITE,
                        align=WD_ALIGN_PARAGRAPH.CENTER)

    for ri, e in enumerate(sorted_e, start=1):
        row = table.rows[ri].cells
        bg = COLOR_ROW_ALT_BG if ri % 2 == 0 else COLOR_WHITE
        for c in row:
            _set_cell_shading(c, bg)

        ca_raw = str(e.get('ca') or '').strip()
        ca_clean = ca_raw.replace('CA', '').replace(' ', '')
        info = enriched_cas.get(ca_clean) if ca_clean and ca_clean.isdigit() else None

        _set_cell_text(row[0], _format_date(e.get('data_entrega')),
                        size=SIZE_BODY,
                        align=WD_ALIGN_PARAGRAPH.CENTER)
        _set_cell_text(row[1], e.get('descricao') or '—', size=SIZE_BODY)
        _set_cell_text(row[2], ca_clean if ca_clean and ca_clean != 'None' else '—',
                        size=SIZE_BODY,
                        align=WD_ALIGN_PARAGRAPH.CENTER)

        # Fabricante (se enriquecido)
        fabricante = (info or {}).get('fabricante') or '—'
        _set_cell_text(row[3], fabricante[:30], size=SIZE_BODY)

        # Validade do CA (com cor vermelha se vencido)
        if info and info.get('validade'):
            val_str = info['validade'].strftime('%d/%m/%Y') if hasattr(
                info['validade'], 'strftime') else str(info['validade'])[:10]
            if info.get('validade_status') == 'vencido':
                val_str = f'⚠ {val_str}'
                _set_cell_text(row[4], val_str, bold=True, size=SIZE_BODY,
                                color=COLOR_GAP,
                                align=WD_ALIGN_PARAGRAPH.CENTER)
            else:
                _set_cell_text(row[4], val_str, size=SIZE_BODY,
                                align=WD_ALIGN_PARAGRAPH.CENTER)
        else:
            _set_cell_text(row[4], '—', size=SIZE_BODY,
                            align=WD_ALIGN_PARAGRAPH.CENTER)

        _set_cell_text(row[5], str(e.get('quantidade') or '—'),
                        size=SIZE_BODY,
                        align=WD_ALIGN_PARAGRAPH.CENTER)

    _set_table_borders(table)


def _add_section_cobertura_agente(doc, cob):
    """Bloco de análise por agente: cabeçalho + tabela compacta + listas."""
    # Cabeçalho do agente (mesmo estilo dos cabeçalhos de seção, mas em laranja-cinza)
    table = doc.add_table(rows=1, cols=1)
    cell = table.rows[0].cells[0]
    _set_cell_shading(cell, '7F7F7F')   # tom intermediário entre seção e label
    _set_cell_text(cell,
                    f"{cob['agente'].upper()}  •  {cob['nr']}",
                    bold=True, size=SIZE_HEADER,
                    color=COLOR_TEXT_WHITE)
    _set_table_borders(table, color='7F7F7F')

    # Cobertura — tabela 2x4 compacta
    cob_table = doc.add_table(rows=2, cols=4)
    headers = ['DIAS EXPOSTOS', 'DIAS COBERTOS', 'DIAS DESCOBERTOS', 'COBERTURA']
    values = [
        str(cob['periodo_exposto']['dias']),
        str(cob['dias_cobertos']),
        str(cob['dias_descobertos']),
        f"{cob['pct_cobertura']}%",
    ]
    for ci, h in enumerate(headers):
        c = cob_table.rows[0].cells[ci]
        _set_cell_shading(c, COLOR_LABEL_BG)
        _set_cell_text(c, h, bold=True, size=SIZE_BODY_SMALL,
                        align=WD_ALIGN_PARAGRAPH.CENTER)
    for ci, v in enumerate(values):
        c = cob_table.rows[1].cells[ci]
        _set_cell_shading(c, COLOR_WHITE)
        # Vermelho se cobertura < 50% (na última coluna)
        text_color = COLOR_GAP if ci == 3 and cob['pct_cobertura'] < 50 else COLOR_TEXT_DARK
        _set_cell_text(c, v, bold=(ci == 3), size=SIZE_BODY,
                        color=text_color,
                        align=WD_ALIGN_PARAGRAPH.CENTER)
    _set_table_borders(cob_table)

    # EPIs requeridos
    if cob.get('epis_requeridos'):
        p = doc.add_paragraph()
        run = p.add_run('EPIS REQUERIDOS PELA NR:')
        run.font.name = FONT_NAME
        run.font.size = SIZE_BODY
        run.font.bold = True
        run.font.color.rgb = COLOR_TEXT_DARK
        for epi in cob['epis_requeridos']:
            p = doc.add_paragraph()
            r = p.add_run(
                f"   •  {epi['tipo']}  "
                f"(validade prática: {epi.get('validade_default_dias', '?')} dias)"
            )
            r.font.name = FONT_NAME
            r.font.size = SIZE_BODY_SMALL
            r.font.color.rgb = COLOR_TEXT_DARK

    # Entregas relevantes
    p = doc.add_paragraph()
    run = p.add_run('ENTREGAS REGISTRADAS PARA ESTE AGENTE:')
    run.font.name = FONT_NAME
    run.font.size = SIZE_BODY
    run.font.bold = True
    run.font.color.rgb = COLOR_TEXT_DARK
    if cob.get('entregas_relevantes'):
        for e in cob['entregas_relevantes']:
            txt = (f"   •  {_format_date(e['data_entrega'])} — "
                   f"{e['descricao']} (CA {e['ca'] or '—'}) — "
                   f"qtd {e['quantidade']} — cobre até {_format_date(e['cobre_ate'])}")
            p = doc.add_paragraph()
            r = p.add_run(txt)
            r.font.name = FONT_NAME
            r.font.size = SIZE_BODY_SMALL
            r.font.color.rgb = COLOR_TEXT_DARK
    else:
        p = doc.add_paragraph()
        r = p.add_run('   Nenhuma entrega registrada.')
        r.font.name = FONT_NAME
        r.font.size = SIZE_BODY_SMALL
        r.font.italic = True
        r.font.color.rgb = COLOR_TEXT_DARK

    # Intervalos descobertos
    if cob.get('intervalos_descobertos'):
        p = doc.add_paragraph()
        run = p.add_run('INTERVALOS SEM REGISTRO DE EPI VÁLIDO:')
        run.font.name = FONT_NAME
        run.font.size = SIZE_BODY
        run.font.bold = True
        run.font.color.rgb = COLOR_GAP
        for periodo in cob['intervalos_descobertos']:
            txt = (f"   ⚠  {_format_date(periodo['inicio'])} → "
                   f"{_format_date(periodo['fim'])}  "
                   f"({periodo['dias']} dias)")
            p = doc.add_paragraph()
            r = p.add_run(txt)
            r.font.name = FONT_NAME
            r.font.size = SIZE_BODY_SMALL
            r.font.bold = True
            r.font.color.rgb = COLOR_GAP

    # Observações
    if cob.get('observacoes'):
        p = doc.add_paragraph()
        run = p.add_run('OBSERVAÇÕES AUTOMÁTICAS:')
        run.font.name = FONT_NAME
        run.font.size = SIZE_BODY
        run.font.bold = True
        run.font.color.rgb = COLOR_TEXT_DARK
        for obs in cob['observacoes']:
            p = doc.add_paragraph()
            r = p.add_run(f'   •  {obs}')
            r.font.name = FONT_NAME
            r.font.size = SIZE_BODY_SMALL
            r.font.color.rgb = COLOR_TEXT_DARK


# ─── Função principal ────────────────────────────────────────────────────────

def write_docx(relatorio: dict, output_path: Path) -> Path:
    """Gera o DOCX no estilo do CHECKLIST DE PERÍCIA JUDICIAL."""
    doc = Document()

    # Estilo padrão Normal — Segoe UI
    style_normal = doc.styles['Normal']
    style_normal.font.name = FONT_NAME
    style_normal.font.size = SIZE_BODY

    # Margens (mesmas do checklist)
    for sec in doc.sections:
        sec.left_margin = Cm(1.5)
        sec.right_margin = Cm(1.5)
        sec.top_margin = Cm(1.5)
        sec.bottom_margin = Cm(1.5)

    proc = relatorio['processo']
    coberturas = relatorio.get('coberturas_por_agente', [])

    # ── Título principal ────────────────────────────────────────────────
    _add_titulo_principal(doc, 'RELATÓRIO PERICIAL DE EQUIPAMENTOS DE PROTEÇÃO INDIVIDUAL')

    # Subtítulo: data de geração
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(
        f"Gerado em {datetime.now().strftime('%d/%m/%Y às %H:%M')}  •  "
        f"Versão da matriz: {relatorio['meta'].get('versao_matriz', '?')}"
    )
    r.font.name = FONT_NAME
    r.font.size = SIZE_BODY_SMALL
    r.font.italic = True
    r.font.color.rgb = COLOR_TEXT_DARK

    doc.add_paragraph()

    # ── 1. IDENTIFICAÇÃO ────────────────────────────────────────────────
    _add_secao_header(doc, '1. IDENTIFICAÇÃO')
    _add_table_identificacao(doc, proc, relatorio)

    doc.add_paragraph()

    # ── 2. EPIS REQUERIDOS POR AGENTE ───────────────────────────────────
    _add_secao_header(doc, '2. EPIS REQUERIDOS POR AGENTE  (MATRIZ NR-15 / NR-16)')
    _add_table_matriz_epi(doc, coberturas)

    doc.add_paragraph()

    # ── 3. EPIS ENTREGUES ───────────────────────────────────────────────
    _add_secao_header(doc, '3. EPIS ENTREGUES')
    enriched_cas = relatorio.get('enriched_cas', {})
    n_enriquecidos = sum(1 for v in enriched_cas.values()
                         if v and v.get('enriquecido'))
    sub = f"Total de entregas registradas: {len(relatorio['entregas'])}"
    if enriched_cas:
        sub += (f"  •  CAs com dados públicos: "
                f"{n_enriquecidos}/{len(enriched_cas)}")
    cas_vencidos = relatorio.get('cas_vencidos', [])
    if cas_vencidos:
        sub += f"  •  CAs VENCIDOS: {len(cas_vencidos)}"
    _add_subtitulo(doc, sub)
    _add_table_entregas(doc, relatorio['entregas'], enriched_cas=enriched_cas)

    doc.add_paragraph()

    # ── 4. ANÁLISE DE COBERTURA POR AGENTE ──────────────────────────────
    _add_secao_header(doc, '4. ANÁLISE DE COBERTURA POR AGENTE')
    _add_subtitulo(doc,
        'Para cada agente declarado, comparação entre EPIs requeridos e '
        'entregas registradas, com análise temporal de períodos cobertos vs '
        'descobertos.')

    if not coberturas:
        _add_subtitulo(doc, 'Sem agentes correlacionados na matriz.')
    else:
        for cob in coberturas:
            doc.add_paragraph()
            _add_section_cobertura_agente(doc, cob)

    # Salvar
    doc.save(str(output_path))
    return output_path
