import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_int_set(raw: str) -> set[int]:
    result: set[int] = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            result.add(int(part))
    return result


BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL: str = os.getenv("WEBAPP_URL", "").strip().rstrip("/")

ADMIN_IDS: set[int] = _parse_int_set(os.getenv("ADMIN_IDS", ""))
MODERATOR_IDS: set[int] = _parse_int_set(os.getenv("MODERATOR_IDS", ""))
# Админ автоматически имеет права модератора
ALL_STAFF_IDS: set[int] = ADMIN_IDS | MODERATOR_IDS

MODERATOR_USERNAME: str = os.getenv("MODERATOR_USERNAME", "").strip().lstrip("@")

PRICE_BASIC_COURSE: int = int(os.getenv("PRICE_BASIC_COURSE", "250"))
PRICE_PRO_COURSE: int = int(os.getenv("PRICE_PRO_COURSE", "2000"))
PRICE_NEWS_MONTHLY: int = int(os.getenv("PRICE_NEWS_MONTHLY", "1000"))

TIMEZONE: str = os.getenv("TIMEZONE", "Europe/Kyiv")
NEWS_SEND_HOUR: int = int(os.getenv("NEWS_SEND_HOUR", "12"))
NEWS_SEND_MINUTE: int = int(os.getenv("NEWS_SEND_MINUTE", "0"))

GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()

HOST: str = os.getenv("HOST", "0.0.0.0")
PORT: int = int(os.getenv("PORT", "8000"))
DEV_MODE: bool = os.getenv("DEV_MODE", "false").lower() in ("1", "true", "yes")
DEV_USER_ID: int = int(os.getenv("DEV_USER_ID", "111111111"))

DATA_DIR: Path = BASE_DIR / "data"
COURSES_STORAGE_DIR: Path = DATA_DIR / "courses_storage"
DB_PATH: Path = DATA_DIR / "app.db"
WEBAPP_DIR: Path = BASE_DIR / "webapp"

DATA_DIR.mkdir(parents=True, exist_ok=True)
COURSES_STORAGE_DIR.mkdir(parents=True, exist_ok=True)


def get_user_role(user_id: int) -> str:
    if user_id in ADMIN_IDS:
        return "admin"
    if user_id in MODERATOR_IDS:
        return "moderator"
    return "user"
