#!/usr/bin/env python3
"""Upload e conversão do laudo final do perito. Aceita DOCX e PDF."""
import subprocess
from pathlib import Path


def converter_laudo_para_texto(arquivo_path: str) -> str:
    path = Path(arquivo_path)
    if not path.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {arquivo_path}")
    ext = path.suffix.lower()
    if ext == ".txt":
        return path.read_text(encoding="utf-8")
    if ext == ".docx":
        from docx import Document
        doc = Document(str(path))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    if ext == ".pdf":
        result = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True, text=True
        )
        if result.returncode != 0:
            raise RuntimeError(f"pdftotext falhou: {result.stderr}")
        return result.stdout
    raise ValueError(f"Formato não suportado: {ext}. Use .docx, .pdf ou .txt")


def detectar_tipo_arquivo(arquivo_path: str) -> str:
    ext = Path(arquivo_path).suffix.lower().lstrip(".")
    if ext in ("docx", "pdf", "txt"):
        return ext
    raise ValueError(f"Formato não suportado: {ext}")
