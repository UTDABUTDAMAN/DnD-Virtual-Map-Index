import os
from typing import Optional
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
INSTANCE_DIR = os.path.join(PROJECT_ROOT, "instance")

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


class Settings:
    SECRET_KEY: str = os.environ.get("SECRET_KEY") or "dev-secret-key-change-in-production"
    JWT_ALGORITHM: str = os.environ.get("JWT_ALGORITHM") or "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 24 * 7))
    ACCESS_TOKEN_COOKIE_NAME: str = "access_token"
    DATABASE_URL: str = os.environ.get("DATABASE_URL") or "postgresql+psycopg:///dnd_map_app"
    MIGRATION_DATABASE_URL: Optional[str] = os.environ.get("MIGRATION_DATABASE_URL")
    UPLOAD_FOLDER: str = os.path.join(INSTANCE_DIR, "uploads")
    DOCUMENTS_FOLDER: str = os.path.join(BASE_DIR, "documents")
    MAX_UPLOAD_BYTES: int = 32 * 1024 * 1024  # 32 MB


settings = Settings()
