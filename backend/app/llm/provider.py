import logging
from typing import Protocol, TypeVar
from pydantic import BaseModel

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

class LLMUnavailableError(RuntimeError):
    pass

class LLMProvider(Protocol):
    generation_model: str
    grader_model: str

    def structured(self, messages: list[dict], schema: type[T], role: str = "generation") -> T: ...

class GroqProvider:
    def __init__(self, api_key: str, generation_model: str, grader_model: str,
                 temperature: float = 0.0, timeout: float = 60.0):
        from langchain_groq import ChatGroq

        self.generation_model = generation_model
        self.grader_model = grader_model
        self._models = {
            role: ChatGroq(model=name, api_key=api_key, temperature=temperature, timeout=timeout, max_retries=3)
            for role, name in (("generation", generation_model), ("grader", grader_model))
        }

    def structured(self, messages: list[dict], schema: type[T], role: str = "generation") -> T:
        model = self._models[role]
        try:
            result = model.with_structured_output(schema).invoke(messages)
        except Exception as exc:
            # some models reject tool calling for large schemas; JSON mode is the fallback
            logger.warning("structured output via tools failed (%s), retrying in json mode", type(exc).__name__)
            json_messages = [*messages, {"role": "user", "content": (
                "Respond with only a JSON object matching this schema:\n" + str(schema.model_json_schema())
            )}]
            result = model.with_structured_output(schema, method="json_mode").invoke(json_messages)
        if result is None:
            raise LLMUnavailableError("model returned no structured output")
        return result

def create_provider(settings) -> LLMProvider | None:
    if settings.llm_provider == "groq":
        key = settings.groq_api_key
        if not key or key.startswith("replace_with"):
            return None
        return GroqProvider(
            key, settings.generation_model, settings.grader_model,
            settings.llm_temperature, settings.llm_timeout_seconds,
        )
    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
