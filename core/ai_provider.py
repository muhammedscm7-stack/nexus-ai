"""Pluggable providers for OpenAI-compatible chat APIs."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from config import (
    VERSION,
    ProviderSpec,
    get_api_key,
    provider_spec,
    redact,
    resolved_base_url,
)


class ProviderError(Exception):
    """A user-facing provider failure. `hint` is safe to show in the terminal."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class StreamUnsupported(ProviderError):
    """The provider rejected streaming, so NEXUS can retry once without it."""


class AIProvider(ABC):
    """A streaming chat backend. New providers subclass this."""

    @abstractmethod
    async def stream(
        self,
        messages: list[dict[str, str]],
        temperature: float,
    ) -> AsyncIterator[str]:
        if False:  # pragma: no cover
            yield ""


class OpenAICompatibleProvider(AIProvider):
    """Works with OpenAI, Groq, OpenRouter, Ollama, and similar /v1 APIs."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        extra_headers: dict[str, str] | None = None,
        requires_key: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.extra_headers = extra_headers or {}
        self.requires_key = requires_key
        self._transport = transport

    async def stream(
        self,
        messages: list[dict[str, str]],
        temperature: float,
    ) -> AsyncIterator[str]:
        if self.requires_key and not self.api_key:
            raise ProviderError(
                "No API key is configured.",
                "In this chat, type /settings and choose API key. Or paste your key into nexus-ai\\.env on the line NEXUS_API_KEY. Ollama can run with no key.",
            )
        if not self.base_url:
            raise ProviderError(
                "This provider needs a base URL.",
                "Set it in /settings. OpenAI-compatible URLs usually end in /v1.",
            )

        yielded = False
        try:
            async for chunk in self._attempt(messages, temperature, stream=True):
                yielded = True
                yield chunk
            return
        except StreamUnsupported:
            if yielded:
                raise ProviderError(
                    "The provider stopped the stream.",
                    "Try the request again.",
                ) from None
        except httpx.ConnectError as exc:
            if yielded:
                raise ProviderError(
                    "The connection dropped while NEXUS was answering.",
                    "Send the message again to continue.",
                ) from exc
            try:
                async for chunk in self._attempt(messages, temperature, stream=True):
                    yield chunk
                return
            except httpx.ConnectError as retry_exc:
                raise ProviderError(
                    "Could not connect to the AI provider.",
                    self._connect_hint(),
                ) from retry_exc
            except httpx.TimeoutException as retry_exc:
                raise ProviderError(
                    "The AI provider timed out.",
                    "Check your connection and try a shorter request.",
                ) from retry_exc
            except httpx.HTTPError as retry_exc:
                raise ProviderError(
                    "The network request failed.",
                    "Check your connection and try again.",
                ) from retry_exc
        except httpx.TimeoutException as exc:
            raise ProviderError(
                "The AI provider timed out.",
                "Check your connection and try a shorter request.",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                "The network request failed.",
                "Check your connection and try again.",
            ) from exc

        try:
            async for chunk in self._attempt(messages, temperature, stream=False):
                yield chunk
        except httpx.ConnectError as exc:
            raise ProviderError("Could not connect to the AI provider.", self._connect_hint()) from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(
                "The AI provider timed out.",
                "Check your connection and try again.",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                "The network request failed.",
                "Check your connection and try again.",
            ) from exc

    async def _attempt(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        *,
        stream: bool,
    ) -> AsyncIterator[str]:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": stream,
        }
        timeout = httpx.Timeout(120.0, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
            if stream:
                async with client.stream(
                    "POST",
                    self._endpoint(),
                    headers=self._headers(),
                    json=payload,
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", errors="replace")
                        raise self._error_from_status(response.status_code, body)
                    async for line in response.aiter_lines():
                        for piece in self._pieces_from_line(line):
                            yield piece
                return

            response = await client.post(self._endpoint(), headers=self._headers(), json=payload)
            if response.status_code >= 400:
                raise self._error_from_status(response.status_code, response.text)
            content = self._content_from_json(response.json())
            if content:
                yield content

    def _endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"NEXUS-AI/{VERSION}",
            **self.extra_headers,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _connect_hint(self) -> str:
        if "11434" in self.base_url:
            return "Start Ollama and pull a model, for example: ollama pull llama3.2"
        return "Check your network, the provider address, and any proxy settings."

    def _pieces_from_line(self, line: str) -> list[str]:
        stripped = line.strip()
        if not stripped or stripped.startswith(":"):
            return []
        if not stripped.startswith("data:"):
            return []
        data = stripped[5:].strip()
        if not data or data == "[DONE]":
            return []
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return []
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise ProviderError(redact(message or "The provider returned an error."))
        return [self._content_from_json(payload)] if self._content_from_json(payload) else []

    def _content_from_json(self, payload: Any) -> str:
        if not isinstance(payload, dict):
            return ""
        choices = payload.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        choice = choices[0]
        delta = choice.get("delta") or {}
        content = delta.get("content") if isinstance(delta, dict) else None
        if content is None:
            message = choice.get("message") or {}
            content = message.get("content") if isinstance(message, dict) else None
        return str(content) if content else ""

    def _error_from_status(self, status: int, body: str) -> ProviderError:
        message = redact(self._extract_message(body) or f"The provider returned HTTP {status}.")
        if status == 400 and "stream" in body.lower():
            return StreamUnsupported(message)
        hint = ""
        if status in {401, 403}:
            hint = "The API key was rejected. Update it with /settings. NEXUS will not print the key."
        elif status == 404:
            hint = "Check the model with /model and the base URL with /settings."
        elif status == 429:
            hint = "The provider is rate-limiting requests. Wait a moment and try again."
        elif status >= 500:
            hint = "The provider had a server error. Try again shortly."
        return ProviderError(message, hint)

    def _extract_message(self, body: str) -> str:
        text = body.strip()
        if not text:
            return ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text[:300]
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or error.get("code") or "")
            if isinstance(error, str):
                return error
            if data.get("message"):
                return str(data["message"])
        return text[:300]


ProviderFactory = Callable[[dict, ProviderSpec], AIProvider]
PROVIDER_FACTORIES: dict[str, ProviderFactory] = {}


def register_factory(provider_id: str, factory: ProviderFactory) -> None:
    """Register a custom client for a provider id. OpenAI-compatible ids need no factory."""
    PROVIDER_FACTORIES[provider_id] = factory


def build_openai_compatible(settings: dict, spec: ProviderSpec) -> AIProvider:
    return OpenAICompatibleProvider(
        base_url=resolved_base_url(settings),
        api_key=get_api_key(settings),
        model=str(settings.get("model") or spec.default_model),
        extra_headers=dict(spec.extra_headers),
        requires_key=spec.requires_key,
    )


def build_provider(settings: dict) -> AIProvider:
    spec = provider_spec(settings)
    if spec.id == "nexus":
        from core.local_model import LocalProvider

        return LocalProvider()
    factory = PROVIDER_FACTORIES.get(spec.id, build_openai_compatible)
    return factory(settings, spec)
