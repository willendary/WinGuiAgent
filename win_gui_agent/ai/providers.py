# -*- coding: utf-8 -*-
"""Model-agnostic AI provider abstraction and real stdlib HTTP clients for WinGuiAgent.

Supports:
- OpenAI / DeepSeek / Groq / vLLM / LM Studio / any OpenAI-compatible HTTP endpoint
- Anthropic Claude Messages API
- Google Gemini generateContent API
- Ollama local models (/api/chat)
- NullAIProvider (explicit offline/traditional mode without external AI calls)
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from dataclasses import dataclass, field
import json
import re
import time
from typing import Any, Iterator
import urllib.error
import urllib.parse
import urllib.request

from win_gui_agent.config import AIProviderConfig, RoleModelsConfig
from win_gui_agent.core.contracts import TokenUsage
from win_gui_agent.errors import ProviderError


@dataclass
class ToolCallRequest:
    """Normalized tool/function call emitted by an AI model."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    call_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"call_id": self.call_id, "name": self.name, "arguments": dict(self.arguments)}


@dataclass
class AIResponse:
    """Standardized response envelope across all AI providers."""

    text: str = ""
    structured: dict[str, Any] | list[Any] | None = None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    provider: str = "none"
    model: str = ""
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: float = 0.0
    raw_finish_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "structured": self.structured,
            "tool_calls": [tc.to_dict() for tc in self.tool_calls],
            "provider": self.provider,
            "model": self.model,
            "usage": self.usage.to_dict(),
            "latency_ms": round(self.latency_ms, 2),
            "raw_finish_reason": self.raw_finish_reason,
        }


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse strict JSON from model text, tolerating fenced JSON blocks while rejecting invalid output."""
    text = (raw_text or "").strip()
    if not text:
        raise ProviderError("Modelo retornou resposta vazia onde JSON estruturado era esperado.")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = _JSON_FENCE_RE.search(text)
    if m:
        candidate = m.group(1).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ProviderError(
        "Resposta do modelo nao contem um objeto JSON valido.",
        retryable=True,
        details={"preview": text[:240]},
    )


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ProviderError(f"URL de provedor de IA invalida: {url!r}", retryable=False)
    return url


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str],
    timeout_s: float,
) -> dict[str, Any]:
    _validate_http_url(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, float(timeout_s))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except OSError:
            pass
        retryable = exc.code in (408, 429, 500, 502, 503, 504)
        raise ProviderError(
            f"Erro HTTP {exc.code} do provedor de IA: {err_body or exc.reason}",
            http_status=502 if exc.code >= 500 else exc.code,
            retryable=retryable,
            details={"status_code": exc.code},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(
            f"Falha de comunicacao/timeout com provedor de IA: {exc}",
            retryable=True,
        ) from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Resposta JSON malformada do provedor de IA: {exc}", retryable=True) from exc


class AIProvider(ABC):
    """Abstract model-agnostic provider interface."""

    provider_name: str = "base"

    def __init__(self, config: AIProviderConfig) -> None:
        self.config = config
        self.model = config.model

    @property
    def is_available(self) -> bool:
        return True

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        in_cost = (max(0, input_tokens) / 1_000_000.0) * max(0.0, float(self.config.input_cost_per_1m_usd))
        out_cost = (max(0, output_tokens) / 1_000_000.0) * max(0.0, float(self.config.output_cost_per_1m_usd))
        return round(in_cost + out_cost, 6)

    @abstractmethod
    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        raise NotImplementedError

    def generate_structured(
        self,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
    ) -> AIResponse:
        schema_hint = ""
        if schema:
            schema_hint = "\nRetorne EXCLUSIVAMENTE um objeto JSON valido aderente ao schema:\n" + json.dumps(schema, ensure_ascii=False)
        eff_system = (system_prompt + "\nResponda sempre em JSON estrito sem texto fora do JSON." + schema_hint).strip()
        resp = self.generate_text(
            prompt,
            system_prompt=eff_system,
            timeout_s=timeout_s,
            max_tokens=max_tokens,
            temperature=0.0,
        )
        resp.structured = extract_json_object(resp.text)
        return resp

    @abstractmethod
    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        raise NotImplementedError

    @abstractmethod
    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        raise NotImplementedError

    def stream_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> Iterator[str]:
        """Default safe chunked stream wrapper over generate_text; providers may override for native SSE."""
        resp = self.generate_text(prompt, system_prompt=system_prompt, timeout_s=timeout_s)
        text = resp.text
        chunk_size = 64
        for idx in range(0, len(text), chunk_size):
            yield text[idx : idx + chunk_size]

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self.model,
            "available": self.is_available,
            "base_url": self.config.base_url,
            "api_key_configured": bool(self.config.api_key),
        }


class NullAIProvider(AIProvider):
    """Explicit offline/traditional provider when no AI backend is configured."""

    provider_name = "none"

    def __init__(self, config: AIProviderConfig | None = None) -> None:
        super().__init__(config or AIProviderConfig(provider="none"))

    @property
    def is_available(self) -> bool:
        return False

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        raise ProviderError(
            "Nenhum provedor de IA configurado (modo tradicional/offline ativo).",
            retryable=False,
            hint="Configure provider='openai'|'anthropic'|'gemini'|'ollama'|'openai_compatible' para habilitar raciocinio por IA.",
        )

    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        return self.generate_text(prompt, system_prompt=system_prompt, timeout_s=timeout_s)

    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        return self.generate_text(prompt, system_prompt=system_prompt, timeout_s=timeout_s)


class OpenAICompatibleProvider(AIProvider):
    """Real HTTP client for OpenAI, DeepSeek, Groq, vLLM, LM Studio, and OpenAI-compatible APIs."""

    provider_name = "openai"

    def __init__(self, config: AIProviderConfig, *, provider_label: str | None = None) -> None:
        super().__init__(config)
        self.provider_name = provider_label or (config.provider or "openai")
        self.base_url = (config.base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = config.model or "gpt-4o-mini"

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _parse_chat_completion(self, data: dict[str, Any], elapsed_ms: float) -> AIResponse:
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderError("Resposta OpenAI-compatible sem choices validos.", retryable=True)
        first = choices[0]
        msg = first.get("message") or {}
        content = msg.get("content") or ""
        if isinstance(content, list):
            content = "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
        tool_calls: list[ToolCallRequest] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {"_raw": str(raw_args)}
            tool_calls.append(
                ToolCallRequest(
                    call_id=str(tc.get("id") or ""),
                    name=str(fn.get("name") or ""),
                    arguments=parsed_args if isinstance(parsed_args, dict) else {"value": parsed_args},
                )
            )
        u = data.get("usage") or {}
        in_tok = int(u.get("prompt_tokens") or 0)
        out_tok = int(u.get("completion_tokens") or 0)
        usage = TokenUsage(
            prompt_tokens=in_tok,
            completion_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            estimated_cost_usd=self.estimate_cost(in_tok, out_tok),
            model=str(data.get("model") or self.model),
            provider=self.provider_name,
        )
        return AIResponse(
            text=str(content),
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=str(data.get("model") or self.model),
            usage=usage,
            latency_ms=elapsed_ms,
            raw_finish_reason=str(first.get("finish_reason") or ""),
        )

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": int(max_tokens or self.config.max_tokens),
            "temperature": float(self.config.temperature if temperature is None else temperature),
        }
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_chat_completion(data, (time.monotonic() - t0) * 1000.0)

    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                ],
            }
        )
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": int(self.config.max_tokens),
            "temperature": 0.0,
        }
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_chat_completion(data, (time.monotonic() - t0) * 1000.0)

    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        formatted_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("inputSchema") or t.get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": formatted_tools,
            "tool_choice": "auto",
            "max_tokens": int(self.config.max_tokens),
            "temperature": 0.0,
        }
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_chat_completion(data, (time.monotonic() - t0) * 1000.0)


class AnthropicProvider(AIProvider):
    """Real HTTP client for Anthropic Claude Messages API."""

    provider_name = "anthropic"

    def __init__(self, config: AIProviderConfig) -> None:
        super().__init__(config)
        self.base_url = (config.base_url or "https://api.anthropic.com/v1").rstrip("/")
        self.model = config.model or "claude-3-5-sonnet-latest"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.config.api_key,
            "anthropic-version": "2023-06-01",
        }

    def _parse_response(self, data: dict[str, Any], elapsed_ms: float) -> AIResponse:
        blocks = data.get("content") or []
        texts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text":
                texts.append(str(blk.get("text") or ""))
            elif btype == "tool_use":
                tool_calls.append(
                    ToolCallRequest(
                        call_id=str(blk.get("id") or ""),
                        name=str(blk.get("name") or ""),
                        arguments=dict(blk.get("input") or {}),
                    )
                )
        u = data.get("usage") or {}
        in_tok = int(u.get("input_tokens") or 0)
        out_tok = int(u.get("output_tokens") or 0)
        return AIResponse(
            text="\n".join(texts),
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=str(data.get("model") or self.model),
            usage=TokenUsage(prompt_tokens=in_tok, completion_tokens=out_tok, total_tokens=in_tok + out_tok, estimated_cost_usd=self.estimate_cost(in_tok, out_tok), model=self.model, provider=self.provider_name),
            latency_ms=elapsed_ms,
            raw_finish_reason=str(data.get("stop_reason") or ""),
        )

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(max_tokens or self.config.max_tokens),
            "temperature": float(self.config.temperature if temperature is None else temperature),
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            payload["system"] = system_prompt
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/messages",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(self.config.max_tokens),
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": b64}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        if system_prompt:
            payload["system"] = system_prompt
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/messages",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        formatted = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("inputSchema") or t.get("parameters") or {"type": "object", "properties": {}},
            }
            for t in tools
        ]
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(self.config.max_tokens),
            "tools": formatted,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            payload["system"] = system_prompt
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/messages",
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)


class GeminiProvider(AIProvider):
    """Real HTTP client for Google Gemini generateContent REST API."""

    provider_name = "gemini"

    def __init__(self, config: AIProviderConfig) -> None:
        super().__init__(config)
        self.base_url = (config.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.model = config.model or "gemini-2.5-flash"

    def _endpoint(self) -> str:
        return f"{self.base_url}/models/{urllib.parse.quote(self.model, safe='')}:generateContent"

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.config.api_key} if self.config.api_key else {}

    def _parse_response(self, data: dict[str, Any], elapsed_ms: float) -> AIResponse:
        cands = data.get("candidates") or []
        if not cands or not isinstance(cands[0], dict):
            raise ProviderError("Resposta Gemini sem candidates validos.", retryable=True)
        first = cands[0]
        parts = (first.get("content") or {}).get("parts") or []
        texts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for p in parts:
            if not isinstance(p, dict):
                continue
            if "text" in p:
                texts.append(str(p["text"]))
            elif "functionCall" in p:
                fc = p["functionCall"] or {}
                tool_calls.append(
                    ToolCallRequest(
                        name=str(fc.get("name") or ""),
                        arguments=dict(fc.get("args") or {}),
                    )
                )
        um = data.get("usageMetadata") or {}
        in_tok = int(um.get("promptTokenCount") or 0)
        out_tok = int(um.get("candidatesTokenCount") or 0)
        return AIResponse(
            text="\n".join(texts),
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=self.model,
            usage=TokenUsage(prompt_tokens=in_tok, completion_tokens=out_tok, total_tokens=in_tok + out_tok, estimated_cost_usd=self.estimate_cost(in_tok, out_tok), model=self.model, provider=self.provider_name),
            latency_ms=elapsed_ms,
            raw_finish_reason=str(first.get("finishReason") or ""),
        )

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": int(max_tokens or self.config.max_tokens),
                "temperature": float(self.config.temperature if temperature is None else temperature),
            },
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        t0 = time.monotonic()
        data = _http_post_json(
            self._endpoint(),
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime_type, "data": b64}},
                    ],
                }
            ],
            "generationConfig": {"maxOutputTokens": int(self.config.max_tokens), "temperature": 0.0},
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        t0 = time.monotonic()
        data = _http_post_json(
            self._endpoint(),
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        decls = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema") or t.get("parameters") or {"type": "object", "properties": {}},
            }
            for t in tools
        ]
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [{"functionDeclarations": decls}],
            "generationConfig": {"maxOutputTokens": int(self.config.max_tokens), "temperature": 0.0},
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        t0 = time.monotonic()
        data = _http_post_json(
            self._endpoint(),
            payload,
            headers=self._headers(),
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)


class OllamaProvider(AIProvider):
    """Real HTTP client for local Ollama server (/api/chat)."""

    provider_name = "ollama"

    def __init__(self, config: AIProviderConfig) -> None:
        super().__init__(config)
        self.base_url = (config.base_url or "http://127.0.0.1:11434").rstrip("/")
        self.model = config.model or "llama3.1"

    def _parse_response(self, data: dict[str, Any], elapsed_ms: float) -> AIResponse:
        msg = data.get("message") or {}
        tool_calls: list[ToolCallRequest] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            tool_calls.append(ToolCallRequest(name=str(fn.get("name") or ""), arguments=dict(args)))
        in_tok = int(data.get("prompt_eval_count") or 0)
        out_tok = int(data.get("eval_count") or 0)
        return AIResponse(
            text=str(msg.get("content") or ""),
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=str(data.get("model") or self.model),
            usage=TokenUsage(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                estimated_cost_usd=0.0,
                model=str(data.get("model") or self.model),
                provider=self.provider_name,
            ),
            latency_ms=elapsed_ms,
            raw_finish_reason=str(data.get("done_reason") or ("stop" if data.get("done") else "")),
        )

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AIResponse:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "num_predict": int(max_tokens or self.config.max_tokens),
                "temperature": float(self.config.temperature if temperature is None else temperature),
            },
        }
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/api/chat",
            payload,
            headers={},
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def analyze_image(
        self,
        prompt: str,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt, "images": [b64]})
        payload = {"model": self.model, "messages": messages, "stream": False}
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/api/chat",
            payload,
            headers={},
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)

    def call_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        *,
        system_prompt: str = "",
        timeout_s: float | None = None,
    ) -> AIResponse:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        formatted = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("inputSchema") or t.get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]
        payload = {"model": self.model, "messages": messages, "tools": formatted, "stream": False}
        t0 = time.monotonic()
        data = _http_post_json(
            f"{self.base_url}/api/chat",
            payload,
            headers={},
            timeout_s=timeout_s or self.config.timeout_s,
        )
        return self._parse_response(data, (time.monotonic() - t0) * 1000.0)


def build_provider_from_config(cfg: AIProviderConfig) -> AIProvider:
    """Instantiate a concrete AIProvider from AIProviderConfig."""
    kind = (cfg.provider or "none").strip().lower()
    if kind in ("", "none", "offline", "disabled"):
        return NullAIProvider(cfg)
    if kind == "openai":
        return OpenAICompatibleProvider(cfg, provider_label="openai")
    if kind in ("openai_compatible", "deepseek", "groq", "vllm", "lmstudio", "local_openai"):
        return OpenAICompatibleProvider(cfg, provider_label=kind)
    if kind == "anthropic":
        return AnthropicProvider(cfg)
    if kind == "gemini":
        return GeminiProvider(cfg)
    if kind == "ollama":
        return OllamaProvider(cfg)
    raise ProviderError(
        f"Provedor de IA desconhecido: {cfg.provider!r}. Use none, openai, anthropic, gemini, ollama ou openai_compatible.",
        retryable=False,
    )


class ProviderRouter:
    """Routes AI calls to either a single shared model or independent per-role models.

    Supported roles: 'planning', 'vision', 'execution', 'validation', 'default'.
    Tracks cumulative token usage and estimated cost.
    """

    def __init__(
        self,
        default_provider: AIProvider | None = None,
        *,
        role_providers: dict[str, AIProvider] | None = None,
    ) -> None:
        self._default: AIProvider = default_provider or NullAIProvider()
        self._roles: dict[str, AIProvider] = dict(role_providers or {})
        self.total_usage = TokenUsage()

    @classmethod
    def from_configs(
        cls,
        default_cfg: AIProviderConfig,
        role_cfg: RoleModelsConfig | None = None,
    ) -> "ProviderRouter":
        default_prov = build_provider_from_config(default_cfg)
        role_map: dict[str, AIProvider] = {}
        if role_cfg is not None:
            for role in ("planning", "vision", "execution", "validation"):
                r_prov_name = getattr(role_cfg, f"{role}_provider", "").strip()
                r_model = getattr(role_cfg, f"{role}_model", "").strip()
                if r_prov_name or r_model:
                    eff_cfg = AIProviderConfig(
                        provider=r_prov_name or default_cfg.provider,
                        model=r_model or default_cfg.model,
                        api_key=default_cfg.api_key,
                        base_url=default_cfg.base_url,
                        timeout_s=default_cfg.timeout_s,
                        max_tokens=default_cfg.max_tokens,
                        temperature=default_cfg.temperature,
                        input_cost_per_1m_usd=default_cfg.input_cost_per_1m_usd,
                        output_cost_per_1m_usd=default_cfg.output_cost_per_1m_usd,
                    )
                    role_map[role] = build_provider_from_config(eff_cfg)
        return cls(default_prov, role_providers=role_map)

    def get(self, role: str = "default") -> AIProvider:
        return self._roles.get(role, self._default)

    def set_role_provider(self, role: str, provider: AIProvider) -> None:
        if role == "default":
            self._default = provider
        else:
            self._roles[role] = provider

    def has_ai(self, role: str = "default") -> bool:
        return self.get(role).is_available

    def record_usage(self, usage: TokenUsage) -> None:
        self.total_usage.add(usage)

    def summary(self) -> dict[str, Any]:
        return {
            "default": self._default.describe(),
            "roles": {role: prov.describe() for role, prov in self._roles.items()},
            "usage": self.total_usage.to_dict(),
        }
