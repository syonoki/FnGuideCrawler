from __future__ import annotations

import os
from dataclasses import dataclass

from openai import OpenAI

DEFAULT_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_TEMPERATURE = 0.2
UNSUPPORTED_TEMPERATURE_PREFIXES = ("o1", "o3", "o4", "gpt-5")


@dataclass
class LLMConfig:
    model: str = DEFAULT_CHAT_MODEL
    temperature: float | None = DEFAULT_TEMPERATURE


def model_supports_temperature(model: str) -> bool:
    """일부 reasoning 모델은 temperature 커스터마이즈를 지원하지 않습니다."""
    name = model.lower().split("/")[-1]
    return not name.startswith(UNSUPPORTED_TEMPERATURE_PREFIXES)


def _temperature_from_env() -> float | None:
    raw = os.getenv("OPENAI_CHAT_TEMPERATURE")
    if raw is None:
        return DEFAULT_TEMPERATURE
    raw = raw.strip().lower()
    if raw in {"", "default", "none"}:
        return None
    return float(raw)


class LLMClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        config: LLMConfig | None = None,
    ) -> None:
        self.config = config or LLMConfig(
            model=os.getenv("OPENAI_CHAT_MODEL", DEFAULT_CHAT_MODEL),
            temperature=_temperature_from_env(),
        )
        self.client = OpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))

    def chat(self, messages: list[dict[str, str]]) -> str:
        request: dict[str, object] = {
            "model": self.config.model,
            "messages": messages,
        }
        if (
            self.config.temperature is not None
            and model_supports_temperature(self.config.model)
        ):
            request["temperature"] = self.config.temperature

        response = self.client.chat.completions.create(**request)
        content = response.choices[0].message.content
        return (content or "").strip()
