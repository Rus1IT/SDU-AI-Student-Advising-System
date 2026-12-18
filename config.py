"""Configuration loader. Secrets remain in .env and are never logged."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
# override=False ensures explicit shell overrides (e.g. LLM_PROVIDER=mock in tests) always win.
load_dotenv(ROOT / ".env", override=False)

VALID_PROVIDERS = frozenset({"mock", "openai", "gemini", "groq"})
_PLACEHOLDER_PREFIXES = ("your_", "replace_", "paste_", "changeme", "<")


def _env_str(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    return cleaned if cleaned else default


def _is_placeholder(value: str) -> bool:
    low = value.strip().lower()
    return not low or low.startswith(_PLACEHOLDER_PREFIXES)


def _parse_admin_ids(raw: str) -> set[int]:
    values = [x.strip() for x in raw.split(",") if x.strip()]
    if not values:
        raise ValueError("empty")
    ids = {int(x) for x in values}
    if any(uid <= 0 for uid in ids):
        raise ValueError("non-positive admin id")
    return ids


# Keep approved KB documents with the repo; allow DATA_DIR override for writable volumes.
KB_DIR = (ROOT / "knowledge_base").resolve()
DATA_DIR = Path(_env_str("DATA_DIR", str(ROOT))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "sandbox.db"
EXPORT_DIR = DATA_DIR / "evidence_exports"
DASHBOARD_HOST = _env_str("DASHBOARD_HOST", "127.0.0.1")

LLM_PROVIDER = _env_str("LLM_PROVIDER", "mock").lower()
BOT_TOKEN = _env_str("TELEGRAM_BOT_TOKEN")
OPENAI_API_KEY = _env_str("OPENAI_API_KEY")
GEMINI_API_KEY = _env_str("GEMINI_API_KEY")
GEMINI_MODEL = _env_str("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_API_VERSION = _env_str(
    "GEMINI_API_VERSION",
    "v1beta" if GEMINI_MODEL.endswith("-latest") else "v1",
)
GROQ_API_KEY = _env_str("GROQ_API_KEY")
GROQ_MODEL = _env_str("GROQ_MODEL", "openai/gpt-oss-120b")

_config_errors: list[str] = []

try:
    ADMIN_IDS = _parse_admin_ids(_env_str("ADMIN_TELEGRAM_IDS"))
except ValueError:
    ADMIN_IDS = set()
    _config_errors.append("ADMIN_TELEGRAM_IDS invalid or missing")

_advisor_raw = _env_str("ADVISOR_GROUP_CHAT_ID")
_advisor_invalid = False
if _advisor_raw:
    try:
        ADVISOR_GROUP_CHAT_ID: int | None = int(_advisor_raw)
        if ADVISOR_GROUP_CHAT_ID == 0:
            raise ValueError("zero chat id")
    except ValueError:
        ADVISOR_GROUP_CHAT_ID = None
        _advisor_invalid = True
        _config_errors.append("ADVISOR_GROUP_CHAT_ID invalid")
else:
    ADVISOR_GROUP_CHAT_ID = None

try:
    PORT = int(_env_str("PORT", "8787"))
    if not 1 <= PORT <= 65535:
        raise ValueError("port out of range")
except ValueError:
    PORT = 8787
    _config_errors.append("PORT invalid")

if LLM_PROVIDER not in VALID_PROVIDERS:
    _config_errors.append("LLM_PROVIDER must be mock, openai, gemini, or groq")

FALLBACK_HOTLINE = _env_str("FALLBACK_HOTLINE", "+7 700 000 0000 (SIMULATED)")
FALLBACK_EMAIL = _env_str("FALLBACK_EMAIL", "advising-sandbox@example.invalid")
STATIC_CALENDAR_URL = _env_str("STATIC_CALENDAR_URL", "https://example.invalid/mock-academic-calendar")
FALLBACK_MESSAGE = (
    "AI advising is temporarily suspended. Contact the simulated advising queue: "
    f"{FALLBACK_HOTLINE} / {FALLBACK_EMAIL}. Calendar: {STATIC_CALENDAR_URL}. "
    "Consequential questions are answered by an authorised advisor within 4 working hours."
)
APPROVED_FIELDS = ("student_id", "programme", "year", "enrolled_courses")


def validate_startup() -> list[str]:
    """Safe errors only; values and secrets are deliberately omitted."""
    errors = list(_config_errors)
    if _is_placeholder(BOT_TOKEN):
        errors.append("TELEGRAM_BOT_TOKEN missing or placeholder")
    if LLM_PROVIDER == "groq" and _is_placeholder(GROQ_API_KEY):
        errors.append("GROQ_API_KEY missing for groq provider")
    if LLM_PROVIDER == "gemini" and _is_placeholder(GEMINI_API_KEY):
        errors.append("GEMINI_API_KEY missing for gemini provider")
    if LLM_PROVIDER == "openai" and _is_placeholder(OPENAI_API_KEY):
        errors.append("OPENAI_API_KEY missing for openai provider")
    return errors


def safe_configuration_status() -> dict[str, str]:
    advisor_status = (
        "configured"
        if ADVISOR_GROUP_CHAT_ID is not None
        else ("invalid" if _advisor_invalid else "not configured")
    )
    return {
        "LLM_PROVIDER": LLM_PROVIDER,
        "PORT": str(PORT),
        "TELEGRAM_BOT_TOKEN": "loaded" if not _is_placeholder(BOT_TOKEN) else "missing",
        "ADMIN_TELEGRAM_IDS": "configured" if ADMIN_IDS else "invalid/missing",
        "ADVISOR_GROUP_CHAT_ID": advisor_status,
        "GROQ_API_KEY": "loaded" if not _is_placeholder(GROQ_API_KEY) else "not loaded",
        "GEMINI_API_KEY": "loaded" if not _is_placeholder(GEMINI_API_KEY) else "not loaded",
        "OPENAI_API_KEY": "loaded" if not _is_placeholder(OPENAI_API_KEY) else "not loaded",
    }