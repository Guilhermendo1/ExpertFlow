import pytest
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Motores" / "atual"))
from esclarecimentos.upload_laudo import converter_laudo_para_texto, detectar_tipo_arquivo


def test_converte_txt():
    with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
        f.write("Este é o laudo pericial.\nConclusão: insalubridade.")
        f.flush()
        texto = converter_laudo_para_texto(f.name)
    assert "laudo pericial" in texto
    assert "Conclusão" in texto


def test_converte_docx():
    try:
        from docx import Document
    except ImportError:
        pytest.skip("python-docx não instalado")
    doc = Document()
    doc.add_paragraph("LAUDO TÉCNICO PERICIAL")
    doc.add_paragraph("Conclusão: agente biológico presente.")
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as f:
        doc.save(f.name)
        texto = converter_laudo_para_texto(f.name)
    assert "LAUDO TÉCNICO PERICIAL" in texto
    assert "agente biológico" in texto


def test_formato_invalido():
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
        f.write(b"fake")
        f.flush()
        with pytest.raises(ValueError, match="Formato não suportado"):
            converter_laudo_para_texto(f.name)


def test_detectar_tipo():
    assert detectar_tipo_arquivo("laudo.docx") == "docx"
    assert detectar_tipo_arquivo("laudo.pdf") == "pdf"
    assert detectar_tipo_arquivo("laudo.txt") == "txt"
    with pytest.raises(ValueError):
        detectar_tipo_arquivo("foto.jpg")
