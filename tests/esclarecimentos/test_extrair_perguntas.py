import pytest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from esclarecimentos.extrair_perguntas import extrair_perguntas_esclarecimentos

def test_extrai_numeradas():
    texto = """IMPUGNAÇÃO AO LAUDO PERICIAL
    1) O perito considerou o uso de EPIs na sua análise?
    2) Por que o perito não avaliou a ventilação do local?
    3) Qual NR fundamentou a conclusão sobre insalubridade?"""
    r = extrair_perguntas_esclarecimentos(texto, parte="reclamada")
    assert len(r) == 3
    assert all(p["parte"] == "reclamada" for p in r)

def test_extrai_letras():
    texto = """MANIFESTAÇÃO
    a) O grau de insalubridade pode ser aumentado para máximo?
    b) A exposição ao calor foi considerada?"""
    r = extrair_perguntas_esclarecimentos(texto, parte="reclamante")
    assert len(r) == 2

def test_sem_perguntas():
    r = extrair_perguntas_esclarecimentos("Documento genérico sem perguntas.")
    assert len(r) == 0
