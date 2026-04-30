import os
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from dotenv import load_dotenv
from sqlalchemy.pool import NullPool

load_dotenv()


def _ensure_sslmode_require(url: str) -> str:
    """Append sslmode=require if missing (Neon / managed Postgres)."""
    parsed = urlparse(url)
    q = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if not any(k.lower() == "sslmode" for k in q):
        q["sslmode"] = "require"
    new_query = urlencode(sorted(q.items()))
    return urlunparse(parsed._replace(query=new_query))


def _build_sqlalchemy_uri() -> str:
    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if database_url:
        if database_url.startswith("postgres://"):
            database_url = "postgresql://" + database_url[len("postgres://") :]
        if database_url.startswith("postgresql"):
            database_url = _ensure_sslmode_require(database_url)
        return database_url

    base_dir = os.path.abspath(os.path.dirname(__file__))
    return f"sqlite:///{os.path.join(base_dir, 'database', 'site.db')}"


def _build_engine_options(uri: str) -> dict:
    """Pooling: small pool for traditional servers; NullPool for Vercel/serverless."""
    use_null_pool = (
        os.environ.get("VERCEL") == "1"
        or os.environ.get("SQLALCHEMY_USE_NULL_POOL", "").lower() in ("1", "true", "yes")
    )
    if uri.startswith("sqlite"):
        return {"pool_pre_ping": True}

    if use_null_pool:
        return {
            "pool_pre_ping": True,
            "poolclass": NullPool,
        }

    return {
        "pool_pre_ping": True,
        "pool_size": int(os.environ.get("SQLALCHEMY_POOL_SIZE", "5")),
        "max_overflow": int(os.environ.get("SQLALCHEMY_MAX_OVERFLOW", "10")),
        "pool_recycle": int(os.environ.get("SQLALCHEMY_POOL_RECYCLE", "300")),
    }


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or "luxury-wellness-spa-secret-key-2024"

    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    SQLALCHEMY_DATABASE_URI = _build_sqlalchemy_uri()
    SQLALCHEMY_ENGINE_OPTIONS = _build_engine_options(SQLALCHEMY_DATABASE_URI)
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    WHATSAPP_NUMBER = "+1234567890"  # Replace with actual number
    SPA_NAME = "Travaa Wellness Spa & Nail Art"
    INSTAGRAM_USERNAME = "travaawellness"
