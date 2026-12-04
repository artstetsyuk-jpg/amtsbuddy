"""Settings and paths. Secrets come from the .env file (see .env.example)."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# On Streamlit Cloud, secrets are set in the app settings instead of a .env file
if not (BASE_DIR / ".env").exists():
    try:
        import streamlit as _st
        for _k, _v in _st.secrets.items():
            if isinstance(_v, (str, int, float)) and _k not in os.environ:
                os.environ[_k] = str(_v)
    except Exception:
        pass

# Optional password for the website (set it when the site is online)
APP_PASSWORD = os.getenv("APP_PASSWORD", "")

DATA_DIR = BASE_DIR / "data"
VAULT_DIR = DATA_DIR / "vault"
LETTERS_DIR = DATA_DIR / "letters"
OUTPUT_DIR = DATA_DIR / "output"
for d in (DATA_DIR, VAULT_DIR, LETTERS_DIR, OUTPUT_DIR):
    d.mkdir(parents=True, exist_ok=True)

TZ = ZoneInfo("Europe/Vienna")

# Which AI reads the letters: gemini (free tier) | grok (hackathon) | claude
AI_PROVIDER = os.getenv("AI_PROVIDER", "gemini").strip().lower()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")

XAI_API_KEY = os.getenv("XAI_API_KEY", "")
GROK_MODEL = os.getenv("GROK_MODEL", "grok-4.7")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")

PROVIDER_KEYS = {"gemini": GEMINI_API_KEY, "grok": XAI_API_KEY, "claude": ANTHROPIC_API_KEY}
PROVIDER_MODELS = {"gemini": GEMINI_MODEL, "grok": GROK_MODEL, "claude": CLAUDE_MODEL}
PROVIDER_KEY_NAMES = {"gemini": "GEMINI_API_KEY", "grok": "XAI_API_KEY", "claude": "ANTHROPIC_API_KEY"}

GMAIL_ADDRESS = os.getenv("GMAIL_ADDRESS", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "")
GMAIL_LOOKBACK_DAYS = int(os.getenv("GMAIL_LOOKBACK_DAYS", "14"))
GMAIL_CHECK_MINUTES = int(os.getenv("GMAIL_CHECK_MINUTES", "5"))

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")  # optional; otherwise set by /start

# Days before the deadline when Telegram reminders are sent
REMINDER_DAYS = [7, 3, 1, 0]

# Subject tag that forces processing of any email (e.g. when you forward something)
FORCE_TAG = "#amt"

LANGUAGES = [
    "English", "Deutsch", "Українська", "Русский", "Türkçe", "Bosanski/Hrvatski/Srpski",
    "Polski", "Română", "العربية", "فارسی", "Español", "Français", "Italiano",
    "Português", "中文", "हिन्दी",
]
