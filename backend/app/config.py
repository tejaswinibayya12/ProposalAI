import os, re
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", BASE_DIR / "storage")).resolve()
(STORAGE_DIR / "uploads").mkdir(parents=True, exist_ok=True)
(STORAGE_DIR / "artifacts").mkdir(parents=True, exist_ok=True)
(STORAGE_DIR / "checkpoints").mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{STORAGE_DIR}/proposalai.db")
# Plain "postgresql://" would make SQLAlchemy pick the old psycopg2 driver; we ship psycopg 3, so name it explicitly.
DATABASE_URL = re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", DATABASE_URL)
API_TOKEN = os.getenv("APP_API_TOKEN", "change-me")
AOAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AOAI_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AOAI_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
AOAI_CHAT = os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT", "")
AOAI_EMBED = os.getenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "")
EMBED_DIMS = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
CONTINGENCY_PCT = float(os.getenv("CONTINGENCY_PCT", "15"))

# --- Azure Whisper (audio transcription only) ------------------------------------------
WHISPER_DEPLOYMENT_NAME = os.getenv("AZURE_WHISPER_DEPLOYMENT_NAME", "").strip()
WHISPER_MODEL = os.getenv("AZURE_WHISPER_MODEL", "").strip()
WHISPER_ENDPOINT = os.getenv("AZURE_WHISPER_ENDPOINT", "").strip().rstrip("/")
WHISPER_API_KEY = os.getenv("AZURE_WHISPER_API_KEY", "").strip()
WHISPER_API_VERSION = os.getenv("AZURE_WHISPER_API_VERSION", "2024-06-01").strip()


def whisper_is_configured() -> bool:
    key_is_configured = bool(WHISPER_API_KEY) and not (
        WHISPER_API_KEY.startswith("<") and WHISPER_API_KEY.endswith(">")
    )
    return bool(
        WHISPER_DEPLOYMENT_NAME
        and WHISPER_MODEL
        and WHISPER_ENDPOINT.startswith("https://")
        and key_is_configured
        and WHISPER_API_VERSION
    )


WHISPER_ENABLED = whisper_is_configured()

# --- Vector backend: where the knowledge base is indexed --------------------------------
# "pgvector" = PostgreSQL + pgvector extension (hybrid search: vector + full-text, merged with Reciprocal Rank Fusion)
# "local"    = in-memory keyword search, no database needed (demo mode)
# Blank = pgvector when a Postgres connection is configured, otherwise local.
def _pg_dsn() -> str:
    """libpq connection string. PG_DSN wins; otherwise it is derived from DATABASE_URL when that points at Postgres,
    so one Postgres can hold both the app tables and the vectors."""
    if os.getenv("PG_DSN"):
        return os.environ["PG_DSN"]
    if DATABASE_URL.startswith("postgresql"):
        return re.sub(r"^postgresql\+\w+://", "postgresql://", DATABASE_URL)
    return ""


PG_DSN = _pg_dsn()
PG_POOL_MAX = int(os.getenv("PG_POOL_MAX", "10"))
VECTOR_BACKEND = (os.getenv("VECTOR_BACKEND") or ("pgvector" if PG_DSN else "local")).strip().lower()
if VECTOR_BACKEND not in ("pgvector", "local"):
    raise ValueError(f"VECTOR_BACKEND must be 'pgvector' or 'local' (got '{VECTOR_BACKEND}'). Azure AI Search is no longer supported.")
if VECTOR_BACKEND == "pgvector" and not PG_DSN:
    raise ValueError("VECTOR_BACKEND=pgvector needs PG_DSN (or a postgresql DATABASE_URL) in .env")

# --- Azure AI Document Intelligence (text extraction: scans, tables, headings). Blank = use the local parsers.
DOCINTEL_ENDPOINT = os.getenv("DOCINTEL_ENDPOINT", "")
DOCINTEL_KEY = os.getenv("DOCINTEL_KEY", "")
DOCINTEL_ENABLED = bool(DOCINTEL_ENDPOINT and DOCINTEL_KEY)

LLM_DEMO_MODE = not (AOAI_ENDPOINT and AOAI_KEY and AOAI_CHAT)
# Without an embedding deployment pgvector still works, as keyword (full-text) search only.
EMBEDDINGS_ENABLED = bool(AOAI_ENDPOINT and AOAI_KEY and AOAI_EMBED)
SEARCH_DEMO_MODE = VECTOR_BACKEND == "local"
