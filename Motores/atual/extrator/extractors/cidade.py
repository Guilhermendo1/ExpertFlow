from __future__ import annotations

import re


def _extract_cidade(endereco, ata_chunk='', peticao_chunk=''):
    """Extrai o município do endereço de perícia.
    Tenta, em ordem:
      1. 'cidade de X/SP' ou 'cidade de X'
      2. X/SP  (ex: 'Embu das Artes/SP')
      2b. CEP XXXXX, X/SP  (cidade após o CEP no mesmo campo)
      3. X – SP ou X - SP  (ex: 'Cajamar - SP')
      4. X, SP  (ex: 'Itapeví, SP')
      4b. X - São Paulo (estado por extenso)
      5. '- CIDADE' tudo-caps no final
      6. X antes de referência ao CEP
      7. Fim de string sem indicador de UF
      8. Jurisdição em ATA Prova Emprestada
      9. Scan de municípios conhecidos no endereço/ATA/petição (último recurso)
    """
    # Nomes de rua/logradouro/condomínio para evitar falso-positivo
    _NAO_CIDADE = re.compile(
        r'\b(?:Sala|Galpão|Galpao|Edif[ií]cio|Modulo|Módulo|Bloco|Setor|Quadra|Comp'
        r'|Lote|Loja|Empresarial|Condom[ií]nio|Condôminio|Polo|P[aá]tio|Torre|Andar'
        r'|Centro|Paineira|Parque|Mirante|Colina|Porto|Hub)\b',
        re.IGNORECASE)
    # Bairros/distritos conhecidos que NÃO são o município
    _ALIAS = {
        'Nova Itapevi': 'Itapevi', 'Jordanésia': 'Cajamar', 'Jordanesia': 'Cajamar',
        'Polvilho': 'Cajamar',
        # Distritos/bairros de São Paulo capital
        'Vila Paiva': 'São Paulo', 'Anhanguera': 'São Paulo',
        'Vila Guilherme': 'São Paulo', 'Jardim São Luís': 'São Paulo',
        'Lapa': 'São Paulo', 'Mooca': 'São Paulo', 'Penha': 'São Paulo',
        'Pinheiros': 'São Paulo', 'Santana': 'São Paulo', 'Santo Amaro': 'São Paulo',
        'São Miguel': 'São Paulo', 'Jabaquara': 'São Paulo', 'Ipiranga': 'São Paulo',
        'Itaquera': 'São Paulo', 'Capela do Socorro': 'São Paulo',
        'Campo Limpo': 'São Paulo', 'Ermelino Matarazzo': 'São Paulo',
        'Guaianases': 'São Paulo', 'Pirituba': 'São Paulo',
        'Perus': 'São Paulo',
        'Vila Mariana': 'São Paulo', 'Vila Prudente': 'São Paulo',
        'Cidade Tiradentes': 'São Paulo', 'Sapopemba': 'São Paulo',
        'Capão Redondo': 'São Paulo', 'Brasilândia': 'São Paulo',
        'Freguesia do Ó': 'São Paulo', 'Casa Verde': 'São Paulo',
        'Jaraguá': 'São Paulo', 'Mandaqui': 'São Paulo',
        'Sacomã': 'São Paulo', 'Vila Formosa': 'São Paulo',
    }

    # Municípios da Grande São Paulo/TRT2 — fallback de último recurso
    _MUNICIPIOS = [
        'Cajamar', 'Itapevi', 'Jandira', 'Barueri', 'Cotia', 'Santana de Parnaíba',
        'Embu das Artes', 'Embu-Guaçu', 'Carapicuíba', 'Osasco', 'Guarulhos',
        'Diadema', 'Santo André', 'São Bernardo do Campo', 'Mauá', 'Ribeirão Pires',
        'São Caetano do Sul', 'Mogi das Cruzes', 'Suzano', 'Itaquaquecetuba',
        'Poá', 'Ferraz de Vasconcelos', 'Guarujá', 'Santos', 'São Vicente',
        'Taubaté', 'Sorocaba', 'Campinas', 'São Paulo',
    ]

    def _normalize(city):
        city_clean = city.strip().title()
        # Match exato (não substring) para evitar "Campo Limpo" casar com "Campo Limpo Paulista"
        if city_clean in _ALIAS:
            return _ALIAS[city_clean]
        return city_clean

    def _cascade(txt):
        """Aplica os padrões 1-7 a um texto."""
        # 1. "cidade de X"
        m = re.search(
            r'cidade\s+de\s+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)(?:\s*/\s*SP|\s*[,.]|$)',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 2. X/SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*/\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 2b. CEP XXXXX, City/SP  (cidade fica depois do CEP na mesma linha)
        m = re.search(
            r'CEP[:\s]+\d{5}-?\d{3}[,\s]+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*/\s*SP\b',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 3. X – SP ou X - SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[-–]\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 4. X, SP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*,\s*SP\b', txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 4b. X - São Paulo (estado por extenso)
        m = re.search(
            r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[-–/]\s*S[aã]o\s+Paulo\b',
            txt, re.IGNORECASE)
        if m: return _normalize(m.group(1))

        # 5. "- CIDADE" tudo-caps no final da string
        m = re.search(r'[-–]\s*([A-ZÁÉÍÓÚÂÊÎÔÛÃÕÇ]{4,30})\s*$', txt.strip())
        if m: return _normalize(m.group(1))

        # 6. X imediatamente antes de referência ao CEP
        m = re.search(r'([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)\s*[,–\-]\s*CEP\b', txt, re.IGNORECASE)
        if m:
            city_cand = m.group(1).strip()
            if not _NAO_CIDADE.search(city_cand):
                return _normalize(city_cand)

        # 7. Fim de string sem indicador de UF
        m = re.search(r'(?:^|[,;])\s*([A-Za-zÀ-ú][A-Za-zÀ-ú ]{3,30}?)\s*$', txt.strip())
        if m:
            city_cand = m.group(1).strip()
            if not _NAO_CIDADE.search(city_cand) and not re.search(r'\d', city_cand):
                return _normalize(city_cand)

        return ''

    # Aplicar cascata no endereço extraído
    if endereco:
        result = _cascade(endereco)
        if result:
            # Heurística: se resultado é bairro de SP e endereço menciona São Paulo, corrigir
            if result in _ALIAS and re.search(r'\bS[ãa]o\s+Paulo\b', endereco, re.IGNORECASE):
                result = _ALIAS[result]
            return result

    # 8. Jurisdição em ATA Prova Emprestada
    if ata_chunk:
        m = re.search(
            r'Jurisdi[çc][ãa]o\s+([A-Za-zÀ-ú][A-Za-zÀ-ú ]{2,30}?)(?:\s+(?:Classe|A[çc][aã]o|\n)|$)',
            ata_chunk, re.IGNORECASE)
        if m:
            return _normalize(m.group(1))

    # 9. Scan de municípios conhecidos — último recurso
    # Busca no endereço primeiro, depois no trecho da ATA próximo ao endereço
    for source in [endereco or '', ata_chunk[:3000] if ata_chunk else '',
                   peticao_chunk[:5000] if peticao_chunk else '']:
        if not source:
            continue
        for mun in _MUNICIPIOS:
            if re.search(rf'\b{re.escape(mun)}\b', source, re.IGNORECASE):
                return _normalize(mun)

    return ''
