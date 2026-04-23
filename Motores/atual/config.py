#!/usr/bin/env python3
"""
SmartFlow — Configuração centralizada.

Carrega .env uma única vez e expõe constantes para todos os módulos.
Uso:
    from config import SUPABASE_URL, SUPABASE_KEY, MODEL_HAIKU, logger
"""

import os
import ssl
import logging
from pathlib import Path

# ============================================================
# .env loading (python-dotenv ou fallback manual)
# ============================================================

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
_env_path = _BASE_DIR / ".env"

try:
    from dotenv import load_dotenv
    # override=True porque o shell pode ter a var vazia (ex: `ANTHROPIC_API_KEY=""`
    # exportado sem valor), e sem override o load_dotenv não atualiza.
    load_dotenv(_env_path, override=True)
except ImportError:
    # Fallback: parse manual do .env
    if _env_path.exists():
        for line in _env_path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                # Também override de vars vazias do shell
                current = os.environ.get(k.strip(), "")
                if not current or not current.strip():
                    os.environ[k.strip()] = v.strip()

# ============================================================
# Supabase
# ============================================================

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")

# ============================================================
# LLM API Keys
# ============================================================

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# ============================================================
# Model Versions (configuráveis via env)
# ============================================================

MODEL_HAIKU = os.environ.get("MODEL_HAIKU", "claude-haiku-4-5-20251001")
MODEL_SONNET = os.environ.get("MODEL_SONNET", "claude-sonnet-4-20250514")
MODEL_VISION = os.environ.get("MODEL_VISION", "claude-opus-4-20250514")
MODEL_GEMINI = os.environ.get("MODEL_GEMINI", "gemini-2.0-flash")

# Campos que exigem raciocínio complexo → Sonnet
CAMPOS_COMPLEXOS = {"Insalubridade", "Periculosidade", "Quesitos Reclamante", "Quesitos Reclamada"}

# ============================================================
# SSL Context (com certificados reais)
# ============================================================

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    # Fallback: usar certificados do sistema
    SSL_CTX = ssl.create_default_context()

# ============================================================
# HTTP Config
# ============================================================

HTTP_TIMEOUT = int(os.environ.get("HTTP_TIMEOUT", "10"))
HTTP_MAX_RETRIES = int(os.environ.get("HTTP_MAX_RETRIES", "3"))

# ============================================================
# Logging
# ============================================================

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

def get_logger(name: str) -> logging.Logger:
    """Cria logger com nome do módulo."""
    return logging.getLogger(f"smartflow.{name}")

# ============================================================
# Paths
# ============================================================

PROJECT_ROOT = _BASE_DIR
DATA_DIR = _BASE_DIR / "Dados"
TEMPLATES_DIR = _BASE_DIR / "Templates"
CHECKLIST_DIR = _BASE_DIR / "Checklist"
LAUDOS_DIR = _BASE_DIR / "Laudos"
PRE_LAUDOS_DIR = _BASE_DIR / "Pre_Laudos"
PROCESSOS_DIR = Path(os.environ.get("SMARTFLOW_PROCESSOS_DIR", str(_BASE_DIR / "Processos")))
