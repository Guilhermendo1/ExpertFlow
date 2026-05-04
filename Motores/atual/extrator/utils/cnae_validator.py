#!/usr/bin/env python3
"""
SmartFlow — Validador de CNAE contra registro oficial do IBGE.

Baixa catálogo CNAE via API IBGE e valida códigos extraídos.
Oferece fuzzy match para descrições próximas.

Uso:
  from utils.cnae_validator import validar_cnae, buscar_cnae_por_descricao
"""

import json
import re
import logging
import urllib.request
from pathlib import Path

log = logging.getLogger("smartflow.cnae_validator")

# Cache local do catálogo CNAE
_CACHE_PATH = Path(__file__).resolve().parent.parent / "Dados" / "cnae_catalogo.json"
_catalogo = None


def _carregar_catalogo() -> dict:
    """Carrega catálogo CNAE (cache local ou API IBGE)."""
    global _catalogo
    if _catalogo is not None:
        return _catalogo

    # Tentar cache local
    if _CACHE_PATH.exists():
        try:
            data = json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
            if len(data) > 100:
                _catalogo = data
                return _catalogo
        except Exception:
            pass

    # Baixar do IBGE
    log.info("Baixando catálogo CNAE do IBGE...")
    try:
        req = urllib.request.Request(
            "https://servicodados.ibge.gov.br/api/v2/cnae/subclasses",
            headers={"User-Agent": "SmartFlow/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode("utf-8"))

        catalogo = {}
        for item in raw:
            code = item.get("id", "")
            desc = item.get("descricao", "")
            classe = item.get("classe", {})
            grupo = classe.get("grupo", {}) if isinstance(classe, dict) else {}
            divisao = grupo.get("divisao", {}) if isinstance(grupo, dict) else {}

            catalogo[code] = {
                "descricao": desc,
                "classe": classe.get("descricao", "") if isinstance(classe, dict) else "",
                "grupo": grupo.get("descricao", "") if isinstance(grupo, dict) else "",
                "divisao": divisao.get("descricao", "") if isinstance(divisao, dict) else "",
            }

        # Salvar cache
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_PATH.write_text(json.dumps(catalogo, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("Catálogo CNAE salvo: %d subclasses", len(catalogo))

        _catalogo = catalogo
        return _catalogo

    except Exception as e:
        log.warning("Falha ao baixar catálogo CNAE: %s", e)
        _catalogo = {}
        return _catalogo


def validar_cnae(codigo: str) -> dict:
    """Valida um código CNAE e retorna informações.

    Args:
        codigo: código CNAE (ex: "2599-1/99", "25991", "2599199")

    Returns:
        dict com valido, codigo_normalizado, descricao, classe, grupo, divisao
    """
    if not codigo:
        return {"valido": False, "erro": "Código vazio"}

    # Normalizar: remover pontuação, manter só dígitos
    digits = re.sub(r'[^0-9]', '', str(codigo))

    if len(digits) < 5:
        return {"valido": False, "erro": f"Código muito curto: {digits}", "codigo_normalizado": digits}

    # Tentar match com 7 dígitos (subclasse) ou 5 dígitos (classe)
    catalogo = _carregar_catalogo()

    # Match exato (7 dígitos)
    if digits in catalogo:
        info = catalogo[digits]
        return {
            "valido": True,
            "codigo_normalizado": digits,
            "descricao": info["descricao"],
            "classe": info["classe"],
            "grupo": info["grupo"],
            "divisao": info["divisao"],
        }

    # Match por classe (5 primeiros dígitos)
    prefix = digits[:5]
    matches = {k: v for k, v in catalogo.items() if k.startswith(prefix)}
    if matches:
        first = next(iter(matches.values()))
        return {
            "valido": True,
            "codigo_normalizado": prefix,
            "descricao": first["classe"],
            "classe": first["classe"],
            "match_tipo": "classe",
            "subclasses": len(matches),
        }

    return {"valido": False, "erro": f"CNAE {digits} não encontrado no catálogo IBGE"}


def buscar_cnae_por_descricao(descricao: str, limit: int = 5) -> list:
    """Busca CNAEs por descrição (text search simples).

    Args:
        descricao: texto parcial (ex: "metalurgia", "construção civil")
        limit: máximo de resultados

    Returns:
        lista de dicts com codigo, descricao
    """
    if not descricao or len(descricao) < 3:
        return []

    catalogo = _carregar_catalogo()
    desc_lower = descricao.lower()
    palavras = desc_lower.split()

    results = []
    for code, info in catalogo.items():
        text = (info.get("descricao", "") + " " + info.get("classe", "")).lower()
        if all(p in text for p in palavras):
            results.append({
                "codigo": code,
                "descricao": info["descricao"],
                "classe": info["classe"],
            })
            if len(results) >= limit:
                break

    return results


# ============================================================
# CLI
# ============================================================

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Uso:")
        print("  python3 cnae_validator.py <codigo>          # Validar CNAE")
        print("  python3 cnae_validator.py --busca <texto>   # Buscar por descrição")
        sys.exit(1)

    if "--busca" in sys.argv:
        idx = sys.argv.index("--busca")
        texto = " ".join(sys.argv[idx + 1:])
        results = buscar_cnae_por_descricao(texto)
        for r in results:
            print(f"  {r['codigo']}: {r['descricao']}")
    else:
        result = validar_cnae(sys.argv[1])
        print(json.dumps(result, ensure_ascii=False, indent=2))
