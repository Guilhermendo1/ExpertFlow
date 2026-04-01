#!/usr/bin/env python3
"""
SmartFlow — Base Matcher: cruzamento com base existente durante extração.

Busca registros existentes no Supabase (reclamantes, empresas, advogados,
assistentes) para:
  1. Complementar dados faltantes na extração (ex: CNPJ da empresa)
  2. Enriquecer registros existentes com novos dados do PDF
  3. Evitar duplicatas por variação de nome (fuzzy match)

Uso: chamado pelo extract_final.py durante a extração.
"""

import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "database"))


# ============================================================
# NORMALIZAÇÃO PARA MATCH
# ============================================================

def _normalize_name(name):
    """Normaliza nome para comparação fuzzy."""
    if not name:
        return ''
    s = str(name).strip().lower()
    # Remover acentos
    s = unicodedata.normalize('NFD', s)
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    # Remover pontuação
    s = re.sub(r'[.,;:\'\"()\[\]{}!?]', '', s)
    # Normalizar espaços
    s = re.sub(r'\s+', ' ', s).strip()
    # Remover prefixos comuns
    s = re.sub(r'^(dr[ao]?\.?\s*|sr[ao]?\.?\s*|eng[ºo°]?\s*)', '', s)
    return s


def _similarity(a, b):
    """Calcula similaridade simples entre dois nomes normalizados."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # Verificar se um contém o outro
    if a in b or b in a:
        return 0.9
    # Comparar palavras em comum
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a or not words_b:
        return 0.0
    common = words_a & words_b
    total = words_a | words_b
    return len(common) / len(total) if total else 0.0


# ============================================================
# CACHE DA BASE (carregamento lazy, uma vez por sessão)
# ============================================================

_cache = {}


def _load_base(table, fields='id,nome'):
    """Carrega base do Supabase com cache."""
    if table in _cache:
        return _cache[table]
    try:
        from supabase_client import _get
        data = _get(f'{table}?select={fields}&limit=5000')
        # Indexar por nome normalizado
        index = {}
        for record in data:
            nome = record.get('nome', '')
            if nome:
                key = _normalize_name(nome)
                index[key] = record
        _cache[table] = {'data': data, 'index': index}
        return _cache[table]
    except Exception as e:
        print(f'  ⚠ Base matcher: erro ao carregar {table}: {e}')
        return {'data': [], 'index': {}}


def invalidate_cache(table=None):
    """Limpa cache (chamar após inserções)."""
    if table:
        _cache.pop(table, None)
    else:
        _cache.clear()


# ============================================================
# MATCH POR TABELA
# ============================================================

def match_reclamante(nome):
    """Busca reclamante na base. Retorna dict com dados ou None."""
    base = _load_base('reclamantes', 'id,nome,cpf,data_nascimento')
    return _find_best_match(nome, base, threshold=0.85)


def match_empresa(nome, cnpj=None):
    """Busca empresa na base. Prioriza CNPJ se disponível."""
    if cnpj:
        try:
            from supabase_client import _get
            cnpj_clean = re.sub(r'[^\d]', '', cnpj)
            if len(cnpj_clean) >= 11:
                results = _get(f'empresas?cnpj=like.*{cnpj_clean[-8:]}*&limit=1')
                if results:
                    return results[0]
        except:
            pass
    base = _load_base('empresas', 'id,nome,cnpj,ramo_atividade,cnae,endereco,cidade,estado')
    return _find_best_match(nome, base, threshold=0.80)


def match_advogado(nome, oab=None):
    """Busca advogado na base. Prioriza OAB se disponível."""
    if oab:
        try:
            from supabase_client import _get
            # Extrair número da OAB
            oab_num = re.sub(r'[^\d]', '', oab)
            if len(oab_num) >= 4:
                results = _get(f'advogados?oab=like.*{oab_num}*&limit=1')
                if results:
                    return results[0]
        except:
            pass
    base = _load_base('advogados', 'id,nome,oab,email,telefone,escritorio')
    return _find_best_match(nome, base, threshold=0.85)


def match_assistente(nome):
    """Busca assistente técnico na base."""
    base = _load_base('assistentes_tecnicos', 'id,nome,email,telefone,especialidade')
    return _find_best_match(nome, base, threshold=0.85)


def _find_best_match(nome, base, threshold=0.85):
    """Busca o melhor match na base pelo nome."""
    if not nome or not base.get('index'):
        return None
    nome_norm = _normalize_name(nome)
    if not nome_norm:
        return None

    # Match exato
    if nome_norm in base['index']:
        return base['index'][nome_norm]

    # Fuzzy match
    best_score = 0.0
    best_match = None
    for key, record in base['index'].items():
        score = _similarity(nome_norm, key)
        if score > best_score:
            best_score = score
            best_match = record

    if best_score >= threshold:
        return best_match
    return None


# ============================================================
# ENRIQUECER DADOS EXTRAÍDOS COM A BASE
# ============================================================

def enrich_from_base(extracted_data):
    """Enriquece dados extraídos cruzando com a base existente.

    Args:
        extracted_data: dict com dados extraídos do PDF (formato result dict)

    Returns:
        dict: dados enriquecidos com informações da base
    """
    enriched = dict(extracted_data)
    _enrichments = []

    # 1. Reclamante
    reclamante = extracted_data.get('Reclamante', '')
    if reclamante:
        match = match_reclamante(reclamante)
        if match:
            _enrichments.append(f'reclamante:{match["nome"][:20]}')

    # 2. Empresa/Reclamada
    reclamada = extracted_data.get('Reclamada', '')
    cnpj = extracted_data.get('CNPJ Reclamada', '')
    if reclamada:
        match = match_empresa(reclamada, cnpj)
        if match:
            # Complementar CNPJ se faltando
            if not cnpj and match.get('cnpj'):
                enriched['CNPJ Reclamada'] = match['cnpj']
                _enrichments.append(f'cnpj:{match["cnpj"][:14]}')
            # Complementar ramo de atividade
            if not extracted_data.get('Ramo de Atividade') and match.get('ramo_atividade'):
                enriched['Ramo de Atividade'] = match['ramo_atividade']
                _enrichments.append('ramo')
            # Complementar CNAE
            if not extracted_data.get('CNAE') and match.get('cnae'):
                enriched['CNAE'] = match['cnae']
                _enrichments.append('cnae')
            # Complementar cidade (da empresa)
            if not extracted_data.get('Cidade') and match.get('cidade'):
                enriched['Cidade'] = match['cidade']
                _enrichments.append(f'cidade:{match["cidade"][:10]}')

    # 3. Advogados
    advogados = extracted_data.get('Advogados', [])
    if advogados:
        enriched_advs = []
        for adv in advogados:
            match = match_advogado(adv.get('nome', ''), adv.get('oab', ''))
            if match:
                # Enriquecer com dados da base
                enriched_adv = dict(adv)
                if not adv.get('oab') and match.get('oab'):
                    enriched_adv['oab'] = match['oab']
                if not adv.get('email') and match.get('email'):
                    enriched_adv['email'] = match['email']
                if not adv.get('telefone') and match.get('telefone'):
                    enriched_adv['telefone'] = match['telefone']
                if not adv.get('escritorio') and match.get('escritorio'):
                    enriched_adv['escritorio'] = match['escritorio']
                enriched_advs.append(enriched_adv)
                if any(enriched_adv.get(k) and not adv.get(k) for k in ['oab', 'email', 'telefone', 'escritorio']):
                    _enrichments.append(f'adv:{adv["nome"][:15]}')
            else:
                enriched_advs.append(adv)
        enriched['Advogados'] = enriched_advs

    # 4. Assistentes técnicos
    assistentes = extracted_data.get('Assistentes Técnicos', [])
    if assistentes:
        enriched_asts = []
        for ast in assistentes:
            match = match_assistente(ast.get('nome', ''))
            if match:
                enriched_ast = dict(ast)
                if not ast.get('email') and match.get('email'):
                    enriched_ast['email'] = match['email']
                if not ast.get('especialidade') and match.get('especialidade'):
                    enriched_ast['especialidade'] = match['especialidade']
                enriched_asts.append(enriched_ast)
                if any(enriched_ast.get(k) and not ast.get(k) for k in ['email', 'especialidade']):
                    _enrichments.append(f'ast:{ast["nome"][:15]}')
            else:
                enriched_asts.append(ast)
        enriched['Assistentes Técnicos'] = enriched_asts

    if _enrichments:
        print(f'    ⚡ Base matcher: {len(_enrichments)} campos enriquecidos ({", ".join(_enrichments[:5])})')

    return enriched


# ============================================================
# CLI (teste)
# ============================================================

if __name__ == '__main__':
    import json

    # Testar match
    print('=== Teste de Match ===')
    tests = [
        ('reclamante', 'SANGELA CABRAL PEREIRA'),
        ('empresa', 'SPRAY TECHNOLOGY LTDA'),
        ('advogado', 'ANDERSON APARECIDO DE ARAUJO'),
        ('assistente', 'José Luiz Moreira'),
    ]
    for tipo, nome in tests:
        fn = {'reclamante': match_reclamante, 'empresa': match_empresa,
              'advogado': match_advogado, 'assistente': match_assistente}[tipo]
        result = fn(nome)
        if result:
            print(f'  ✅ {tipo}: "{nome}" → {result.get("nome", "")} (id={result["id"][:8]})')
        else:
            print(f'  ❌ {tipo}: "{nome}" → não encontrado')
