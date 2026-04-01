import pytest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from honorarios.extrair_sentenca import extrair_dados_sentenca


def test_extrai_valor_honorarios():
    texto = "Arbitro os honorários periciais em R$ 3.500,00, a cargo da reclamada."
    r = extrair_dados_sentenca(texto)
    assert r["valor_arbitrado"] == 3500.00

def test_extrai_pagador_reclamada():
    texto = "Condeno a reclamada ao pagamento dos honorários periciais no valor de R$ 2.000,00."
    r = extrair_dados_sentenca(texto)
    assert r["pagador"] == "reclamada"

def test_extrai_pagador_reclamante():
    texto = "Honorários periciais de R$ 1.500,00 a cargo do reclamante, por ter sucumbido."
    r = extrair_dados_sentenca(texto)
    assert r["pagador"] == "reclamante"

def test_extrai_pagador_uniao():
    texto = "Honorários periciais de R$ 2.500,00 a cargo da União, nos termos do art. 790-B da CLT."
    r = extrair_dados_sentenca(texto)
    assert r["pagador"] == "uniao"

def test_extrai_resultado_deferido():
    texto = "Julgo PROCEDENTE o pedido de adicional de insalubridade em grau máximo."
    r = extrair_dados_sentenca(texto)
    assert r["resultado_pericia"] == "deferido"

def test_extrai_resultado_indeferido():
    texto = "Julgo IMPROCEDENTE o pedido de adicional de insalubridade."
    r = extrair_dados_sentenca(texto)
    assert r["resultado_pericia"] == "indeferido"

def test_extrai_resultado_parcial():
    texto = "Julgo PARCIALMENTE PROCEDENTE. Defiro insalubridade e indefiro periculosidade."
    r = extrair_dados_sentenca(texto)
    assert r["resultado_pericia"] == "parcial"

def test_texto_sem_sentenca():
    texto = "Este é um texto qualquer sem informações de sentença."
    r = extrair_dados_sentenca(texto)
    assert r["valor_arbitrado"] is None
    assert r["pagador"] is None
    assert r["resultado_pericia"] is None

def test_previsao_uniao():
    texto = "Honorários periciais de R$ 2.500,00 a cargo da União."
    r = extrair_dados_sentenca(texto, data_sentenca="15/03/2026")
    assert r["data_previsao_pagamento"] == "15/09/2026"
