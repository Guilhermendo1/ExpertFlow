#!/usr/bin/env python3
"""
================================================================================
CHECKLIST EXTRACTOR v1 + v2
================================================================================

Suporta extração de dados de:
  - Checklist v1 (2 tabelas grandes com estrutura fixa)
  - Checklist v2 (18 tabelas separadas por tema)

AUTO-DETECÇÃO: Usa número de tabelas para identificar versão

USAGE:
  from extract_checklist_v2 import extract_checklist

  dados = extract_checklist("caminho/para/checklist.docx")
  print(dados['processo'])

ESTRUTURA RETORNADA (flat dict):
  - processo, data, hora, prazo
  - reclamante, recda1, recda2, recda3
  - endereco, cargo, cargo2, data_mud_cargo2
  - admissao, demissao, prescricao
  - insal, peric
  - acompanhantes: list of {nome, funcao, empresa, contemporaneo, tempo}
  - setor, atividades, versao_reclamada, depoimentos
  - produtos_quimicos, epis, equipamentos, outras_info
  - setor_local, localizacao, construcao, cobertura, piso, iluminacao, ventilacao, pe_direito_area
  - insalubridade_analise: list of {agente, medicao, nivel, aval}
  - periculosidade_analise: list of {agente, tipo, constatado, obs, aval}
  - quesitos_reclamante, quesitos_1reclamada, quesitos_2reclamada, quesitos_juizo

================================================================================
"""

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime

try:
    from docx import Document
except ImportError:
    print("Erro: python-docx não instalado. Execute: pip install python-docx")
    raise


def detect_checklist_version(doc) -> str:
    """
    Detecta versão do checklist baseado no número de tabelas.

    v1: 2-3 tabelas
    v2: 18 tabelas (ou próximo a isso)

    Args:
        doc: Objeto Document de python-docx

    Returns:
        "v1" ou "v2"
    """
    num_tables = len(doc.tables)

    # v2 tem 18 tabelas (T1, T3, T5, T7, T9, T11, T13, T15, T17 com índices 0,2,4,6,8,10,12,14,16)
    # Mas pode ter outras tabelas antes/depois, então verificamos se há muitas
    if num_tables >= 15:
        return "v2"
    else:
        return "v1"


def _extract_text_from_cell(cell) -> str:
    """Extrai texto de uma célula, tratando merged cells"""
    return cell.text.strip().replace('\n', ' ')


def _get_unique_values(row) -> List[str]:
    """Extrai valores únicos de uma linha (trata merged cells)"""
    seen = set()
    vals = []
    for cell in row.cells:
        text = _extract_text_from_cell(cell)
        if text and text not in seen:
            seen.add(text)
            vals.append(text)
    return vals


def _get_row_text(row) -> str:
    """Junta todo o texto de uma linha"""
    return ' '.join([_extract_text_from_cell(cell) for cell in row.cells])


def _parse_date_dmy(text: str) -> Optional[str]:
    """Extrai data DD/MM/YYYY do texto"""
    match = re.search(r'(\d{2})/(\d{2})/(\d{4})', text)
    if match:
        return f"{match.group(1)}/{match.group(2)}/{match.group(3)}"
    return None


def _parse_date_dm(text: str) -> Optional[Tuple[str, str]]:
    """Extrai data DD/MM do texto, retorna (dia, mês)"""
    match = re.search(r'(\d{2})/(\d{2})', text)
    if match:
        return (match.group(1), match.group(2))
    return None


# ============================================================================
# EXTRATOR V1
# ============================================================================

class ChecklistExtractorV1:
    """Extrai dados do checklist v1 (2 tabelas grandes)"""

    def __init__(self, doc):
        self.doc = doc
        self.data = self._init_data()
        self._extract()

    def _init_data(self) -> Dict:
        """Inicializa dicionário com todas as chaves esperadas (mesmo formato do V2)"""
        return {
            'processo': '',
            'data': '',
            'hora': '',
            'prazo': '',
            'reclamante': '',
            'recda1': '',
            'recda2': '',
            'recda3': '',
            'endereco': '',
            'cargo': '',
            'cargo2': '',
            'data_mud_cargo2': '',
            'admissao': '',
            'demissao': '',
            'prescricao': '',
            'insal': '',
            'peric': '',
            'vara': '',
            'acompanhantes': [],
            'setor': '',
            'atividades': [],
            'versao_reclamada': [],
            'depoimentos': [],
            'produtos_quimicos': [],
            'epis': [],
            'equipamentos': [],
            'outras_info': [],
            'setor_local': '',
            'localizacao': '',
            'construcao': '',
            'cobertura': '',
            'piso': '',
            'iluminacao': '',
            'ventilacao': '',
            'pe_direito_area': '',
            'insalubridade_analise': [],
            'periculosidade_analise': [],
            'quesitos_reclamante': [],
            'quesitos_1reclamada': [],
            'quesitos_2reclamada': [],
            'quesitos_juizo': []
        }

    def _extract(self):
        """Extrai todos os dados da checklist v1"""
        if len(self.doc.tables) < 1:
            raise ValueError("Checklist v1 não contém tabelas")

        table = self.doc.tables[0]
        self._extract_header(table)
        self._extract_parties(table)
        self._extract_employment(table)
        self._extract_companions(table)
        self._extract_activities(table)

        # Tabela 2: local de trabalho + análises de insalubridade/periculosidade
        if len(self.doc.tables) > 1:
            self._extract_local(self.doc.tables[1])

    def _extract_header(self, table):
        """Extrai cabeçalho: data, hora, prazo, processo"""
        if len(table.rows) > 0:
            # Use unique values to avoid merged cell duplication
            vals = _get_unique_values(table.rows[0])
            text = ' '.join(vals)

            # DATA: DD/MM or DD/MM/YYYY
            match = re.search(r'(\d{2})/(\d{2})(?:/(\d{4}))?', text)
            if match:
                self.data['data'] = f"{match.group(1)}/{match.group(2)}"

            # HORA: XXhXX
            match = re.search(r'(\d{1,2})h(\d{2})', text)
            if match:
                self.data['hora'] = f"{match.group(1).zfill(2)}h{match.group(2)}"

            # PRAZO: DD/MM/YYYY
            match = re.search(r'PRAZO:\s*(\d{2})/(\d{2})/(\d{4})', text, re.IGNORECASE)
            if match:
                self.data['prazo'] = f"{match.group(1)}/{match.group(2)}/{match.group(3)}"

        # Row 1: PROCESSO + VARA
        if len(table.rows) > 1:
            vals = _get_unique_values(table.rows[1])
            text = ' '.join(vals)
            match = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', text)
            if match:
                self.data['processo'] = match.group(1)
            # VARA
            for i, val in enumerate(vals):
                if 'VARA' in val.upper():
                    if i + 1 < len(vals):
                        self.data['vara'] = vals[i + 1]
                    break

    def _extract_parties(self, table):
        """Extrai reclamante e reclamadas usando unique values (merged cell safe)"""
        # Row 2: RECLAMANTE
        if len(table.rows) > 2:
            vals = _get_unique_values(table.rows[2])
            for i, val in enumerate(vals):
                if 'RECTE' in val.upper():
                    if i + 1 < len(vals):
                        name = vals[i + 1]
                        # Remove "(presente)" suffix
                        name = re.sub(r'\s*\(presente?\)', '', name, flags=re.IGNORECASE).strip()
                        self.data['reclamante'] = name
                    break

        # Rows 3-5: RECLAMADAS
        self.data['recda1'] = ''
        self.data['recda2'] = ''
        self.data['recda3'] = ''

        for idx, row_offset in enumerate([3, 4, 5], 1):
            if len(table.rows) > row_offset:
                vals = _get_unique_values(table.rows[row_offset])
                for i, val in enumerate(vals):
                    if re.search(rf'{idx}ª|{idx}A', val, re.IGNORECASE):
                        if i + 1 < len(vals):
                            recda_text = vals[i + 1]
                            # Remove "(presente)" suffix
                            recda_text = re.sub(r'\s*\(presente?\)', '', recda_text, flags=re.IGNORECASE).strip()
                            self.data[f'recda{idx}'] = recda_text
                        break

        # Row 6: ENDEREÇO
        if len(table.rows) > 6:
            vals = _get_unique_values(table.rows[6])
            for i, val in enumerate(vals):
                if 'END' in val.upper():
                    if i + 1 < len(vals):
                        self.data['endereco'] = vals[i + 1]
                    break

    def _extract_employment(self, table):
        """Extrai informações de emprego: cargo, admissão, demissão (merged cell safe)"""
        # Row 7: PEDIDO DO RECTE / INSAL / PERIC
        # vals example: ['PEDIDO DO RECTE:', 'INSAL:', 'PERIC:', 'Gerador Eletricidade']
        # A label (ends with ':') owns only the IMMEDIATELY next item if it's not a label
        if len(table.rows) > 7:
            vals = _get_unique_values(table.rows[7])
            labels = {}
            for i, val in enumerate(vals):
                val_stripped = val.strip()
                if val_stripped.endswith(':'):
                    # Only assign value if next item exists AND is not a label
                    if i + 1 < len(vals) and not vals[i + 1].strip().endswith(':'):
                        labels[val_stripped.upper()] = vals[i + 1]
                    else:
                        labels[val_stripped.upper()] = ''

            # Map to fields
            for label_key, field_val in labels.items():
                if 'INSAL' in label_key:
                    self.data['insal'] = field_val
                elif 'PERIC' in label_key:
                    self.data['peric'] = field_val

        # Row 9: CARGO
        if len(table.rows) > 9:
            vals = _get_unique_values(table.rows[9])
            for i, val in enumerate(vals):
                if 'CARGO' in val.upper():
                    if i + 1 < len(vals):
                        self.data['cargo'] = vals[i + 1]
                    break

        # Row 10: PRESC, ADM, DEM
        if len(table.rows) > 10:
            vals = _get_unique_values(table.rows[10])
            text = ' '.join(vals)

            match = re.search(r'PRESC[.:\s]+(\d{2})/(\d{2})/(\d{4})', text, re.IGNORECASE)
            if match:
                self.data['prescricao'] = f"{match.group(1)}/{match.group(2)}/{match.group(3)}"

            match = re.search(r'ADM[.:\s]+(\d{2})/(\d{2})/(\d{4})', text, re.IGNORECASE)
            if match:
                self.data['admissao'] = f"{match.group(1)}/{match.group(2)}/{match.group(3)}"

            match = re.search(r'DEM[.:\s]+(\d{2})/(\d{2})/(\d{4})', text, re.IGNORECASE)
            if match:
                self.data['demissao'] = f"{match.group(1)}/{match.group(2)}/{match.group(3)}"

    def _extract_companions(self, table):
        """Extrai acompanhantes das linhas 14-23"""
        self.data['acompanhantes'] = []
        for row_idx in range(14, min(24, len(table.rows))):
            row = table.rows[row_idx]
            vals = _get_unique_values(row)
            if vals and len(vals) >= 2:
                name = vals[0]
                name = re.sub(r'\s*\(\*\)', '', name).strip()

                if name and name.lower() not in ['acompanhante', 'nome']:
                    func = vals[1] if len(vals) > 1 else ''
                    self.data['acompanhantes'].append({
                        'nome': name,
                        'funcao': func,
                        'empresa': '',
                        'contemporaneo': '',
                        'tempo': ''
                    })

    def _extract_activities(self, table):
        """Extrai atividades das linhas 24+ (merged cell safe)

        Detecta sub-seções por headers '4.C', '4.D', etc.
        Também extrai setor de linhas 'Setor: xxx'.
        """
        # Em v1, tudo está numa seção contínua a partir de ~row 24
        for row_idx in range(24, min(63, len(table.rows))):
            row = table.rows[row_idx]
            vals = _get_unique_values(row)
            texto = ' '.join(vals).strip()

            if not texto:
                continue

            # Pular headers de seção
            if re.search(r'4\.[A-H]\s*[–-]', texto, re.IGNORECASE):
                continue

            # Extrair setor de "Setor: xxx" ou "Setor - xxx"
            setor_match = re.match(r'^[Ss]etor\s*[:\-]\s*(.+)', texto)
            if setor_match and not self.data['setor']:
                self.data['setor'] = setor_match.group(1).strip()
                continue

            # Detectar versão reclamada
            recda_match = re.match(r'^[Rr]ec(?:lama)?da\s*[:\-]\s*(.+)', texto, re.IGNORECASE)
            if recda_match:
                self.data['versao_reclamada'].append(recda_match.group(1).strip())
                continue

            # Conteúdo normal → atividades
            if texto.lower() not in ['atividades', 'descrição', 'descricao']:
                self.data['atividades'].append(texto)

    def _extract_local(self, table):
        """Extrai dados do local de trabalho e análises (tabela 2 do v1)

        Estrutura esperada:
          Row 0: SETOR, Outras infos
          Row 1: LOCALIZ.: valor
          Row 2: CONSTR.: valores
          Row 3: COBERTURA: checkboxes
          Row 4: PISO: checkboxes
          Row 5-6: ILUM
          Row 7: PÉ DIREITO
          Row 8: ÁREA TOTAL
          Row 9: VENT ART
          Row 11: ANÁLISE DE INSALUBRIDADE (header)
          Row 12: Header da tabela
          Row 13-23: Agentes de insalubridade
          Row 24: ANÁLISE DE PERICULOSIDADE (header)
          Row 25: Header da tabela
          Row 26-36: Agentes de periculosidade
        """
        for row_idx, row in enumerate(table.rows):
            vals = _get_unique_values(row)
            text = ' '.join(vals).upper()

            # Setor local (Row 0)
            if row_idx == 0:
                for i, val in enumerate(vals):
                    if 'SETOR' in val.upper():
                        # Setor pode estar na próxima célula ou vazio
                        if i + 1 < len(vals) and 'OUTRAS' not in vals[i + 1].upper():
                            self.data['setor_local'] = vals[i + 1]
                        break

            # Localização (Row 1)
            elif 'LOCALIZ' in text:
                for i, val in enumerate(vals):
                    if 'LOCALIZ' in val.upper() and i + 1 < len(vals):
                        self.data['localizacao'] = vals[i + 1]
                        break

            # Construção (Row 2)
            elif 'CONSTR' in text and 'ANÁLISE' not in text:
                for i, val in enumerate(vals):
                    if 'CONSTR' in val.upper() and i + 1 < len(vals):
                        # Junta todos os valores após o label
                        construcao_parts = [v for v in vals[i+1:] if v.strip()]
                        self.data['construcao'] = ', '.join(construcao_parts)
                        break

            # Cobertura (Row 3)
            elif 'COBER' in text:
                parts = [v for v in vals if 'COBER' not in v.upper()]
                if parts:
                    self.data['cobertura'] = ', '.join(parts)

            # Piso (Row 4)
            elif 'PISO' in text:
                parts = [v for v in vals if 'PISO' not in v.upper()]
                if parts:
                    self.data['piso'] = ', '.join(parts)

            # Iluminação (Row 5-6)
            elif 'ILUM' in text and 'VENT' not in text:
                parts = [v for v in vals if 'ILUM' not in v.upper()]
                if parts and not self.data['iluminacao']:
                    self.data['iluminacao'] = ', '.join(parts)

            # Pé direito (Row 7)
            elif 'PÉ DIREITO' in text or 'PE DIREITO' in text:
                match = re.search(r'(\d+[\.,]?\d*)\s*m', text)
                if match:
                    self.data['pe_direito_area'] = f"Pé direito: {match.group(1)}m"

            # Ventilação (Row 9)
            elif 'VENT' in text and 'ILUM' not in text:
                parts = [v for v in vals if 'VENT' not in v.upper()]
                if parts:
                    self.data['ventilacao'] = ', '.join(parts)

    def get_all(self) -> Dict:
        """Retorna todos os dados extraídos"""
        return self.data.copy()


# ============================================================================
# EXTRATOR V2
# ============================================================================

class ChecklistExtractorV2:
    """Extrai dados do checklist v2 (18 tabelas separadas)"""

    def __init__(self, doc):
        self.doc = doc
        self.data = self._init_data()
        self._extract()

    def _init_data(self) -> Dict:
        """Inicializa dicionário com todas as chaves esperadas"""
        return {
            'processo': '',
            'data': '',
            'hora': '',
            'prazo': '',
            'reclamante': '',
            'recda1': '',
            'recda2': '',
            'recda3': '',
            'endereco': '',
            'cargo': '',
            'cargo2': '',
            'data_mud_cargo2': '',
            'admissao': '',
            'demissao': '',
            'prescricao': '',
            'insal': '',
            'peric': '',
            'acompanhantes': [],
            'setor': '',
            'atividades': [],
            'versao_reclamada': [],
            'depoimentos': [],
            'produtos_quimicos': [],
            'epis': [],
            'equipamentos': [],
            'outras_info': [],
            'setor_local': '',
            'localizacao': '',
            'construcao': '',
            'cobertura': '',
            'piso': '',
            'iluminacao': '',
            'ventilacao': '',
            'pe_direito_area': '',
            'insalubridade_analise': [],
            'periculosidade_analise': [],
            'quesitos_reclamante': [],
            'quesitos_1reclamada': [],
            'quesitos_2reclamada': [],
            'quesitos_juizo': []
        }

    def _extract(self):
        """Coordena a extração de todas as tabelas v2.

        Usa detecção baseada em conteúdo (não em índice fixo) para ser robusto
        contra variações na estrutura do template v2. Identifica cada tabela
        pelo texto do primeiro row da tabela anterior (header de seção) ou
        pelo conteúdo da própria tabela.
        """
        if len(self.doc.tables) < 1:
            raise ValueError("Checklist v2 não contém tabelas")

        # Mapa de handlers: identifica tabela pelo conteúdo e aplica o extrator correto
        # Estratégia: percorre tabelas, identifica headers de seção, a tabela SEGUINTE
        # contém os dados correspondentes
        tables = self.doc.tables
        i = 0
        while i < len(tables):
            first_row_text = ''
            if tables[i].rows:
                first_row_text = _get_row_text(tables[i].rows[0]).upper()

            # Tabela de dados (não é header de seção)
            # Headers de seção tipicamente têm 1 row com texto descritivo
            is_section_header = (
                len(tables[i].rows) == 1 and
                any(kw in first_row_text for kw in [
                    'CHECKLIST DE PERÍCIA', 'IDENTIFICAÇÃO', 'DADOS CONTRATUAIS',
                    'ACOMPANHANTES', 'ATIVIDADES E RELATOS', 'CARACTERÍSTICAS DO LOCAL',
                    'ANÁLISE DE INSALUBRIDADE', 'ANÁLISE DE PERICULOSIDADE',
                    'QUESITOS DAS PARTES',
                    # Variantes sem acentos
                    'ANALISE DE INSALUBRIDADE', 'ANALISE DE PERICULOSIDADE',
                ])
            )

            if is_section_header:
                # A tabela de dados é a próxima
                if i + 1 < len(tables):
                    data_table = tables[i + 1]
                    data_first = _get_row_text(data_table.rows[0]).upper() if data_table.rows else ''

                    if 'DATA' in first_row_text or 'CHECKLIST' in first_row_text:
                        # Pode ser o header "CHECKLIST DE PERÍCIA" seguido da tabela DATA/HORA
                        if 'DATA' in data_first or 'HORA' in data_first or 'PRAZO' in data_first:
                            self._extract_t1(data_table)
                    elif 'IDENTIFICAÇÃO' in first_row_text:
                        self._extract_t3(data_table)
                    elif 'CONTRATUAIS' in first_row_text:
                        self._extract_t5(data_table)
                    elif 'ACOMPANHANTES' in first_row_text:
                        self._extract_t7(data_table)
                    elif 'ATIVIDADES' in first_row_text:
                        self._extract_t9(data_table)
                    elif 'LOCAL' in first_row_text:
                        self._extract_t11(data_table)
                    elif 'INSALUBRIDADE' in first_row_text:
                        self._extract_t13(data_table)
                    elif 'PERICULOSIDADE' in first_row_text:
                        self._extract_t15(data_table)
                    elif 'QUESITOS' in first_row_text:
                        self._extract_t17(data_table)
                    i += 2  # Pular header + dados
                    continue
            else:
                # Tabela sem header de seção antes — tenta identificar pelo conteúdo
                if 'DATA' in first_row_text and ('HORA' in first_row_text or 'PRAZO' in first_row_text):
                    self._extract_t1(tables[i])
                elif 'RECLAMANTE' in first_row_text or 'RECTE' in first_row_text:
                    self._extract_t3(tables[i])
                elif 'CARGO' in first_row_text:
                    self._extract_t5(tables[i])

            i += 1

    def _extract_t1(self, table):
        """T1: Header - DATA, HORA, PRAZO, PROCESSO, VARA, ENDEREÇO"""
        for row_idx, row in enumerate(table.rows):
            text = _get_row_text(row).upper()

            # Procura por DATA
            if 'DATA' in text:
                match = _parse_date_dm(text)
                if match:
                    self.data['data'] = f"{match[0]}/{match[1]}"

            # Procura por HORA
            if 'HORA' in text or 'INÍCIO' in text:
                match = re.search(r'(\d{1,2})h(\d{2})', text)
                if match:
                    self.data['hora'] = f"{match.group(1).zfill(2)}h{match.group(2)}"

            # Procura por PRAZO
            if 'PRAZO' in text:
                match = _parse_date_dmy(text)
                if match:
                    self.data['prazo'] = match

            # Procura por PROCESSO
            if 'PROCESSO' in text or 'PROC' in text:
                match = re.search(r'(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})', text)
                if match:
                    self.data['processo'] = match.group(1)

            # Procura por ENDEREÇO
            if 'ENDEREÇO' in text or 'ENDERECO' in text:
                # Tenta extrair após "ENDEREÇO:"
                match = re.search(r'ENDE(?:REÇO|RECO)[:\s]+(.*?)$', text, re.IGNORECASE)
                if match:
                    self.data['endereco'] = match.group(1).strip()
                else:
                    # Fallback: pega o valor da célula
                    vals = _get_unique_values(row)
                    for i, val in enumerate(vals):
                        if 'ENDE' in val.upper():
                            if i + 1 < len(vals):
                                self.data['endereco'] = vals[i + 1]
                            break

    def _extract_t3(self, table):
        """T3: Partes - RECLAMANTE, 1ª/2ª/3ª RECLAMADA"""
        for row in table.rows:
            text = _get_row_text(row).upper()

            if 'RECLAMANTE' in text or 'RECTE' in text:
                # Próxima célula contém o nome
                vals = _get_unique_values(row)
                for i, val in enumerate(vals):
                    if 'RECLAMANTE' in val.upper() or 'RECTE' in val.upper():
                        if i + 1 < len(vals):
                            self.data['reclamante'] = vals[i + 1]
                        break

            elif '1ª' in text or '1A' in text:
                vals = _get_unique_values(row)
                for i, val in enumerate(vals):
                    if re.search(r'1ª|1A', val, re.IGNORECASE):
                        if i + 1 < len(vals):
                            self.data['recda1'] = vals[i + 1]
                        break

            elif '2ª' in text or '2A' in text:
                vals = _get_unique_values(row)
                for i, val in enumerate(vals):
                    if re.search(r'2ª|2A', val, re.IGNORECASE):
                        if i + 1 < len(vals):
                            self.data['recda2'] = vals[i + 1]
                        break

            elif '3ª' in text or '3A' in text:
                vals = _get_unique_values(row)
                for i, val in enumerate(vals):
                    if re.search(r'3ª|3A', val, re.IGNORECASE):
                        if i + 1 < len(vals):
                            self.data['recda3'] = vals[i + 1]
                        break

    def _extract_t5(self, table):
        """T5: Contratuais - CARGO, CARGO 2, DATA MUD., ADMISSÃO, DEMISSÃO, PRESC., INSAL., PERIC., AUDIÊNCIA, DOCS, QUESITOS"""
        for row in table.rows:
            text = _get_row_text(row)
            vals = _get_unique_values(row)

            if re.search(r'^CARGO\s*1|^CARGO\s*:|CARGO\s*1\s*$', text, re.IGNORECASE):
                # Próximo valor é o cargo
                for i, val in enumerate(vals):
                    if re.search(r'cargo', val, re.IGNORECASE) and i + 1 < len(vals):
                        self.data['cargo'] = vals[i + 1]
                        break

            elif re.search(r'CARGO\s*2|CARGO.*SEGUNDO', text, re.IGNORECASE):
                for i, val in enumerate(vals):
                    if re.search(r'cargo.*2', val, re.IGNORECASE) and i + 1 < len(vals):
                        next_val = vals[i + 1].strip()
                        # Não atribuir se o próximo valor é outro label (ex: "DATA MUD.:")
                        if next_val and not re.match(r'^[A-Z\s.]+:$', next_val):
                            self.data['cargo2'] = next_val
                        break

            elif 'DATA MUD' in text.upper():
                match = _parse_date_dmy(text)
                if match:
                    self.data['data_mud_cargo2'] = match

            elif 'ADMISSÃO' in text.upper() or 'ADMISSAO' in text.upper():
                match = _parse_date_dmy(text)
                if match:
                    self.data['admissao'] = match

            elif 'DEMISSÃO' in text.upper() or 'DEMISSAO' in text.upper():
                match = _parse_date_dmy(text)
                if match:
                    self.data['demissao'] = match

            elif 'PRESC' in text.upper():
                match = _parse_date_dmy(text)
                if match:
                    self.data['prescricao'] = match

            elif 'INSAL' in text.upper():
                for i, val in enumerate(vals):
                    if 'INSAL' in val.upper() and i + 1 < len(vals):
                        self.data['insal'] = vals[i + 1]
                        break

            elif 'PERIC' in text.upper():
                for i, val in enumerate(vals):
                    if 'PERIC' in val.upper() and i + 1 < len(vals):
                        self.data['peric'] = vals[i + 1]
                        break

    def _extract_t7(self, table):
        """T7: Acompanhantes - 10 rows with #, NOME, FUNÇÃO, EMPRESA, (*), TEMPO"""
        companions = []

        # Skip header row (row 0)
        for row_idx in range(1, len(table.rows)):
            row = table.rows[row_idx]
            vals = _get_unique_values(row)

            if not vals or len(vals) < 2:
                continue

            # Esperado: #, NOME, FUNÇÃO, EMPRESA, (*), TEMPO
            companion = {
                'nome': '',
                'funcao': '',
                'empresa': '',
                'contemporaneo': '',
                'tempo': ''
            }

            if len(vals) > 0 and vals[0].strip() and not re.match(r'^\d+$', vals[0]):
                companion['nome'] = vals[0].strip()
            elif len(vals) > 1:
                companion['nome'] = vals[1].strip()

            if len(vals) > 2:
                companion['funcao'] = vals[2].strip()

            if len(vals) > 3:
                companion['empresa'] = vals[3].strip()

            if len(vals) > 4:
                companion['contemporaneo'] = vals[4].strip()

            if len(vals) > 5:
                companion['tempo'] = vals[5].strip()

            if companion['nome']:
                companions.append(companion)

        self.data['acompanhantes'] = companions

    def _extract_t9(self, table):
        """T9: Atividades - subsections 4a-4h (SETOR, DESCRIÇÃO, VERSÃO RECLAMADA, DEPOIMENTOS, PRODUTOS QUÍMICOS, EPIs, EQUIPAMENTOS, OUTRAS INFOS)"""
        current_section = None

        for row in table.rows:
            text = _get_row_text(row)
            text_upper = text.upper()

            # Detecta subsection
            if '4.A' in text_upper or 'SETOR' in text_upper:
                current_section = 'setor'
            elif '4.B' in text_upper or 'DESCRIÇÃO' in text_upper or 'DESCRICAO' in text_upper:
                current_section = 'atividades'
            elif '4.C' in text_upper or 'VERSÃO RECLAMADA' in text_upper or 'VERSAO RECLAMADA' in text_upper:
                current_section = 'versao_reclamada'
            elif '4.D' in text_upper or 'DEPOIMENTOS' in text_upper:
                current_section = 'depoimentos'
            elif '4.E' in text_upper or 'PRODUTOS QUÍMICOS' in text_upper or 'PRODUTOS QUIMICOS' in text_upper:
                current_section = 'produtos_quimicos'
            elif '4.F' in text_upper or ('EPIS' in text_upper and 'EQUIPAMENTOS' not in text_upper):
                current_section = 'epis'
            elif '4.G' in text_upper or 'EQUIPAMENTOS' in text_upper:
                current_section = 'equipamentos'
            elif '4.H' in text_upper or 'OUTRAS INFOS' in text_upper or 'OUTRAS INFORMAÇÕES' in text_upper:
                current_section = 'outras_info'
            else:
                # Se não é header, adiciona ao setor atual se houver
                if current_section and not any(x in text_upper for x in ['4.A', '4.B', '4.C', '4.D', '4.E', '4.F', '4.G', '4.H']):
                    if text.strip() and text.lower() not in ['setor', 'descrição', 'descricao']:
                        if current_section == 'setor' and not self.data['setor']:
                            self.data['setor'] = text.strip()
                        else:
                            self.data[current_section].append(text.strip())

    def _extract_t11(self, table):
        """T11: Local - SETOR, LOCALIZAÇÃO, CONSTRUÇÃO, COBERTURA, PISO, ILUMINAÇÃO, VENTILAÇÃO, PÉ DIREITO"""
        for row in table.rows:
            text = _get_row_text(row)
            text_upper = text.upper()
            vals = _get_unique_values(row)

            if 'SETOR' in text_upper:
                for i, val in enumerate(vals):
                    if 'SETOR' in val.upper() and i + 1 < len(vals):
                        self.data['setor_local'] = vals[i + 1]
                        break

            elif 'LOCALIZAÇÃO' in text_upper or 'LOCALIZACAO' in text_upper:
                for i, val in enumerate(vals):
                    if 'LOCAL' in val.upper() and i + 1 < len(vals):
                        self.data['localizacao'] = vals[i + 1]
                        break

            elif 'CONSTRUÇÃO' in text_upper or 'CONSTRUCAO' in text_upper:
                for i, val in enumerate(vals):
                    if 'CONSTRU' in val.upper() and i + 1 < len(vals):
                        self.data['construcao'] = vals[i + 1]
                        break

            elif 'COBERTURA' in text_upper:
                for i, val in enumerate(vals):
                    if 'COBERTURA' in val.upper() and i + 1 < len(vals):
                        self.data['cobertura'] = vals[i + 1]
                        break

            elif 'PISO' in text_upper:
                for i, val in enumerate(vals):
                    if 'PISO' in val.upper() and i + 1 < len(vals):
                        self.data['piso'] = vals[i + 1]
                        break

            elif 'ILUMINAÇÃO' in text_upper or 'ILUMINACAO' in text_upper:
                for i, val in enumerate(vals):
                    if 'ILUMINA' in val.upper() and i + 1 < len(vals):
                        self.data['iluminacao'] = vals[i + 1]
                        break

            elif 'VENTILAÇÃO' in text_upper or 'VENTILACAO' in text_upper:
                for i, val in enumerate(vals):
                    if 'VENTILA' in val.upper() and i + 1 < len(vals):
                        self.data['ventilacao'] = vals[i + 1]
                        break

            elif 'PÉ DIREITO' in text_upper or 'PE DIREITO' in text_upper:
                for i, val in enumerate(vals):
                    if 'PÉ' in val.upper() or 'PE' in val.upper():
                        if i + 1 < len(vals):
                            self.data['pe_direito_area'] = vals[i + 1]
                        break

    def _extract_t13(self, table):
        """T13: Insalubridade - 12 agents with AGENTE, MEDIÇÃO, NÍVEL, AVAL."""
        analises = []

        # Skip header
        for row_idx in range(1, len(table.rows)):
            row = table.rows[row_idx]
            vals = _get_unique_values(row)

            if not vals or len(vals) < 2:
                continue

            analise = {
                'agente': vals[0].strip() if vals else '',
                'medicao': vals[1].strip() if len(vals) > 1 else '',
                'nivel': vals[2].strip() if len(vals) > 2 else '',
                'aval': vals[3].strip() if len(vals) > 3 else ''
            }

            if analise['agente']:
                analises.append(analise)

        self.data['insalubridade_analise'] = analises

    def _extract_t15(self, table):
        """T15: Periculosidade - 12 types with AGENTE, TIPO, CONSTATADO, OBS, AVAL."""
        analises = []

        # Skip header
        for row_idx in range(1, len(table.rows)):
            row = table.rows[row_idx]
            vals = _get_unique_values(row)

            if not vals or len(vals) < 2:
                continue

            analise = {
                'agente': vals[0].strip() if vals else '',
                'tipo': vals[1].strip() if len(vals) > 1 else '',
                'constatado': vals[2].strip() if len(vals) > 2 else '',
                'obs': vals[3].strip() if len(vals) > 3 else '',
                'aval': vals[4].strip() if len(vals) > 4 else ''
            }

            if analise['agente']:
                analises.append(analise)

        self.data['periculosidade_analise'] = analises

    def _extract_t17(self, table):
        """T17: Quesitos - 4 subsections (8a-8d)"""
        current_section = None

        for row in table.rows:
            text = _get_row_text(row)
            text_upper = text.upper()

            # Detecta subsection
            if '8.A' in text_upper or 'QUESITOS DO RECLAMANTE' in text_upper or 'RECLAMANTE' in text_upper:
                current_section = 'quesitos_reclamante'
            elif '8.B' in text_upper or 'QUESITOS DA 1ª RECLAMADA' in text_upper or '1ª RECLAMADA' in text_upper or '1A RECLAMADA' in text_upper:
                current_section = 'quesitos_1reclamada'
            elif '8.C' in text_upper or 'QUESITOS DA 2ª RECLAMADA' in text_upper or '2ª RECLAMADA' in text_upper or '2A RECLAMADA' in text_upper:
                current_section = 'quesitos_2reclamada'
            elif '8.D' in text_upper or 'QUESITOS DO JUÍZO' in text_upper or 'QUESITOS DO JUIZO' in text_upper or 'JUÍZO' in text_upper or 'JUIZO' in text_upper:
                current_section = 'quesitos_juizo'
            else:
                # Se não é header, adiciona ao quesito atual se houver
                if current_section and not any(x in text_upper for x in ['8.A', '8.B', '8.C', '8.D']):
                    if text.strip() and text.lower() not in ['quesitos']:
                        self.data[current_section].append(text.strip())

    def get_all(self) -> Dict:
        """Retorna todos os dados extraídos"""
        return self.data.copy()


# ============================================================================
# WRAPPER FUNCTION
# ============================================================================

def extract_checklist(doc_path: str) -> Dict:
    """
    Extrai dados de checklist em qualquer versão.

    Auto-detecta v1 ou v2 e chama o extrator apropriado.

    Args:
        doc_path: Caminho para o arquivo .docx do checklist

    Returns:
        Dict com dados extraídos (flat structure)

    Raises:
        FileNotFoundError: Se arquivo não existe
        ValueError: Se arquivo não é um DOCX válido
    """
    path = Path(doc_path)

    if not path.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {path}")

    if path.suffix.lower() != '.docx':
        raise ValueError(f"Arquivo deve ser .docx, recebido: {path.suffix}")

    # Abre documento
    doc = Document(str(path))

    # Detecta versão
    version = detect_checklist_version(doc)

    # Extrai com extrator apropriado
    if version == "v2":
        extractor = ChecklistExtractorV2(doc)
    else:
        extractor = ChecklistExtractorV1(doc)

    return extractor.get_all()


if __name__ == '__main__':
    import sys

    if len(sys.argv) < 2:
        print("USAGE: python extract_checklist_v2.py <checklist.docx>")
        sys.exit(1)

    doc_path = sys.argv[1]

    try:
        dados = extract_checklist(doc_path)
        print(f"Versão detectada: v{'2' if len(Document(doc_path).tables) >= 15 else '1'}")
        print(f"Processo: {dados.get('processo', 'N/A')}")
        print(f"Reclamante: {dados.get('reclamante', 'N/A')}")
        print(f"Cargo: {dados.get('cargo', 'N/A')}")
        print(f"Acompanhantes: {len(dados.get('acompanhantes', []))} pessoas")
        print(f"Atividades: {len(dados.get('atividades', []))} linhas")
        print("\nDados extraídos com sucesso!")
    except Exception as e:
        print(f"Erro ao extrair: {e}", file=sys.stderr)
        sys.exit(1)
