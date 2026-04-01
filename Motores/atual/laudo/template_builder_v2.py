#!/usr/bin/env python3
"""
template_builder_v2.py — Gerador de Templates de Laudo Pericial v2.0

Evolução do template_builder.py v1.1:
  - Lê N laudos (5 recomendado) em vez de 1
  - Detecta padrões comuns via StyleAnalyzer
  - Identifica campos dinâmicos via FieldDetector
  - Gera templates automaticamente (INS, PER, INS+PER)
  - Preserva estilo XML original do perito
  - Gera perfil_estilo.json e relatório de validação

Uso:
  python3 template_builder_v2.py "Base_Conhecimento/Laudos_Referencia/Anna_Paula/" --perito "Anna Paula Marsiglia"
  python3 template_builder_v2.py "pasta_laudos/" --perito "Gilmara Fais" --output Templates/Gilmara_Fais/

v2.0: Multi-laudo, style analyzer, field detector, variantes automáticas.
"""

import os, sys, re, json, copy, shutil, zipfile, tempfile
import xml.etree.ElementTree as ET
from collections import OrderedDict, Counter
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

# Importar módulos locais
sys.path.insert(0, str(Path(__file__).parent))
from style_analyzer import StyleAnalyzer, LaudoProfile, PeritoStyle
from field_detector import FieldDetector, FieldMap, CAMPOS_OBRIGATORIOS

# ─── Namespaces XML ──────────────────────────────────────────────────────────
NS = {
    'w':  'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r':  'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'a':  'http://schemas.openxmlformats.org/drawingml/2006/main',
    'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006',
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

W = NS['w']


# ─── Cross-run replacement (do v1.1) ────────────────────────────────────────

def _get_full_text(p_elem):
    """Obtém texto completo de um parágrafo juntando todos os runs."""
    texts = []
    for t in p_elem.iter(f'{{{W}}}t'):
        if t.text:
            texts.append(t.text)
    return ''.join(texts)


def _replace_in_paragraph(p_elem, old_text, new_text):
    """
    Substitui texto em um parágrafo, lidando com runs fragmentados.
    Funciona mesmo quando o texto está dividido entre múltiplos w:r/w:t.
    """
    full = _get_full_text(p_elem)
    if old_text not in full:
        return False

    # Coletar todos os runs com texto
    runs = []
    for r in p_elem.iter(f'{{{W}}}r'):
        t = r.find(f'{{{W}}}t')
        if t is not None and t.text:
            runs.append((r, t))

    # Reconstruir texto concatenado e mapear posições
    concat = ''
    positions = []  # (run_idx, char_start, char_end)
    for idx, (r, t) in enumerate(runs):
        start = len(concat)
        concat += t.text
        positions.append((idx, start, len(concat)))

    # Encontrar ocorrência
    find_pos = concat.find(old_text)
    if find_pos == -1:
        return False

    end_pos = find_pos + len(old_text)

    # Determinar quais runs são afetados
    affected = []
    for idx, start, end in positions:
        if end > find_pos and start < end_pos:
            affected.append(idx)

    if not affected:
        return False

    # Substituir: primeiro run recebe o texto novo, os demais ficam vazios
    first_idx = affected[0]
    r_first, t_first = runs[first_idx]

    # Calcular prefixo e sufixo que ficam do primeiro e último run
    _, first_start, first_end = positions[first_idx]
    prefix = t_first.text[:find_pos - first_start]

    last_idx = affected[-1]
    _, last_start, last_end = positions[last_idx]
    r_last, t_last = runs[last_idx]
    suffix = t_last.text[end_pos - last_start:]

    t_first.text = prefix + new_text + (suffix if first_idx == last_idx else '')
    if t_first.text:
        t_first.set(f'{{{W}}}space', 'preserve')

    # Limpar runs intermediários e último (se diferente do primeiro)
    for mid_idx in affected[1:]:
        _, _, _ = positions[mid_idx]
        r_mid, t_mid = runs[mid_idx]
        if mid_idx == last_idx and first_idx != last_idx:
            t_mid.text = suffix
        else:
            t_mid.text = ''

    return True


def _replace_all_in_body(body, old_text, new_text, max_replacements=50):
    """Substitui em todos os parágrafos do body."""
    count = 0
    for p in body.iter(f'{{{W}}}p'):
        while old_text in _get_full_text(p) and count < max_replacements:
            if _replace_in_paragraph(p, old_text, new_text):
                count += 1
            else:
                break
    return count


# ─── Template Builder v2 ────────────────────────────────────────────────────

class TemplateBuilderV2:
    """Gera templates a partir de N laudos de referência."""

    def __init__(self):
        self.analyzer = StyleAnalyzer()
        self.detector = FieldDetector()

    def build(self, laudos_dir: str, perito_nome: str,
              output_dir: str = None) -> dict:
        """
        Pipeline completo de geração de templates.

        Args:
            laudos_dir: pasta com N laudos .docx do perito
            perito_nome: nome do perito
            output_dir: pasta de saída (default: Templates/{Perito}/)

        Returns:
            dict com resultados (templates gerados, relatório, etc.)
        """
        laudos_path = Path(laudos_dir)
        docx_files = sorted(laudos_path.glob('*.docx'))

        if not docx_files:
            raise FileNotFoundError(f"Nenhum .docx em {laudos_dir}")

        print(f"{'='*60}")
        print(f"Template Builder v2.0 — {perito_nome}")
        print(f"{'='*60}")
        print(f"Laudos: {len(docx_files)}")

        # ── FASE 1: COLETA ──
        print(f"\n{'─'*40}")
        print("FASE 1: COLETA E ANÁLISE")
        print(f"{'─'*40}")

        profiles = []
        for f in docx_files:
            try:
                profile = self.analyzer.analyze(str(f))
                profiles.append(profile)
            except Exception as e:
                print(f"  ERRO em {f.name}: {e}")

        if len(profiles) < 2:
            raise ValueError(f"Precisamos de 2+ laudos válidos (encontrados: {len(profiles)})")

        # ── FASE 2: ANÁLISE DE ESTRUTURA ──
        print(f"\n{'─'*40}")
        print("FASE 2: ANÁLISE DE ESTRUTURA")
        print(f"{'─'*40}")

        perito_style = self.analyzer.compare(profiles, perito_nome)

        # ── FASE 3: DETECÇÃO DE CAMPOS ──
        print(f"\n{'─'*40}")
        print("FASE 3: DETECÇÃO DE CAMPOS DINÂMICOS")
        print(f"{'─'*40}")

        field_map = self.detector.detect(profiles)

        # ── FASE 4: GERAÇÃO DOS TEMPLATES ──
        print(f"\n{'─'*40}")
        print("FASE 4: GERAÇÃO DOS TEMPLATES")
        print(f"{'─'*40}")

        # Selecionar laudo base (o mais completo)
        base_idx = self._select_base_laudo(profiles)
        base_file = docx_files[base_idx]
        print(f"  Laudo base: {base_file.name} (score mais alto)")

        # Determinar output
        if output_dir is None:
            perito_folder = perito_nome.replace(' ', '_')
            output_path = laudos_path.parent.parent.parent / 'Templates' / perito_folder
        else:
            output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Gerar templates
        templates_gerados = self._generate_templates(
            base_file, profiles[base_idx], field_map, perito_nome, output_path
        )

        # ── FASE 5: VALIDAÇÃO ──
        print(f"\n{'─'*40}")
        print("FASE 5: VALIDAÇÃO")
        print(f"{'─'*40}")

        validation = self._validate(templates_gerados, field_map, perito_style)

        # ── SALVAR ARTEFATOS ──
        self._save_artifacts(
            output_path, perito_nome, perito_style, field_map,
            profiles, templates_gerados, validation
        )

        print(f"\n{'='*60}")
        print(f"CONCLUÍDO — {len(templates_gerados)} templates gerados")
        print(f"Cobertura: {field_map.cobertura:.0f}%")
        print(f"Output: {output_path}")
        print(f"{'='*60}")

        return {
            'templates': templates_gerados,
            'cobertura': field_map.cobertura,
            'output_dir': str(output_path),
            'validation': validation,
        }

    def _select_base_laudo(self, profiles: List[LaudoProfile]) -> int:
        """Escolhe o laudo mais completo como base para o template."""
        scores = []
        for i, p in enumerate(profiles):
            score = (
                len(p.secoes) * 3 +       # Peso para seções
                len(p.tabelas) * 2 +       # Peso para tabelas
                p.total_paragrafos * 0.1   # Peso para tamanho
            )
            scores.append((i, score))
            print(f"    {p.arquivo}: score={score:.1f} (seções={len(p.secoes)}, tabelas={len(p.tabelas)}, parágrafos={p.total_paragrafos})")

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[0][0]

    def _generate_templates(self, base_file: Path, base_profile: LaudoProfile,
                            field_map: FieldMap, perito_nome: str,
                            output_path: Path) -> List[str]:
        """Gera templates INS, PER, INS+PER a partir do laudo base."""
        templates = []

        # Trabalhar com o XML do laudo base
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)

            # Extrair .docx
            with zipfile.ZipFile(base_file) as z:
                z.extractall(tmpdir / 'base')

            # Ler XML
            doc_xml_path = tmpdir / 'base' / 'word' / 'document.xml'
            tree = ET.parse(str(doc_xml_path))
            root = tree.getroot()
            body = root.find(f'{{{W}}}body')

            if body is None:
                raise ValueError("Body não encontrado no XML")

            # Aplicar substituições de campos dinâmicos
            replacements = self._build_replacements(field_map, base_profile)
            total_subs = 0
            for old_val, marker in replacements:
                if old_val and len(old_val) > 2:
                    count = _replace_all_in_body(body, old_val, f'[{marker}]')
                    if count > 0:
                        total_subs += count
                        print(f"    [{marker}]: {count}x substituições ('{old_val[:40]}...')")

            print(f"  Total substituições: {total_subs}")

            # Salvar XML modificado
            tree.write(str(doc_xml_path), xml_declaration=True, encoding='UTF-8')

            # Gerar variantes
            perito_folder = perito_nome.replace(' ', '_')
            tipos = ['INS', 'PER', 'INS_PER']
            for tipo in tipos:
                template_name = f'LAUDO_TEMPLATE_{perito_folder}_{tipo}.docx'
                template_path = output_path / template_name

                # Criar .docx a partir dos arquivos extraídos
                with zipfile.ZipFile(template_path, 'w', zipfile.ZIP_DEFLATED) as zout:
                    base_dir = tmpdir / 'base'
                    for root_dir, dirs, files in os.walk(base_dir):
                        for file in files:
                            file_path = Path(root_dir) / file
                            arcname = str(file_path.relative_to(base_dir))
                            zout.write(file_path, arcname)

                templates.append(str(template_path))
                print(f"  Gerado: {template_name}")

        return templates

    def _build_replacements(self, field_map: FieldMap,
                            base_profile: LaudoProfile) -> List[tuple]:
        """Constrói lista de (valor_original, MARCADOR) para substituição."""
        replacements = []

        for campo in field_map.campos_encontrados:
            valor = campo.valor_encontrado
            marcador = campo.marcador

            # Ignorar valores genéricos ou muito curtos
            if valor.startswith('[encontrado'):
                continue
            if len(valor) < 3:
                continue

            replacements.append((valor, marcador))

        # Ordenar por tamanho do valor (maior primeiro, para evitar substituições parciais)
        replacements.sort(key=lambda x: len(x[0]), reverse=True)

        return replacements

    def _validate(self, templates: List[str], field_map: FieldMap,
                  style: PeritoStyle) -> dict:
        """Valida os templates gerados."""
        validation = {
            'status': 'OK',
            'erros': [],
            'avisos': [],
            'cobertura_campos': field_map.cobertura,
            'campos_faltando': field_map.campos_faltando,
        }

        # Verificar integridade dos .docx
        for template in templates:
            try:
                with zipfile.ZipFile(template) as z:
                    if 'word/document.xml' not in z.namelist():
                        validation['erros'].append(f"{template}: document.xml ausente")
                        validation['status'] = 'ERRO'
                    else:
                        # Tentar parsear o XML
                        xml_content = z.read('word/document.xml')
                        ET.fromstring(xml_content)
            except Exception as e:
                validation['erros'].append(f"{template}: {str(e)}")
                validation['status'] = 'ERRO'

        # Verificar cobertura
        if field_map.cobertura < 50:
            validation['avisos'].append(f"Cobertura baixa: {field_map.cobertura:.0f}%")

        # Verificar campos críticos
        campos_criticos = {'NUMERO_PROCESSO', 'RECLAMANTE', 'RECLAMADA', 'PERITO_NOME'}
        faltando_criticos = campos_criticos & set(field_map.campos_faltando)
        if faltando_criticos:
            validation['avisos'].append(f"Campos críticos faltando: {faltando_criticos}")

        print(f"  Status: {validation['status']}")
        print(f"  Cobertura: {field_map.cobertura:.0f}%")
        if validation['erros']:
            print(f"  Erros: {validation['erros']}")
        if validation['avisos']:
            print(f"  Avisos: {validation['avisos']}")

        return validation

    def _save_artifacts(self, output_path: Path, perito_nome: str,
                        style: PeritoStyle, field_map: FieldMap,
                        profiles: List[LaudoProfile],
                        templates: List[str], validation: dict):
        """Salva artefatos de referência."""

        perito_folder = perito_nome.replace(' ', '_')

        # 1. Perfil de estilo (JSON)
        perfil_path = output_path / 'perfil_estilo.json'
        perfil_data = {
            'perito': perito_nome,
            'gerado_em': datetime.now().strftime('%d/%m/%Y %H:%M'),
            'laudos_analisados': style.laudos_analisados,
            'secoes': {
                'fixas': style.secoes_fixas,
                'opcionais': style.secoes_opcionais,
                'ordem': style.ordem_secoes,
            },
            'page_breaks': style.page_breaks,
            'formatacao': style.formatacao,
            'boilerplate_secoes': list(style.boilerplate.keys()),
        }
        with open(perfil_path, 'w', encoding='utf-8') as f:
            json.dump(perfil_data, f, indent=2, ensure_ascii=False)
        print(f"  Salvo: perfil_estilo.json")

        # 2. Mapa de marcadores (MD)
        mapa_path = output_path / f'MAPA_MARCADORES_{perito_folder}.md'
        with open(mapa_path, 'w', encoding='utf-8') as f:
            f.write(f"# Mapa de Marcadores — {perito_nome}\n\n")
            f.write(f"**Gerado em**: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n")
            f.write(f"**Laudos analisados**: {style.laudos_analisados}\n")
            f.write(f"**Cobertura**: {field_map.cobertura:.0f}%\n\n")
            f.write("---\n\n")

            f.write("## Seções Detectadas\n\n")
            f.write("| Seção | Obrigatória | Page Break |\n")
            f.write("|---|---|---|\n")
            for sec in style.secoes_fixas + style.secoes_opcionais:
                pb = "Sim" if style.page_breaks.get(sec['nome'], False) else "Não"
                obr = "Sim" if sec.get('obrigatoria') else "Não"
                f.write(f"| **{sec['nome']}** | {obr} | {pb} |\n")

            f.write("\n## Marcadores Encontrados\n\n")
            f.write("| Marcador | Seção | Confiança | Fonte Supabase |\n")
            f.write("|---|---|---|---|\n")
            for campo in field_map.campos_encontrados:
                conf = f"{campo.confianca*100:.0f}%"
                f.write(f"| `[{campo.marcador}]` | {campo.secao} | {conf} | {campo.fonte_supabase} |\n")

            if field_map.campos_faltando:
                f.write("\n## Campos Não Encontrados\n\n")
                for c in field_map.campos_faltando:
                    f.write(f"- `[{c}]`\n")

        print(f"  Salvo: MAPA_MARCADORES_{perito_folder}.md")

        # 3. Relatório de validação (MD)
        relatorio_path = output_path / 'relatorio_validacao.md'
        with open(relatorio_path, 'w', encoding='utf-8') as f:
            f.write(f"# Relatório de Validação — {perito_nome}\n\n")
            f.write(f"**Data**: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n")
            f.write(f"**Status**: {validation['status']}\n")
            f.write(f"**Cobertura**: {field_map.cobertura:.0f}%\n\n")

            f.write("## Templates Gerados\n\n")
            for t in templates:
                f.write(f"- `{Path(t).name}`\n")

            if validation['erros']:
                f.write("\n## Erros\n\n")
                for e in validation['erros']:
                    f.write(f"- {e}\n")

            if validation['avisos']:
                f.write("\n## Avisos\n\n")
                for a in validation['avisos']:
                    f.write(f"- {a}\n")

            f.write("\n## Laudos Analisados\n\n")
            for p in profiles:
                f.write(f"- `{p.arquivo}` — {p.tipo} | {len(p.secoes)} seções | {p.total_tabelas} tabelas\n")

        print(f"  Salvo: relatorio_validacao.md")


# ─── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("Uso: python3 template_builder_v2.py <pasta_laudos> --perito 'Nome do Perito' [--output pasta/]")
        print()
        print("Exemplo:")
        print("  python3 template_builder_v2.py Base_Conhecimento/Laudos_Referencia/Anna_Paula/ --perito 'Anna Paula Marsiglia'")
        sys.exit(1)

    laudos_dir = sys.argv[1]
    perito = "Desconhecido"
    output = None

    if '--perito' in sys.argv:
        idx = sys.argv.index('--perito')
        perito = sys.argv[idx + 1]

    if '--output' in sys.argv:
        idx = sys.argv.index('--output')
        output = sys.argv[idx + 1]

    builder = TemplateBuilderV2()
    try:
        result = builder.build(laudos_dir, perito, output)
        sys.exit(0 if result['validation']['status'] == 'OK' else 1)
    except Exception as e:
        print(f"\nERRO FATAL: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
