from collections import Counter
import math
import os
from typing import Optional
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
INSTANCE_DIR = os.path.join(PROJECT_ROOT, "instance")

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


_INSECURE_DEFAULT_KEYS = {
    "dev-secret-key-change-in-production",
    "change-this-to-a-secure-random-key-in-production",
}
ALLOWED_JWT_ALGORITHMS: tuple[str, ...] = ("HS256", "HS384", "HS512")


def _is_high_entropy_secret(secret: str) -> bool:
    """Heuristic check for secret length, Shannon entropy, and absence of trivial patterns."""
    if len(secret) < 32 or len(set(secret)) < 12:
        return False

    # Reject periodic/repeated substrings (e.g., "0123456789ab" * 3)
    length = len(secret)
    for period in range(1, length // 2 + 1):
        if (secret[:period] * (length // period + 1))[:length] == secret:
            return False

    # Reject predominantly sequential ASCII runs (e.g., "0123456789abcdefghijklmnopqrstuvwxyz")
    sequential_steps = sum(
        1 for a, b in zip(secret, secret[1:]) if abs(ord(a) - ord(b)) <= 1
    )
    if sequential_steps >= length // 2:
        return False

    counts = Counter(secret)
    shannon_per_char = -sum((c / length) * math.log2(c / length) for c in counts.values())
    return (shannon_per_char * length) >= 120.0


class Settings:
    APP_ENV: str = os.environ.get("APP_ENV", "development").strip().lower()
    SECRET_KEY: str = os.environ.get("SECRET_KEY") or "dev-secret-key-change-in-production"
    JWT_ALGORITHM: str = os.environ.get("JWT_ALGORITHM") or "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 8))
    MAX_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours
    COOKIE_SECURE: bool = _env_bool("COOKIE_SECURE", APP_ENV == "production")
    TRUSTED_ORIGINS: list[str] = [
        origin.strip().rstrip("/")
        for origin in os.environ.get("TRUSTED_ORIGINS", "").split(",")
        if origin.strip()
    ]
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = int(os.environ.get("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 10))
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = int(os.environ.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 60))
    REVOKED_TOKEN_CLEANUP_INTERVAL_SECONDS: int = int(
        os.environ.get("REVOKED_TOKEN_CLEANUP_INTERVAL_SECONDS", 3600)
    )

    @property
    def ACCESS_TOKEN_COOKIE_NAME(self) -> str:
        override = os.environ.get("ACCESS_TOKEN_COOKIE_NAME")
        if override:
            return override
        return "__Host-access_token" if self.COOKIE_SECURE else "access_token"

    @property
    def CSRF_COOKIE_NAME(self) -> str:
        return "__Host-csrf_token" if self.COOKIE_SECURE else "csrf_token"
    DATABASE_URL: str = os.environ.get("DATABASE_URL") or "postgresql+psycopg:///dnd_map_app"
    MIGRATION_DATABASE_URL: Optional[str] = os.environ.get("MIGRATION_DATABASE_URL")
    UPLOAD_FOLDER: str = os.path.join(INSTANCE_DIR, "uploads")
    DOCUMENTS_FOLDER: str = os.path.join(BASE_DIR, "documents")
    MAX_UPLOAD_BYTES: int = 32 * 1024 * 1024  # 32 MB

    def validate_security_settings(self) -> None:
        """Fail closed when security-critical settings are unsafe."""
        if self.JWT_ALGORITHM not in ALLOWED_JWT_ALGORITHMS:
            raise RuntimeError(
                f"Unsupported JWT_ALGORITHM '{self.JWT_ALGORITHM}'. "
                f"Allowed values: {', '.join(ALLOWED_JWT_ALGORITHMS)}."
            )
        if not (1 <= self.ACCESS_TOKEN_EXPIRE_MINUTES <= self.MAX_ACCESS_TOKEN_EXPIRE_MINUTES):
            raise RuntimeError(
                f"ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and {self.MAX_ACCESS_TOKEN_EXPIRE_MINUTES}."
            )
        if self.REVOKED_TOKEN_CLEANUP_INTERVAL_SECONDS < 1:
            raise RuntimeError("REVOKED_TOKEN_CLEANUP_INTERVAL_SECONDS must be at least 1.")
        if self.COOKIE_SECURE and not self.ACCESS_TOKEN_COOKIE_NAME.startswith("__Host-"):
            raise RuntimeError(
                "ACCESS_TOKEN_COOKIE_NAME must use the '__Host-' prefix when COOKIE_SECURE is True."
            )
        if self.APP_ENV == "production":
            if not self.COOKIE_SECURE:
                raise RuntimeError("COOKIE_SECURE must be True in production.")
            if (
                not self.SECRET_KEY
                or self.SECRET_KEY in _INSECURE_DEFAULT_KEYS
                or not _is_high_entropy_secret(self.SECRET_KEY)
            ):
                raise RuntimeError(
                    "SECRET_KEY must be a high-entropy random string (generate one with scripts/gen_secret_key.py) "
                    "in production."
                )


settings = Settings()
