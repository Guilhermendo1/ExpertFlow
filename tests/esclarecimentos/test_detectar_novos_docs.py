import pytest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from esclarecimentos.detectar_novos_docs import detectar_docs_novos, filtrar_pos_laudo

def test_detecta_novos():
    assert detectar_docs_novos({"a","b","c","d"}, {"a","b"}) == {"c","d"}

def test_sem_novos():
    assert detectar_docs_novos({"a","b"}, {"a","b"}) == set()

def test_filtra_pos_laudo():
    id_map = {
        "c": {"cat":"despacho","desc":"Impugnação ao Laudo Pericial"},
        "d": {"cat":"despacho","desc":"Manifestação sobre o Laudo"},
        "e": {"cat":"despacho","desc":"Esclarecimentos"},
    }
    r = filtrar_pos_laudo({"c","d","e"}, id_map)
    assert len(r) == 3
