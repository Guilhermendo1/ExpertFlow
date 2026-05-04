"""Fixtures para os testes do extrator quesitos_v2.

Carrega:
- golden.json: ground truth (parseado de PROCESSO DE QUESITOS.docx)
- pdfs.txt: mapeamento processo → PDF source

Fornece fixtures pytest:
- golden_data: dict[processo, {reclamante, reclamada, juizo}]
- pdf_text(processo): converte PDF → texto via pdftotext
- all_processos: lista de processos disponíveis
"""
import json
import subprocess
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"
GOLDEN_PATH = FIXTURES_DIR / "golden.json"
PDFS_TXT = FIXTURES_DIR / "pdfs.txt"

PDFTOTEXT = "/opt/homebrew/bin/pdftotext"


@pytest.fixture(scope="session")
def golden_data():
    """Ground truth do PROCESSO DE QUESITOS.docx."""
    with open(GOLDEN_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(scope="session")
def pdf_paths():
    """Dict processo → caminho do PDF (filtra linhas comentadas)."""
    paths = {}
    for line in PDFS_TXT.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        proc, path = line.split("=", 1)
        paths[proc.strip()] = path.strip()
    return paths


@pytest.fixture(scope="session")
def pdf_text(pdf_paths, tmp_path_factory):
    """Função que retorna o texto extraído de um PDF (cached por sessão)."""
    cache_dir = tmp_path_factory.mktemp("pdf_text_cache")
    cache: dict = {}

    def _get(processo: str) -> str:
        if processo in cache:
            return cache[processo]
        pdf_path = pdf_paths.get(processo)
        if not pdf_path or not Path(pdf_path).exists():
            pytest.skip(f"PDF não encontrado: {processo}")
        out_path = cache_dir / f"{processo}.txt"
        result = subprocess.run(
            [PDFTOTEXT, "-layout", pdf_path, str(out_path)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            pytest.fail(f"pdftotext falhou para {processo}: {result.stderr}")
        text = out_path.read_text(encoding="utf-8")
        cache[processo] = text
        return text

    return _get


@pytest.fixture(scope="session")
def all_processos(golden_data):
    """Lista ordenada de processos no golden."""
    return sorted(golden_data.keys())
