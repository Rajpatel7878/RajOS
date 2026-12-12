from app.llm.providers.base_provider import BaseLLMProvider


class LocalLLMProvider(BaseLLMProvider):

    def generate(
        self,
        prompt: str
    ):

        # No model is connected: say so plainly instead of echoing the prompt
        # (which used to show the whole system prompt to the user).
        return {
            "provider": "local",
            "response": (
                "No AI model is connected yet. Add GEMINI_API_KEY to backend/.env "
                "and set DEFAULT_LLM_PROVIDER=gemini, then restart the backend so "
                "the agents can write real answers."
            ),
        }


local_llm_provider = LocalLLMProvider()
