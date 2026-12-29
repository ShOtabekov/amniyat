import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent          # .../backend
FRONTEND = BASE.parent / "frontend"                    # .../frontend
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
DATABASE_URL = os.environ.get("AMNIYAT_DB", f"sqlite:///{(DATA / 'amniyat.db').as_posix()}")
LANGS = ("tj", "ru", "uz")

# ---- ИИ-тьютор ----
# Задайте ключ в переменных окружения, чтобы включить реальную модель.
# Совместимо с OpenAI/DeepSeek chat-completions API.
LLM_API_KEY = os.environ.get("AMNIYAT_LLM_KEY", "")
LLM_BASE_URL = os.environ.get("AMNIYAT_LLM_URL", "https://api.deepseek.com/v1")
LLM_MODEL = os.environ.get("AMNIYAT_LLM_MODEL", "deepseek-chat")

# ---- Безопасность ----
# Secure-cookie включайте в проде за HTTPS: AMNIYAT_SECURE_COOKIES=1
SECURE_COOKIES = os.environ.get("AMNIYAT_SECURE_COOKIES", "") not in ("", "0", "false")
# Разрешённые внешние источники для CORS (через запятую). По умолчанию пусто:
# фронтенд раздаётся тем же сервером, кросс-доменный доступ не нужен.
CORS_ORIGINS = [o.strip() for o in os.environ.get("AMNIYAT_ORIGINS", "").split(",") if o.strip()]
