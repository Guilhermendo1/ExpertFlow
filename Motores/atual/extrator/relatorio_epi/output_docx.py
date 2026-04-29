"""Gerador DOCX do Relatório Pericial de EPIs.

Layout em 8 seções:
  1. Cabeçalho do processo
  2. Agentes declarados
  3. EPIs requeridos por agente (matriz)
  4. EPIs entregues (cronológico)
  5. Análise de cobertura por agente
  6. Análise de gaps temporais
  7. Alertas de qualidade
  8. Conclusão pericial (campo aberto para perito preencher)

Usa python-docx (já em pyproject.toml).
"""
from __future__ import annotations

from datetime import datetime, date
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor


# ─── Helpers de formatação ───────────────────────────────────────────────────

def _add_heading(doc, text, level=1):
    h = doc.add_heading(text, level=level)
    return h


def _add_para(doc, text, bold=False, italic=False, size=11):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.size = Pt(size)
    return p


def _add_kv(doc, label, value):
    """Linha 'Label: valor' com label em bold."""
    p = doc.add_paragraph()
    r1 = p.add_run(f'{label}: ')
    r1.bold = True
    p.add_run(str(value or '—'))
    return p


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


# _add_status_checkboxes removido — perito assina o laudo principal,
# status do agente fica embutido no texto da seção de cobertura.


# ─── Geração de tabelas ──────────────────────────────────────────────────────

def _table_entregas(doc, entregas):
    """Tabela cronológica de todas as entregas."""
    if not entregas:
        _add_para(doc, 'Nenhuma entrega de EPI registrada.', italic=True)
        return
    table = doc.add_table(rows=1, cols=5)
    table.style = 'Light Grid Accent 1'
    hdr = table.rows[0].cells
    for i, h in enumerate(['Data', 'Descrição', 'CA', 'Qtd', 'Assinado']):
        hdr[i].text = h
        for run in hdr[i].paragraphs[0].runs:
            run.bold = True

    # Ordenar por data
    sorted_e = sorted(entregas, key=lambda x: str(x.get('data_entrega', '')))
    for e in sorted_e:
        row = table.add_row().cells
        row[0].text = _format_date(e.get('data_entrega'))
        row[1].text = e.get('descricao') or '—'
        ca = str(e.get('ca') or '').strip()
        row[2].text = ca if ca and ca != 'None' else '—'
        row[3].text = str(e.get('quantidade') or '—')
        assin = e.get('assinatura')
        row[4].text = 'Sim' if assin in (True, 'True', 'true') else 'Não'


def _table_epi_matriz(doc, coberturas):
    """Tabela: Agente → EPI requerido (matriz NR)."""
    if not coberturas:
        _add_para(doc, 'Nenhum agente correlacionado.', italic=True)
        return
    table = doc.add_table(rows=1, cols=3)
    table.style = 'Light Grid Accent 1'
    hdr = table.rows[0].cells
    for i, h in enumerate(['Agente', 'NR / Anexo', 'EPI(s) requerido(s)']):
        hdr[i].text = h
        for run in hdr[i].paragraphs[0].runs:
            run.bold = True

    for cob in coberturas:
        row = table.add_row().cells
        row[0].text = cob['agente']
        row[1].text = cob['nr']
        epis_str = '\n'.join(
            f"• {e['tipo']}" for e in cob.get('epis_requeridos', [])
        )
        row[2].text = epis_str


def _section_cobertura_por_agente(doc, cob):
    """Seção detalhada de 1 agente: cobertura, gaps, observações."""
    _add_heading(doc, f"{cob['agente']} ({cob['nr']})", level=2)
    _add_kv(doc, 'Cobertura', f"{cob['pct_cobertura']}% — "
            f"{cob['dias_cobertos']} dias cobertos / "
            f"{cob['dias_descobertos']} dias descobertos "
            f"(de {cob['periodo_exposto']['dias']} dias expostos)")

    # EPIs requeridos
    if cob.get('epis_requeridos'):
        _add_para(doc, 'EPIs requeridos pela NR:', bold=True)
        for epi in cob['epis_requeridos']:
            _add_para(doc,
                f"  • {epi['tipo']} (validade prática conservadora: "
                f"{epi.get('validade_default_dias', '?')} dias)",
                size=10)

    # Entregas relevantes
    if cob.get('entregas_relevantes'):
        _add_para(doc, 'Entregas registradas:', bold=True)
        for e in cob['entregas_relevantes']:
            txt = (f"  • {_format_date(e['data_entrega'])} — "
                   f"{e['descricao']} (CA {e['ca'] or '—'}) — "
                   f"qtd {e['quantidade']} — cobre até "
                   f"{_format_date(e['cobre_ate'])}")
            _add_para(doc, txt, size=10)
    else:
        _add_para(doc, 'Nenhuma entrega registrada para este agente.',
                  italic=True)

    # Intervalos descobertos
    if cob.get('intervalos_descobertos'):
        _add_para(doc, 'Intervalos sem registro de EPI válido:', bold=True)
        for p in cob['intervalos_descobertos']:
            txt = (f"  ⚠ {_format_date(p['inicio'])} → {_format_date(p['fim'])} "
                   f"({p['dias']} dias)")
            par = doc.add_paragraph(txt)
            par.runs[0].font.color.rgb = RGBColor(0xC0, 0x00, 0x00)

    # Observações automáticas (mantidas — informam o perito sobre EPIs faltantes)
    if cob.get('observacoes'):
        _add_para(doc, 'Observações automáticas:', bold=True)
        for obs in cob['observacoes']:
            _add_para(doc, f'  • {obs}', size=10)


# ─── Função principal ────────────────────────────────────────────────────────

def write_docx(relatorio: dict, output_path: Path) -> Path:
    """Gera o DOCX do relatório.

    Args:
        relatorio: dict produzido por gerar_relatorio.gerar()
        output_path: caminho do arquivo .docx

    Returns:
        Path do arquivo gerado.
    """
    doc = Document()

    # Margens enxutas para caber tabelas
    for sec in doc.sections:
        sec.left_margin = Cm(2)
        sec.right_margin = Cm(2)
        sec.top_margin = Cm(2)
        sec.bottom_margin = Cm(2)

    proc = relatorio['processo']
    coberturas = relatorio.get('coberturas_por_agente', [])

    # ── Cabeçalho ────────────────────────────────────────────────
    title = doc.add_heading('RELATÓRIO PERICIAL DE EQUIPAMENTOS DE PROTEÇÃO INDIVIDUAL', 0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(
        f"Gerado em {datetime.now().strftime('%d/%m/%Y às %H:%M')} | "
        f"Versão da matriz: {relatorio['meta'].get('versao_matriz', '?')}"
    ).italic = True

    doc.add_paragraph()

    # ── 1. Identificação (tabela condensada — combina antiga 1+2) ────────
    _add_heading(doc, '1. Identificação', level=1)
    _table_identificacao(doc, proc, relatorio)

    # ── 2. EPIs Requeridos por Agente ────────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '2. EPIs Requeridos por Agente (Matriz NR-15/16)', level=1)
    _table_epi_matriz(doc, coberturas)

    # ── 3. EPIs Entregues (cronológico) ──────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '3. EPIs Entregues', level=1)
    _add_para(doc,
              f'Total de entregas registradas: {len(relatorio["entregas"])}',
              bold=True)
    _table_entregas(doc, relatorio['entregas'])

    # ── 4. Análise de Cobertura por Agente ───────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '4. Análise de Cobertura por Agente', level=1)
    _add_para(doc,
              'Para cada agente declarado, comparação entre EPIs requeridos e '
              'entregas registradas, com análise temporal de períodos cobertos '
              'vs descobertos.', italic=True, size=10)
    if not coberturas:
        _add_para(doc, 'Sem agentes correlacionados na matriz.', italic=True)
    for cob in coberturas:
        doc.add_paragraph()
        _section_cobertura_por_agente(doc, cob)

    # Salvar
    doc.save(str(output_path))
    return output_path


def _table_identificacao(doc, proc, relatorio):
    """Tabela compacta com todos os dados de identificação do processo
    (combina antigas seções 1 e 2)."""
    table = doc.add_table(rows=0, cols=2)
    table.style = 'Light Grid Accent 1'

    def add_row(label, value):
        row = table.add_row().cells
        row[0].text = label
        for run in row[0].paragraphs[0].runs:
            run.bold = True
        row[1].text = str(value or '—')

    # Vara + TRT em uma linha
    vara = proc.get('vara') or '—'
    trt = proc.get('trt') or '—'
    vara_trt = f"{vara} — {trt}" if trt and trt != '—' else vara

    # Período + status do contrato
    periodo_dict = relatorio.get('periodo_exposto', {})
    periodo_str = _format_period(periodo_dict)
    if proc.get('contrato_vigente'):
        periodo_str += '  [CONTRATO VIGENTE]'

    add_row('Processo', proc.get('numero'))
    add_row('Vara / TRT', vara_trt)
    add_row('Juiz', proc.get('juiz'))
    add_row('Reclamante', proc.get('reclamante'))
    add_row('Reclamada', proc.get('reclamada'))
    add_row('Cargo', proc.get('cargo'))
    if proc.get('perito'):
        add_row('Perito', proc.get('perito'))
    add_row('Período exposto', periodo_str)

    # Agentes (insal + peric)
    insal = ', '.join(proc.get('insalubridade') or []) or 'Não declarada'
    peric = ', '.join(proc.get('periculosidade') or []) or 'Não declarada'
    add_row('Insalubridade (NR-15)', insal)
    add_row('Periculosidade (NR-16)', peric)

    # Agentes sem matriz
    nao_corr = relatorio.get('agentes_nao_correlacionados', [])
    if nao_corr:
        add_row('Sem matriz (avaliação manual)',
                ', '.join(nao_corr))
