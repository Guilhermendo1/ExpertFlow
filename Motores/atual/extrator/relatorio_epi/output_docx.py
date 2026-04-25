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


def _add_status_checkboxes(doc):
    """Linha com checkboxes para o perito marcar."""
    p = doc.add_paragraph()
    p.add_run('STATUS: ').bold = True
    p.add_run('☐ ATENDE   ☐ PARCIAL   ☐ NÃO ATENDE   ☐ INSUFICIENTE   ☑ VERIFICAR')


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
    """Seção detalhada de 1 agente: cobertura, gaps, status (perito)."""
    _add_heading(doc, f"Agente: {cob['agente']}", level=2)
    _add_kv(doc, 'NR/Anexo', cob['nr'])
    _add_kv(doc, 'Tipo', cob['tipo'].capitalize())
    _add_kv(doc, 'Período exposto', _format_period(cob['periodo_exposto']))
    _add_kv(doc, 'Cobertura', f"{cob['pct_cobertura']}% "
            f"({cob['dias_cobertos']} dias cobertos / "
            f"{cob['dias_descobertos']} dias descobertos)")

    # EPIs requeridos
    if cob.get('epis_requeridos'):
        _add_para(doc, 'EPIs requeridos:', bold=True)
        for epi in cob['epis_requeridos']:
            _add_para(doc,
                f"  • {epi['tipo']} (validade prática conservadora: "
                f"{epi.get('validade_default_dias', '?')} dias)")

    # Entregas relevantes
    if cob.get('entregas_relevantes'):
        _add_para(doc, 'Entregas registradas para este agente:', bold=True)
        for e in cob['entregas_relevantes']:
            txt = (f"  • {_format_date(e['data_entrega'])} — "
                   f"{e['descricao']} (CA {e['ca'] or '—'}) — "
                   f"qtd {e['quantidade']} — "
                   f"cobre até {_format_date(e['cobre_ate'])}")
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
    else:
        _add_para(doc, 'Sem intervalos descobertos.', italic=True)

    # Observações automáticas
    if cob.get('observacoes'):
        _add_para(doc, 'Observações automáticas:', bold=True)
        for obs in cob['observacoes']:
            _add_para(doc, f'  • {obs}', size=10)

    # Campo aberto para o perito
    _add_para(doc, '─' * 60, italic=True)
    _add_status_checkboxes(doc)
    _add_para(doc, 'Justificativa pericial:', bold=True)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)
    _add_para(doc, '─' * 60, italic=True)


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

    # ── 1. Cabeçalho ─────────────────────────────────────────────
    title = doc.add_heading('RELATÓRIO PERICIAL DE EQUIPAMENTOS DE PROTEÇÃO INDIVIDUAL', 0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(
        f"Gerado em {datetime.now().strftime('%d/%m/%Y às %H:%M')} | "
        f"Versão da matriz: {relatorio['meta'].get('versao_matriz', '?')}"
    ).italic = True

    doc.add_paragraph()

    _add_heading(doc, '1. Identificação do Processo', level=1)
    _add_kv(doc, 'Número do Processo', proc.get('numero'))
    _add_kv(doc, 'Vara', proc.get('vara'))
    _add_kv(doc, 'TRT', proc.get('trt'))
    _add_kv(doc, 'Juiz', proc.get('juiz'))
    _add_kv(doc, 'Reclamante', proc.get('reclamante'))
    _add_kv(doc, 'Reclamada', proc.get('reclamada'))
    _add_kv(doc, 'Cargo', proc.get('cargo'))
    _add_kv(doc, 'Perito Responsável', proc.get('perito'))
    _add_kv(doc, 'Admissão', _format_date(proc.get('admissao')))
    if proc.get('contrato_vigente'):
        _add_kv(doc, 'Demissão', 'Contrato VIGENTE')
    else:
        _add_kv(doc, 'Demissão', _format_date(proc.get('demissao')))
    _add_kv(doc, 'Período exposto total', _format_period(relatorio['periodo_exposto']))

    # ── 2. Agentes Declarados ────────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '2. Agentes Insalubres / Periculosos Declarados', level=1)
    if proc.get('insalubridade'):
        _add_kv(doc, 'Insalubridade (NR-15)', ' | '.join(proc['insalubridade']))
    else:
        _add_kv(doc, 'Insalubridade (NR-15)', 'Não declarada')
    if proc.get('periculosidade'):
        _add_kv(doc, 'Periculosidade (NR-16)', ' | '.join(proc['periculosidade']))
    else:
        _add_kv(doc, 'Periculosidade (NR-16)', 'Não declarada')
    nao_corr = relatorio.get('agentes_nao_correlacionados', [])
    if nao_corr:
        _add_kv(doc, 'Agentes sem correlação na matriz',
                ', '.join(nao_corr) + ' (exigem avaliação manual)')

    # ── 3. EPIs Requeridos por Agente ────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '3. EPIs Requeridos por Agente (Matriz NR-15/16)', level=1)
    _table_epi_matriz(doc, coberturas)

    # ── 4. EPIs Entregues ─────────────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '4. EPIs Entregues (Cronológico)', level=1)
    _add_para(doc,
              f'Total de entregas registradas: {len(relatorio["entregas"])}',
              bold=True)
    _table_entregas(doc, relatorio['entregas'])

    # ── 5. Análise de Cobertura por Agente ────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '5. Análise de Cobertura por Agente', level=1)
    _add_para(doc,
              'Para cada agente declarado, comparação entre EPIs requeridos e '
              'entregas registradas, com análise temporal de períodos cobertos '
              'vs descobertos. Sistema apresenta os fatos; perito classifica '
              'tecnicamente.', italic=True)
    if not coberturas:
        _add_para(doc, 'Sem agentes correlacionados na matriz.', italic=True)
    for cob in coberturas:
        doc.add_paragraph()
        _section_cobertura_por_agente(doc, cob)

    # ── 6. Alertas Automáticos ───────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '6. Alertas Automáticos', level=1)
    alertas = relatorio.get('alertas', [])
    if not alertas:
        _add_para(doc, 'Nenhum alerta automático.', italic=True)
    else:
        for alerta in alertas:
            par = doc.add_paragraph(f'⚠ {alerta}')
            par.runs[0].font.color.rgb = RGBColor(0xC0, 0x60, 0x00)

    # ── 7. Conclusão Pericial ────────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '7. Conclusão Pericial', level=1)
    _add_para(doc,
              'Síntese da análise por agente. Status default = VERIFICAR. '
              'Perito deve revisar cada agente e firmar conclusão técnica '
              'considerando: jurisprudência da vara, condições reais de uso, '
              'recomendações de fabricantes para os CAs específicos.',
              italic=True)
    doc.add_paragraph()
    table = doc.add_table(rows=1, cols=3)
    table.style = 'Light Grid Accent 1'
    hdr = table.rows[0].cells
    for i, h in enumerate(['Agente', 'Cobertura', 'Status (perito decide)']):
        hdr[i].text = h
        for run in hdr[i].paragraphs[0].runs:
            run.bold = True
    for cob in coberturas:
        row = table.add_row().cells
        row[0].text = f"{cob['agente']} ({cob['tipo']})"
        row[1].text = f"{cob['pct_cobertura']}%"
        row[2].text = cob.get('status_pericial', 'VERIFICAR')

    doc.add_paragraph()
    _add_para(doc, 'Conclusão final do perito:', bold=True)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)
    doc.add_paragraph(' ' * 80)

    # ── 8. Disclaimer ────────────────────────────────────────────
    doc.add_paragraph()
    _add_heading(doc, '8. Sobre este Relatório', level=1)
    _add_para(doc,
        'Este relatório é uma FERRAMENTA DE APOIO ao perito, gerada '
        'automaticamente pelo sistema SmartFlow.',
        italic=True, size=10)
    _add_para(doc,
        'Validades práticas de EPI são CONSERVADORAS, baseadas em NR-6, NR-15, '
        'NR-16, Anvisa e recomendações de fabricantes. A validade real pode '
        'variar conforme: CA específico, condições de uso, exposição e '
        'higienização. Perito deve sempre verificar.',
        italic=True, size=10)
    _add_para(doc,
        'Sistema NÃO determina se há gap pericialmente relevante. Apresenta '
        'os fatos calculados (datas, períodos, intervalos sem cobertura) e '
        'cabe ao perito CLASSIFICAR cada caso considerando jurisprudência da '
        'vara e demais elementos do processo.',
        italic=True, size=10)

    # Salvar
    doc.save(str(output_path))
    return output_path
