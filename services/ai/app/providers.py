"""Model provider adapters behind one small interface.

    generate(bundle, prompt_version, repair=None) -> RawResult

The SDK client is injected, so tests use fakes and never call a real API.
The model is an exact, pinned id from the environment (AI_MODEL).
"""

import base64
import time
from dataclasses import dataclass
from typing import Any, Protocol

from app.bundle import Bundle
from app.explain_schema import OUTPUT_JSON_SCHEMA
from app.prompts import MODEL_PARAMS

REPAIR_INSTRUCTION = (
    "Your previous reply could not be used. {problem} "
    "Reply again with the corrected JSON object only, following every rule in your instructions."
)


@dataclass(frozen=True)
class Repair:
    """A second attempt: the model sees its rejected output and why."""

    previous_output: str
    problem: str


@dataclass(frozen=True)
class RawResult:
    text: str
    tokens_in: int
    tokens_out: int  # includes thinking tokens: they're billed as output
    latency_ms: int
    model: str  # the model that actually answered (a fallback can differ)


class ProviderError(Exception):
    """A failed call. `retryable` errors (rate limits, timeouts, 5xx) go back in
    the queue; the rest fail the job at once. `usage` is set when the call was
    still billed (a refusal), so the spend is recorded."""

    def __init__(self, message: str, retryable: bool, usage: "RawResult | None" = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.usage = usage


class Provider(Protocol):
    name: str
    model: str

    def generate(self, bundle: Bundle, prompt_version: str, repair: Repair | None = None) -> RawResult: ...


def _ms_since(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


# Claude models that take server-side refusal fallbacks (`fallbacks: "default"`).
CLAUDE_FALLBACK_MODELS = {
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeProvider:
    """Anthropic Messages API with structured output (`output_config.format`).

    No `temperature`: current Claude models reject sampling parameters, so the
    spec's 0.2 applies to Gemini only. Thinking can't be switched off on these
    models; effort is pinned per prompt version instead.
    """

    name = "claude"

    def __init__(self, model: str, client: Any = None, fallbacks: bool = True) -> None:
        if client is None:
            import anthropic

            # Short enough that a job claimed late in a drain still ends inside
            # Vercel's 300 s function limit (see app/generation.py drain).
            # No SDK retries: a retryable failure goes back in the queue instead.
            client = anthropic.Anthropic(timeout=60.0, max_retries=0)
        self.model = model
        self.client = client
        # Off for the Phase 5 ablation, where a silent model swap would mix results.
        self.fallbacks = fallbacks and model in CLAUDE_FALLBACK_MODELS

    def _request(self, bundle: Bundle, prompt_version: str, repair: Repair | None) -> dict[str, Any]:
        params = MODEL_PARAMS[prompt_version]
        content: list[dict[str, Any]] = []
        for label, jpeg in bundle.images:
            content.append({"type": "text", "text": f"Image: {label}"})
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(jpeg).decode("ascii"),
                    },
                }
            )
        content.append({"type": "text", "text": bundle.user_text})
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        if repair:
            messages += [
                {"role": "assistant", "content": repair.previous_output or "(empty)"},
                {"role": "user", "content": REPAIR_INSTRUCTION.format(problem=repair.problem)},
            ]
        return {
            "model": self.model,
            "max_tokens": params["max_tokens"],
            "system": bundle.system,
            "messages": messages,
            "output_config": {
                "effort": params["claude_effort"],
                "format": {"type": "json_schema", "schema": bundle.schema or OUTPUT_JSON_SCHEMA},
            },
        }

    def generate(self, bundle: Bundle, prompt_version: str, repair: Repair | None = None) -> RawResult:
        import anthropic

        request = self._request(bundle, prompt_version, repair)
        start = time.monotonic()
        try:
            if self.fallbacks:
                response = self.client.beta.messages.create(
                    **request, betas=[CLAUDE_FALLBACK_BETA], fallbacks="default"
                )
            else:
                response = self.client.messages.create(**request)
        except anthropic.RateLimitError as e:
            raise ProviderError(f"Claude rate limit: {e.message}", retryable=True) from e
        except anthropic.APIStatusError as e:
            retryable = e.status_code >= 500 or e.status_code in (408, 409)
            raise ProviderError(f"Claude API error {e.status_code}: {e.message}", retryable) from e
        except anthropic.APIConnectionError as e:  # includes timeouts
            raise ProviderError(f"Claude connection error: {e}", retryable=True) from e

        usage = response.usage
        tokens_in = (
            usage.input_tokens
            + (getattr(usage, "cache_creation_input_tokens", None) or 0)
            + (getattr(usage, "cache_read_input_tokens", None) or 0)
        )
        result = RawResult(
            text="".join(block.text for block in response.content if block.type == "text"),
            tokens_in=tokens_in,
            tokens_out=usage.output_tokens,
            latency_ms=_ms_since(start),
            model=response.model or self.model,
        )
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) or "unspecified"
            raise ProviderError(
                f"Claude declined the request (refusal category: {category}).", retryable=False, usage=result
            )
        if response.stop_reason == "max_tokens":
            raise ProviderError(
                "Claude's answer was cut off at the token limit.", retryable=False, usage=result
            )
        return result


class GeminiProvider:
    """Google Gen AI SDK, images sent inline (the approach v1's llm.py used)."""

    name = "gemini"

    def __init__(self, model: str, client: Any = None) -> None:
        if client is None:
            from google import genai

            # Reads GEMINI_API_KEY. 60 s per call, for the same reason as Claude's.
            client = genai.Client(http_options=genai.types.HttpOptions(timeout=60_000))
        self.model = model
        self.client = client

    def _request(self, bundle: Bundle, prompt_version: str, repair: Repair | None) -> dict[str, Any]:
        from google.genai import types

        params = MODEL_PARAMS[prompt_version]
        parts: list[Any] = []
        for label, jpeg in bundle.images:
            parts.append(types.Part.from_text(text=f"Image: {label}"))
            parts.append(types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"))
        parts.append(types.Part.from_text(text=bundle.user_text))
        contents = [types.Content(role="user", parts=parts)]
        if repair:
            contents += [
                types.Content(
                    role="model", parts=[types.Part.from_text(text=repair.previous_output or "(empty)")]
                ),
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=REPAIR_INSTRUCTION.format(problem=repair.problem))],
                ),
            ]
        config = types.GenerateContentConfig(
            system_instruction=bundle.system,
            temperature=float(params["temperature"]),
            max_output_tokens=int(params["max_tokens"]),
            response_mime_type="application/json",
            response_json_schema=bundle.schema or OUTPUT_JSON_SCHEMA,
        )
        return {"model": self.model, "contents": contents, "config": config}

    def generate(self, bundle: Bundle, prompt_version: str, repair: Repair | None = None) -> RawResult:
        import httpx2
        from google.genai import errors

        request = self._request(bundle, prompt_version, repair)
        start = time.monotonic()
        try:
            response = self.client.models.generate_content(**request)
        except errors.ServerError as e:
            raise ProviderError(f"Gemini server error {e.code}: {e.message}", retryable=True) from e
        except errors.ClientError as e:
            raise ProviderError(f"Gemini API error {e.code}: {e.message}", retryable=e.code == 429) from e
        except httpx2.TransportError as e:  # timeouts and dropped connections; its text can quote the key
            raise ProviderError(f"Gemini connection error ({type(e).__name__}).", retryable=True) from e

        usage = response.usage_metadata
        tokens_in = (usage.prompt_token_count or 0) if usage else 0
        # Thinking tokens are billed as output but counted separately by Gemini.
        tokens_out = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
        candidate = (response.candidates or [None])[0]
        result = RawResult(
            text=(response.text or "") if candidate is not None else "",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=_ms_since(start),
            model=self.model,
        )

        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            raise ProviderError(
                f"Gemini blocked the request ({feedback.block_reason}).", retryable=False, usage=result
            )
        finish = str(getattr(candidate, "finish_reason", "") or "")
        if "SAFETY" in finish or "PROHIBITED" in finish:
            raise ProviderError(f"Gemini declined to answer ({finish}).", retryable=False, usage=result)
        if "MAX_TOKENS" in finish:
            raise ProviderError(
                "Gemini's answer was cut off at the token limit.", retryable=False, usage=result
            )
        return result


def make_provider(name: str, model: str, fallbacks: bool = True) -> Provider:
    """`fallbacks=False` for the offline eval: every answer must come from the model named."""
    if name == "claude":
        return ClaudeProvider(model, fallbacks=fallbacks)
    if name == "gemini":
        return GeminiProvider(model)
    raise ValueError(f"AI_PROVIDER must be 'claude' or 'gemini', not {name!r}")
