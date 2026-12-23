import os
from dotenv import load_dotenv

load_dotenv()


def _safe_seconds(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name) or default)
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default


class LLMConfig:

    DEFAULT_PROVIDER = os.getenv(
        "DEFAULT_LLM_PROVIDER",
        "local"
    )

    OPENAI_API_KEY = os.getenv(
        "OPENAI_API_KEY"
    )

    GEMINI_API_KEY = os.getenv(
        "GEMINI_API_KEY"
    )

    # Read the model and timeout from the existing environment settings.
    GEMINI_MODEL = (
        os.getenv("GEMINI_MODEL", "").strip()
        or "gemini-3.1-flash-lite"
    )
    GEMINI_TIMEOUT_SECONDS = _safe_seconds("GEMINI_TIMEOUT_SECONDS", 30.0)


llm_config = LLMConfig()
