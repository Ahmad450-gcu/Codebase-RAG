import logging
from typing import Protocol, TypeVar
from pydantic import BaseModel

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

class LLMUnavailableError(RuntimeError):
    pass

def is_rate_limit(exc: Exception) -> bool:
    return type(exc).__name__ == "RateLimitError" or getattr(exc, "status_code", None) == 429

class LLMProvider(Protocol):
    generation_model: str
    grader_model: str

    def structured(self, messages: list[dict], schema: type[T], role: str = "generation") -> T: ...

class GroqProvider:
    def __init__(self, api_key: str, generation_model: str, grader_model: str, temperature: float = 0.0,
                 timeout: float = 60.0, reasoning_effort: dict[str, str | None] | None = None):
        from langchain_groq import ChatGroq

        self.generation_model = generation_model
        self.grader_model = grader_model
        reasoning_effort = reasoning_effort or {}
        self._models = {}
        for role, name in (("generation", generation_model), ("grader", grader_model)):
            options = {"reasoning_effort": reasoning_effort[role]} if reasoning_effort.get(role) else {}
            self._models[role] = ChatGroq(
                model=name, api_key=api_key, temperature=temperature, timeout=timeout, max_retries=4, **options,
            )

    # sampled output occasionally fails to parse; a retry is cheaper than failing the request
    _ATTEMPTS = ("json_schema", "json_schema", "function_calling")

    def structured(self, messages: list[dict], schema: type[T], role: str = "generation") -> T:
        model = self._models[role]
        last_error: Exception | None = None
        for method in self._ATTEMPTS:
            try:
                result = model.with_structured_output(schema, method=method).invoke(messages)
                if result is not None:
                    return result
            except Exception as exc:
                if is_rate_limit(exc):
                    raise
                last_error = exc
                logger.warning("structured output with %s failed: %s", method, type(exc).__name__)
        raise LLMUnavailableError(f"model returned no valid structured output ({type(last_error).__name__})")

def create_provider(settings) -> LLMProvider | None:
    if settings.llm_provider == "groq":
        key = settings.groq_api_key
        if not key or key.startswith("replace_with"):
            return None
        return GroqProvider(
            key, settings.generation_model, settings.grader_model, settings.llm_temperature,
            settings.llm_timeout_seconds,
            {"generation": settings.generation_reasoning_effort, "grader": settings.grader_reasoning_effort},
        )
    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
