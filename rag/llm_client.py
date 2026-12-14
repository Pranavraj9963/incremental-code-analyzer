"""Pluggable LLM client supporting OpenAI, Anthropic, Ollama, and offline mode."""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


class BaseLLMClient(ABC):
    """Minimal interface for chat/completion providers used by analysis and patching."""

    provider_name: str = "base"

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Return raw text response for a system + user prompt pair."""


class OpenAILLMClient(BaseLLMClient):
    """OpenAI chat completion client reading OPENAI_API_KEY from environment."""

    provider_name = "openai"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        from openai import OpenAI

        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self._client = OpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        response = self._client.chat.completions.create(
            model=self.model,
            temperature=0.0,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return response.choices[0].message.content or ""


class AnthropicLLMClient(BaseLLMClient):
    """Anthropic Claude client reading ANTHROPIC_API_KEY from environment."""

    provider_name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        from anthropic import Anthropic

        self.model = model or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
        self._client = Anthropic(api_key=api_key or os.getenv("ANTHROPIC_API_KEY"))

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=1500,
            temperature=0.0,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return "".join(block.text for block in response.content if hasattr(block, "text"))


class OllamaLLMClient(BaseLLMClient):
    """Local Ollama client using OLLAMA_MODEL and OLLAMA_BASE_URL."""

    provider_name = "ollama"

    def __init__(self, model: str | None = None, host: str | None = None) -> None:
        import ollama

        self.model = model or os.getenv("OLLAMA_MODEL", "llama3.1")
        self._client = ollama.Client(host=host or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"))

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        response = self._client.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return response["message"]["content"]


class OfflineHeuristicLLMClient(BaseLLMClient):
    """Marker client signaling that offline deterministic AST/rule analysis should run."""

    provider_name = "offline_heuristic"

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        return "[]"


def create_llm_client(provider: str | None = None) -> BaseLLMClient:
    """Select an LLM client from provider arg or environment configuration."""
    selected = (provider or os.getenv("LLM_PROVIDER", "auto")).strip().lower()

    if selected == "openai" or (selected == "auto" and os.getenv("OPENAI_API_KEY")):
        return OpenAILLMClient()
    if selected == "anthropic" or (selected == "auto" and os.getenv("ANTHROPIC_API_KEY")):
        return AnthropicLLMClient()
    if selected == "ollama":
        return OllamaLLMClient()

    logger.info("No external LLM API key configured; using offline deterministic AST/heuristic analyzer.")
    return OfflineHeuristicLLMClient()
