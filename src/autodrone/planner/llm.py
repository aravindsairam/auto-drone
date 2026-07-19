"""Minimal multi-vendor chat client.

Default is local Gemma via Ollama (no API keys, offline-first). The interface is
a single ``chat(messages) -> str``; swap the vendor without touching the planner.
The base ``LLMClient`` is abstract so tests inject a scripted client.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class LLMClient(ABC):
    @abstractmethod
    def chat(self, messages: list[dict]) -> str:
        """Return the assistant's text reply for a list of role/content messages."""


class OllamaClient(LLMClient):
    """Local Ollama. Defaults to Gemma; low temperature for planning stability."""

    def __init__(self, model: str = "gemma4:e4b", host: str | None = None,
                 temperature: float = 0.2) -> None:
        import ollama  # imported lazily so the pure core needs no LLM deps

        self._client = ollama.Client(host=host) if host else ollama.Client()
        self.model = model
        self.temperature = temperature

    def chat(self, messages: list[dict]) -> str:
        resp = self._client.chat(
            model=self.model,
            messages=messages,
            options={"temperature": self.temperature},
        )
        return resp["message"]["content"]


class ScriptedClient(LLMClient):
    """Test/demo client that returns canned replies in order."""

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        return self._replies.pop(0) if self._replies else "[]"
