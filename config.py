"""Configuration centrale du projet Chatbot AMMC.

Tous les réglages du projet vivent ici, à un seul endroit.
Les valeurs sensibles ou propres à la machine sont lues depuis le fichier
`.env` (jamais envoyé sur GitHub) ; voir `.env.example` pour le modèle.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent

# ── Chemins ─────────────────────────────────────────────────────────────────
DATA_DIR = ROOT / "data"
PDFS_DIR = DATA_DIR / "pdfs"
RAW_DIR = DATA_DIR / "raw"
CHUNKS_DIR = DATA_DIR / "chunks"
REPORTS_JSON = DATA_DIR / "reports.json"
SCRAPER_META_JSON = DATA_DIR / "scraper_meta.json"
INDEX_ERRORS_JSON = DATA_DIR / "index_errors.json"
SCRAPER_MANIFEST_CSV = DATA_DIR / "manifests" / "reports_manifest.csv"
SCRAPER_COMPANIES_CSV = DATA_DIR / "companies" / "companies.csv"
SCRAPER_REPORTS_DIR = DATA_DIR / "reports"

# ── ChromaDB (base texte) ───────────────────────────────────────────────────
CHROMA_DIR = ROOT / ".chroma"
GLOBAL_COLLECTION = "rapports"

# ── Extraction ──────────────────────────────────────────────────────────────
CHUNK_SIZE = 300
CHUNK_OVERLAP = 50
EXTRACTION_CONFIDENCE_THRESHOLD = float(os.environ.get("EXTRACTION_CONFIDENCE_THRESHOLD", "0.4"))
EXTRACTION_DEBUG = os.environ.get("EXTRACTION_DEBUG", "false").lower() == "true"

# ── Modèle de langage ───────────────────────────────────────────────────────
LLM_API_KEY = os.environ.get("GROQ_API_KEY", "")
LLM_BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
# Modèle par défaut vérifié le 2026-12-03 : les anciens Llama de Groq
# (llama-3.3-70b-specdec, puis -versatile) ne sont plus accessibles aux
# clés standard ; openai/gpt-oss-120b figure dans la liste /models.
LLM_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")

# ── Recherche (RAG) ─────────────────────────────────────────────────────────
TOP_K = int(os.environ.get("TOP_K", "4"))
HISTORY_LIMIT = int(os.environ.get("HISTORY_LIMIT", "8"))

# ── PostgreSQL (base chiffres) ──────────────────────────────────────────────
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg2://ammc:ammc_secret@localhost:5432/ammc_finance",
)

# ── Serveur ─────────────────────────────────────────────────────────────────
WATCH_ENABLED = os.environ.get("WATCH_ENABLED", "true").lower() == "true"
API_TOKEN = os.environ.get("API_TOKEN", "")
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "20"))
CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
