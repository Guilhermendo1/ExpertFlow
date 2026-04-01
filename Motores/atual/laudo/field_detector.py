#!/usr/bin/env python3
"""
field_detector.py — Detector de Campos Dinâmicos em Laudos Periciais (v1.0)

Cruza N laudos do mesmo perito para identificar:
  1. Campos que MUDAM entre laudos → candidatos a marcador [PLACEHOLDER]
  2. Campos que NÃO mudam → boilerplate do perito
  3. Classificação nos 28 campos obrigatórios

Funciona junto com style_analyzer.py.
"""

import re, json
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
from pathlib import Path

# ─── Campos Obrigatórios ─────────────────────────────────────────────────────
# Cada campo tem: nome do marcador, padrões regex para detectar no texto,
# e um pattern regex para extrair o valor.

CAMPOS_OBRIGATORIOS = [
    {
        'marcador': 'NUMERO_PROCESSO',
        'descricao': 'Número do processo',
        'detectores': [r'processo\s*(?:n[ºo°]?)?\s*:?\s*', r'autos\s*(?:n[ºo°]?)?\s*:?\s*'],
        'valor_pattern': r'\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}',
        'fonte_supabase': 'processos.numero_processo',
    },
    {
        'marcador': 'VARA',
        'descricao': 'Nome da Vara',
        'detectores': [r'vara\s+do\s+trabalho', r'\d+[ªºa]\s+vara'],
        'valor_pattern': r'\d+[ªºa]\s+Vara\s+do\s+Trabalho\s+de\s+\w+',
        'fonte_supabase': 'processos.vara',
    },
    {
        'marcador': 'RECLAMANTE',
        'descricao': 'Nome do reclamante',
        'detectores': [r'reclamante\s*:', r'autor[a]?\s*:'],
        'valor_pattern': None,
        'fonte_supabase': 'processos.reclamante_nome',
    },
    {
        'marcador': 'RECLAMADA',
        'descricao': 'Nome da reclamada',
        'detectores': [r'reclamad[ao]\s*:', r'r[ée]\s*:'],
        'valor_pattern': None,
        'fonte_supabase': 'processos.reclamada_nome',
    },
    {
        'marcador': 'PERITO_NOME',
        'descricao': 'Nome do perito',
        'detectores': [r'perit[oa]\s+(?:judicial|nomeado)', r'engenheiro?a?\s+de\s+seguran[çc]a'],
        'valor_pattern': None,
        'fonte_supabase': 'peritos.nome_completo',
    },
    {
        'marcador': 'PERITO_REGISTRO',
        'descricao': 'Registro CREA',
        'detectores': [r'crea\s+', r'registro\s+(?:n[ºo°]?)?\s*'],
        'valor_pattern': r'\d{2}\.\d{2}\.\d{3}\.\d{3}',
        'fonte_supabase': 'peritos.crea',
    },
    {
        'marcador': 'TRT',
        'descricao': 'Tribunal Regional do Trabalho',
        'detectores': [r'trt\s*[-/]?\s*\d+', r'tribunal\s+regional\s+do\s+trabalho'],
        'valor_pattern': r'(?:TRT\s*[-/]?\s*)?(\d+[ªºa])\s*Regi[aã]o',
        'fonte_supabase': 'processos.regiao_trt',
    },
    {
        'marcador': 'CARGO',
        'descricao': 'Função do reclamante',
        'detectores': [r'fun[çc][aã]o\s*:', r'cargo\s*:'],
        'valor_pattern': None,
        'fonte_supabase': 'processos.cargo',
    },
    {
        'marcador': 'DATA_ADMISSAO',
        'descricao': 'Data de admissão',
        'detectores': [r'admiss[aã]o\s*:', r'in[ií]cio\s+do\s+contrato', r'per[ií]odo.*contrato'],
        'valor_pattern': r'\d{2}/\d{2}/\d{4}',
        'fonte_supabase': 'processos.data_admissao',
    },
    {
        'marcador': 'DATA_DEMISSAO',
        'descricao': 'Data de demissão',
        'detectores': [r'demiss[aã]o\s*:', r'rescis[aã]o', r'fim\s+do\s+contrato'],
        'valor_pattern': r'\d{2}/\d{2}/\d{4}',
        'fonte_supabase': 'processos.data_demissao',
    },
    {
        'marcador': 'DATA_VISTORIA',
        'descricao': 'Data da perícia/vistoria',
        'detectores': [r'data\s+(?:da\s+)?(?:vistoria|per[ií]cia|dilig[êe]ncia)', r'data\s+e\s+hor[aá]rio'],
        'valor_pattern': r'\d{2}/\d{2}/\d{4}',
        'fonte_supabase': 'pericias.data_vistoria',
    },
    {
        'marcador': 'HORA_VISTORIA',
        'descricao': 'Hora da perícia',
        'detectores': [r'hor[aá]rio\s*:', r'(?:às|as)\s+\d{1,2}h'],
        'valor_pattern': r'\d{1,2}h\d{0,2}',
        'fonte_supabase': 'pericias.hora_vistoria',
    },
    {
        'marcador': 'LOCAL_VISTORIA',
        'descricao': 'Local de trabalho vistoriado',
        'detectores': [r'local\s+(?:da\s+)?vistoria\s*:', r'local\s+de\s+trabalho'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.local_vistoria',
    },
    {
        'marcador': 'ENDERECO_VISTORIA',
        'descricao': 'Endereço da perícia',
        'detectores': [r'endere[çc]o\s*:', r'localizado\s+(?:na|no|em)'],
        'valor_pattern': None,
        'fonte_supabase': 'processos.endereco_pericia',
    },
    {
        'marcador': 'ACOMPANHANTES',
        'descricao': 'Participantes da perícia',
        'detectores': [r'acompanhantes?', r'entrevistados?', r'presentes?\s+(?:na|à)'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.acompanhantes',
    },
    {
        'marcador': 'INSTRUMENTAL',
        'descricao': 'Instrumental utilizado',
        'detectores': [r'instrumental\s+t[eé]cnico', r'equipamentos?\s+(?:de\s+)?medi[çc][aã]o',
                       r'dos[ií]metro', r'decibelímetro', r'calibrador'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.instrumental',
    },
    {
        'marcador': 'DESCRICAO_ATIVIDADES',
        'descricao': 'Descrição das atividades',
        'detectores': [r'descri[çc][aã]o\s+das?\s+atividades', r'atividades\s+(?:desempenh|exerc|realiz)'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.atividades_descritas',
    },
    {
        'marcador': 'EQUIPAMENTOS_UTILIZADOS',
        'descricao': 'Equipamentos utilizados pelo trabalhador',
        'detectores': [r'equipamentos?\s+utilizados?\s+(?:pela|pelo)', r'ferramentas?\s+(?:de\s+)?trabalho'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.equipamentos_utilizados',
    },
    {
        'marcador': 'RAMO_ATIVIDADE',
        'descricao': 'Ramo de atividade da reclamada',
        'detectores': [r'ramo\s+de\s+atividade', r'atividade\s+econ[ôo]mica', r'cnae'],
        'valor_pattern': None,
        'fonte_supabase': 'processos.ramo_atividade',
    },
    {
        'marcador': 'GRAU_RISCO',
        'descricao': 'Grau de risco NR4',
        'detectores': [r'grau\s+de\s+risco', r'classifica[çc][aã]o\s+(?:de\s+)?risco'],
        'valor_pattern': r'[1-4]',
        'fonte_supabase': 'pericias.grau_risco_nr4',
    },
    {
        'marcador': 'MEDICAO_RUIDO',
        'descricao': 'Medição de ruído',
        'detectores': [r'ru[ií]do\s*\(?dba\)?', r'n[ií]vel\s+(?:de\s+)?ru[ií]do', r'dosimetria'],
        'valor_pattern': r'\d{2,3}[,\.]\d\s*(?:dba|db)',
        'fonte_supabase': 'pericias.medicoes',
    },
    {
        'marcador': 'MEDICAO_CALOR',
        'descricao': 'Medição de calor/IBUTG',
        'detectores': [r'calor', r'ibutg', r'temperatura\s+(?:de\s+)?globo'],
        'valor_pattern': r'\d{2,3}[,\.]\d\s*(?:°c|ºc|ibutg)',
        'fonte_supabase': 'pericias.medicoes',
    },
    {
        'marcador': 'EPIS',
        'descricao': 'EPIs fornecidos',
        'detectores': [r'equipamentos?\s+de\s+prote[çc][aã]o\s+individual',
                       r'epi\s*[\'s]?', r'nr\s*[-]?\s*0?6'],
        'valor_pattern': None,
        'fonte_supabase': 'pericias.epis_fornecidos',
    },
    {
        'marcador': 'HONORARIOS_HORA',
        'descricao': 'Valor hora dos honorários',
        'detectores': [r'custo\s+(?:por\s+)?hora', r'valor\s+(?:da\s+)?hora'],
        'valor_pattern': r'R\$\s*[\d\.,]+',
        'fonte_supabase': 'peritos.honorarios_hora',
    },
    {
        'marcador': 'HONORARIOS_TOTAL',
        'descricao': 'Valor total dos honorários',
        'detectores': [r'custo\s+total', r'honor[aá]rios?\s+(?:total|periciais?\s+total)',
                       r'valor\s+total'],
        'valor_pattern': r'R\$\s*[\d\.,]+',
        'fonte_supabase': 'peritos.honorarios_hora * horas',
    },
    {
        'marcador': 'ASSINATURA_CIDADE',
        'descricao': 'Cidade da assinatura',
        'detectores': [r'são\s+paulo\s*,', r'campinas\s*,', r'^\w+\s*,\s*\d{1,2}\s+de\s+\w+\s+de\s+\d{4}'],
        'valor_pattern': r'(\w[\w\s]+?)\s*,\s*\d{1,2}\s+de',
        'fonte_supabase': 'peritos.assinatura_cidade',
    },
    {
        'marcador': 'DATA_DOCUMENTO_EXTENSO',
        'descricao': 'Data do documento por extenso',
        'detectores': [r'\d{1,2}\s+de\s+\w+\s+de\s+\d{4}'],
        'valor_pattern': r'\d{1,2}\s+de\s+\w+\s+de\s+\d{4}',
        'fonte_supabase': None,  # Gerado automaticamente
    },
    {
        'marcador': 'QUESITOS',
        'descricao': 'Quesitos das partes',
        'detectores': [r'quesitos?\s+(?:do|da)', r'respostas?\s+(?:aos?\s+)?quesitos'],
        'valor_pattern': None,
        'fonte_supabase': 'quesitos[]',
    },
]


@dataclass
class FieldMatch:
    """Um campo dinâmico detectado."""
    marcador: str
    descricao: str
    valor_encontrado: str = ""
    secao: str = ""
    paragrafo_idx: int = -1
    confianca: float = 0.0
    fonte_supabase: str = ""
    ocorrencias: int = 0


@dataclass
class FieldMap:
    """Mapa completo de campos detectados."""
    campos_encontrados: List[FieldMatch] = field(default_factory=list)
    campos_faltando: List[str] = field(default_factory=list)
    cobertura: float = 0.0

    def to_dict(self):
        return {
            'campos_encontrados': [
                {
                    'marcador': f.marcador,
                    'descricao': f.descricao,
                    'valor_encontrado': f.valor_encontrado[:100],
                    'secao': f.secao,
                    'confianca': f.confianca,
                    'fonte_supabase': f.fonte_supabase,
                    'ocorrencias': f.ocorrencias,
                }
                for f in self.campos_encontrados
            ],
            'campos_faltando': self.campos_faltando,
            'cobertura': self.cobertura,
        }


class FieldDetector:
    """Detecta campos dinâmicos cruzando N laudos."""

    def detect(self, profiles, supabase_data: Optional[dict] = None) -> FieldMap:
        """
        Detecta campos dinâmicos comparando N perfis de laudo.

        Busca em duas passadas:
        1. Nas seções detectadas (texto agrupado por seção)
        2. Nos parágrafos brutos (fallback para conversões que perdem estrutura)

        Args:
            profiles: lista de LaudoProfile (do style_analyzer)
            supabase_data: dados opcionais do Supabase para confirmar matches

        Returns:
            FieldMap com campos encontrados e faltando
        """
        print(f"\n  Detectando campos dinâmicos em {len(profiles)} laudos...")

        campos_encontrados = []

        for campo_def in CAMPOS_OBRIGATORIOS:
            marcador = campo_def['marcador']
            detectores = campo_def['detectores']
            valor_pattern = campo_def.get('valor_pattern')
            fonte = campo_def.get('fonte_supabase', '')

            valores_encontrados = []
            secao_encontrada = ""
            para_idx = -1

            for profile in profiles:
                found_in_profile = False

                # PASSADA 1: Buscar nas seções
                for sec in profile.secoes:
                    texto_lower = sec.texto.lower() if sec.texto else ""
                    for detector in detectores:
                        if re.search(detector, texto_lower):
                            if valor_pattern:
                                match = re.search(valor_pattern, sec.texto, re.IGNORECASE)
                                if match:
                                    valores_encontrados.append(match.group())
                                    found_in_profile = True
                            else:
                                valores_encontrados.append(f"[encontrado em {sec.nome}]")
                                found_in_profile = True
                            secao_encontrada = sec.nome
                            para_idx = sec.inicio
                            break
                    if found_in_profile:
                        break

                # PASSADA 2: Fallback nos parágrafos brutos (inclui texto de tabelas)
                if not found_in_profile and hasattr(profile, 'paragrafos'):
                    for i, para in enumerate(profile.paragrafos):
                        if not para:
                            continue
                        # Tabelas agora contêm texto após o sentinel: "__TABLE_N__ texto | texto"
                        para_lower = para.lower()
                        for detector in detectores:
                            if re.search(detector, para_lower):
                                if valor_pattern:
                                    # Buscar no parágrafo atual e nos próximos 3
                                    search_text = ' '.join(
                                        profile.paragrafos[j]
                                        for j in range(i, min(i + 4, len(profile.paragrafos)))
                                        if profile.paragrafos[j]
                                    )
                                    match = re.search(valor_pattern, search_text, re.IGNORECASE)
                                    if match:
                                        valores_encontrados.append(match.group())
                                        found_in_profile = True
                                else:
                                    valores_encontrados.append(f"[encontrado em parágrafo {i}]")
                                    found_in_profile = True
                                if not secao_encontrada:
                                    secao_encontrada = "TABELA" if para.startswith('__TABLE_') else "TEXTO_BRUTO"
                                para_idx = i
                                break
                        if found_in_profile:
                            break

            # Calcular confiança
            n = len(profiles)
            if valores_encontrados:
                valores_unicos = set(valores_encontrados)
                if len(valores_unicos) > 1:
                    confianca = 1.0
                elif len(valores_encontrados) >= n * 0.5:
                    confianca = 0.8
                else:
                    confianca = 0.5

                campos_encontrados.append(FieldMatch(
                    marcador=marcador,
                    descricao=campo_def['descricao'],
                    valor_encontrado=valores_encontrados[0][:100],
                    secao=secao_encontrada,
                    paragrafo_idx=para_idx,
                    confianca=confianca,
                    fonte_supabase=fonte,
                    ocorrencias=len(valores_encontrados),
                ))

        # Campos não encontrados
        marcadores_encontrados = {c.marcador for c in campos_encontrados}
        campos_faltando = [
            c['marcador'] for c in CAMPOS_OBRIGATORIOS
            if c['marcador'] not in marcadores_encontrados
        ]

        cobertura = len(campos_encontrados) / len(CAMPOS_OBRIGATORIOS) * 100

        field_map = FieldMap(
            campos_encontrados=campos_encontrados,
            campos_faltando=campos_faltando,
            cobertura=cobertura,
        )

        print(f"    Encontrados: {len(campos_encontrados)}/{len(CAMPOS_OBRIGATORIOS)} ({cobertura:.0f}%)")
        if campos_faltando:
            print(f"    Faltando: {', '.join(campos_faltando)}")

        return field_map


# ─── CLI ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import sys
    from style_analyzer import StyleAnalyzer

    if len(sys.argv) < 2:
        print("Uso: python3 field_detector.py <pasta_laudos>")
        sys.exit(1)

    laudos_dir = sys.argv[1]
    docx_files = sorted(Path(laudos_dir).glob('*.docx'))

    if not docx_files:
        print(f"Nenhum .docx encontrado em {laudos_dir}")
        sys.exit(1)

    # Analisar laudos
    analyzer = StyleAnalyzer()
    profiles = []
    for f in docx_files:
        try:
            profiles.append(analyzer.analyze(str(f)))
        except Exception as e:
            print(f"  ERRO em {f.name}: {e}")

    # Detectar campos
    detector = FieldDetector()
    field_map = detector.detect(profiles)

    # Salvar resultado
    output = Path(laudos_dir) / 'mapa_campos.json'
    with open(output, 'w', encoding='utf-8') as f:
        json.dump(field_map.to_dict(), f, indent=2, ensure_ascii=False)
    print(f"\n  Mapa salvo em: {output}")
