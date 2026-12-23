from google import genai
from google.genai import types
from app.llm.providers.base_provider import BaseLLMProvider
from app.llm.llm_config import llm_config


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"


class GeminiProvider(BaseLLMProvider):

    def __init__(self):
        self.api_key = llm_config.GEMINI_API_KEY

    def generate(self, prompt: str):
        api_key = self.api_key or llm_config.GEMINI_API_KEY
        if not api_key:
            return {
                "provider": "gemini",
                "response": "Gemini API key not configured.",
                "error": True,
            }

        model = (getattr(llm_config, "GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL).strip()
        try:
            timeout_seconds = float(
                getattr(llm_config, "GEMINI_TIMEOUT_SECONDS", 15.0) or 15.0
            )
            timeout_ms = max(1, int(timeout_seconds * 1000))
        except (TypeError, ValueError):
            timeout_ms = 15000

        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=timeout_ms),
            )
            response = client.models.generate_content(
                model=model,
                contents=prompt,
            )
            text = getattr(response, "text", None)
            if not isinstance(text, str) or not text.strip():
                return {
                    "provider": "gemini",
                    "response": "Empty response from Gemini.",
                    "error": True,
                }
            return {
                "provider": "gemini",
                "response": text,
                "error": False,
            }
        except Exception as exc:
            message = str(exc)
            # Never include the API key in an error string that may reach logs.
            message = message.replace(api_key, "[REDACTED]")
            return {
                "provider": "gemini",
                "response": message[:500] or "Gemini request failed.",
                "error": True,
            }


gemini_provider = GeminiProvider()
