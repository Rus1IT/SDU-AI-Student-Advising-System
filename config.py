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


def _parse_group_id(raw: str) -> int:
    gid = int(raw.strip())
    if gid == 0:
        raise ValueError("advisor group chat id cannot be 0")
    return gid


def _parse_port(raw: str, default: int = 8080) -> int:
    try:
        port = int(raw)
        if 1 <= port <= 65535:
            return port
    except (TypeError, ValueError):
        pass
    return default


# Paths: keep KB_DIR with the repository; allow DATA_DIR override for persistent volumes.
KB_DIR = ROOT / "knowledge_base"
DATA_DIR = Path(_env_str("DATA_DIR", str(ROOT))).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "sandbox.db"
EXPORT_DIR = DATA_DIR / "evidence_exports"

# Telegram & Governance Console settings
TELEGRAM_BOT_TOKEN = _env_str("TELEGRAM_BOT_TOKEN", "")
PORT = _parse_port(_env_str("PORT", "8080"), default=8080)
DASHBOARD_HOST = _env_str("DASHBOARD_HOST", "127.0.0.1")

_ADMIN_IDS_RAW = _env_str("ADMIN_TELEGRAM_IDS", "")
_ADMIN_IDS_INVALID = False
try:
    ADMIN_TELEGRAM_IDS: set[int] = _parse_admin_ids(_ADMIN_IDS_RAW) if _ADMIN_IDS_RAW else set()
except ValueError:
    ADMIN_TELEGRAM_IDS = set()
    _ADMIN_IDS_INVALID = True

_ADVISOR_GROUP_RAW = _env_str("ADVISOR_GROUP_CHAT_ID", "")
_ADVISOR_GROUP_INVALID = False
try:
    ADVISOR_GROUP_CHAT_ID: int | None = _parse_group_id(_ADVISOR_GROUP_RAW) if _ADVISOR_GROUP_RAW else None
except ValueError:
    ADVISOR_GROUP_CHAT_ID = None
    _ADVISOR_GROUP_INVALID = True

# LLM provider chain
LLM_PROVIDER = _env_str("LLM_PROVIDER", "mock").lower()
GROQ_API_KEY = _env_str("GROQ_API_KEY", "")
GROQ_MODEL = _env_str("GROQ_MODEL", "openai/gpt-oss-120b")
GEMINI_API_KEY = _env_str("GEMINI_API_KEY", "")
GEMINI_MODEL = _env_str("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_API_VERSION = _env_str("GEMINI_API_VERSION", "v1beta")
OPENAI_API_KEY = _env_str("OPENAI_API_KEY", "")
OPENAI_MODEL = _env_str("OPENAI_MODEL", "gpt-4o-mini")


def _secret_status(value: str) -> str:
    if not value:
        return "not configured"
    if _is_placeholder(value):
        return "invalid"
    return "configured"


def safe_configuration_status() -> dict[str, object]:
    """Return non-secret configuration diagnostics safe for logs and audits."""
    return {
        "LLM_PROVIDER": LLM_PROVIDER,
        "PORT": PORT,
        "DASHBOARD_HOST": DASHBOARD_HOST,
        "TELEGRAM_BOT_TOKEN": _secret_status(TELEGRAM_BOT_TOKEN),
        "GROQ_API_KEY": _secret_status(GROQ_API_KEY),
        "GEMINI_API_KEY": _secret_status(GEMINI_API_KEY),
        "OPENAI_API_KEY": _secret_status(OPENAI_API_KEY),
        "ADMIN_TELEGRAM_IDS": (
            "not configured" if not _ADMIN_IDS_RAW else ("invalid" if _ADMIN_IDS_INVALID else "configured")
        ),
        "ADVISOR_GROUP_CHAT_ID": (
            "not configured" if not _ADVISOR_GROUP_RAW else ("invalid" if _ADVISOR_GROUP_INVALID else "configured")
        ),
    }


def validate_startup(require_telegram: bool = True) -> list[str]:
    """Validate startup configuration and return a list of actionable errors."""
    errors: list[str] = []

    if require_telegram and _secret_status(TELEGRAM_BOT_TOKEN) != "configured":
        errors.append("TELEGRAM_BOT_TOKEN is missing or still uses a placeholder value.")

    if LLM_PROVIDER not in VALID_PROVIDERS:
        errors.append(
            f"LLM_PROVIDER '{LLM_PROVIDER}' is invalid; expected one of {sorted(VALID_PROVIDERS)}."
        )
    elif LLM_PROVIDER == "groq" and _secret_status(GROQ_API_KEY) != "configured":
        errors.append("GROQ_API_KEY is required when LLM_PROVIDER=groq.")
    elif LLM_PROVIDER == "gemini" and _secret_status(GEMINI_API_KEY) != "configured":
        errors.append("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
    elif LLM_PROVIDER == "openai" and _secret_status(OPENAI_API_KEY) != "configured":
        errors.append("OPENAI_API_KEY is required when LLM_PROVIDER=openai.")

    if _ADMIN_IDS_INVALID:
        errors.append("ADMIN_TELEGRAM_IDS must be a comma-separated list of positive integers.")

    if _ADVISOR_GROUP_INVALID:
        errors.append("ADVISOR_GROUP_CHAT_ID must be a non-zero integer (e.g. -100...).")

    return errors