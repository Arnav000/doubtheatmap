"""The provider adapters, with fake SDK clients: these never call a real API."""

from types import SimpleNamespace as NS
from typing import Any

import anthropic
import httpx2
import pytest
from google.genai import errors, types

from app.bundle import Bundle
from app.explain_schema import OUTPUT_JSON_SCHEMA
from app.providers import ClaudeProvider, GeminiProvider, ProviderError, Repair

BUNDLE = Bundle(system="SYSTEM", images=[("marked region", b"\xff\xd8jpeg")], user_text="USER")


class FakeAnthropic:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.kwargs: dict[str, Any] = {}
        self.used_beta = False

        def create(beta: bool) -> Any:
            def _create(**kwargs: Any) -> Any:
                self.kwargs, self.used_beta = kwargs, beta
                if error:
                    raise error
                return response

            return _create

        self.messages = NS(create=create(False))
        self.beta = NS(messages=NS(create=create(True)))


def claude_response(stop_reason: str = "end_turn", text: str = "{}", model: str = "claude-opus-5-5") -> Any:
    return NS(
        stop_reason=stop_reason,
        stop_details=NS(category="cyber") if stop_reason == "refusal" else None,
        content=[NS(type="thinking", thinking=""), NS(type="text", text=text)],
        usage=NS(
            input_tokens=100, cache_creation_input_tokens=20, cache_read_input_tokens=None, output_tokens=50
        ),
        model=model,
    )


def test_claude_request_shape() -> None:
    client = FakeAnthropic(claude_response(text='{"a": 1}'))
    result = ClaudeProvider("claude-opus-5-5", client).generate(BUNDLE, "explain_v1")

    assert (result.text, result.tokens_in, result.tokens_out, result.model) == (
        '{"a": 1}',
        120,
        50,
        "claude-opus-5-5",
    )
    k = client.kwargs
    assert (
        client.used_beta and k["fallbacks"] == "default" and k["betas"] == ["server-side-fallback-2026-07-01"]
    )
    assert "temperature" not in k and "thinking" not in k
    assert k["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": OUTPUT_JSON_SCHEMA},
    }
    assert (k["system"], k["max_tokens"]) == ("SYSTEM", 16000)
    content = k["messages"][0]["content"]
    assert [c["type"] for c in content] == ["text", "image", "text"]
    assert content[1]["source"]["media_type"] == "image/jpeg"


def test_claude_without_fallbacks_and_with_repair() -> None:
    client = FakeAnthropic(claude_response(model="claude-haiku-5-5"))
    ClaudeProvider("claude-haiku-5-5", client).generate(BUNDLE, "explain_v1", Repair("bad", "It broke."))
    assert not client.used_beta and "fallbacks" not in client.kwargs
    roles = [m["role"] for m in client.kwargs["messages"]]
    assert roles == ["user", "assistant", "user"]
    assert "It broke." in client.kwargs["messages"][2]["content"]


@pytest.mark.parametrize(("stop", "message"), [("refusal", "cyber"), ("max_tokens", "cut off")])
def test_claude_billed_stops_are_final_and_carry_usage(stop: str, message: str) -> None:
    client = FakeAnthropic(claude_response(stop_reason=stop))
    with pytest.raises(ProviderError, match=message) as e:
        ClaudeProvider("claude-opus-5-5", client).generate(BUNDLE, "explain_v1")
    assert e.value.retryable is False and e.value.usage is not None and e.value.usage.tokens_in == 120


def _status_error(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx2.Response(code, request=request), body=None)


@pytest.mark.parametrize(
    ("error", "retryable"),
    [
        (_status_error(anthropic.RateLimitError, 429), True),
        (_status_error(anthropic.InternalServerError, 529), True),
        (_status_error(anthropic.BadRequestError, 400), False),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x")), True),
    ],
)
def test_claude_error_mapping(error: Exception, retryable: bool) -> None:
    with pytest.raises(ProviderError) as e:
        ClaudeProvider("claude-opus-5-5", FakeAnthropic(error=error)).generate(BUNDLE, "explain_v1")
    assert e.value.retryable is retryable and e.value.usage is None


class FakeGemini:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.kwargs: dict[str, Any] = {}

        def generate_content(**kwargs: Any) -> Any:
            self.kwargs = kwargs
            if error:
                raise error
            return response

        self.models = NS(generate_content=generate_content)


def gemini_response(finish: Any = types.FinishReason.STOP, blocked: Any = None) -> Any:
    return NS(
        text='{"a": 1}',
        candidates=[NS(finish_reason=finish)],
        prompt_feedback=NS(block_reason=blocked) if blocked else None,
        usage_metadata=NS(prompt_token_count=300, candidates_token_count=40, thoughts_token_count=60),
    )


def gemini_that_times_out_on_repair() -> GeminiProvider:
    """The first reply breaks the output rules and is billed; the second call times out."""
    client = FakeGemini(gemini_response())
    first = client.models.generate_content

    def generate_content(**kwargs: Any) -> Any:
        if len(kwargs["contents"]) > 1:  # the repair call carries the rejected reply
            raise httpx2.ReadTimeout("timed out")
        return first(**kwargs)

    client.models.generate_content = generate_content
    return GeminiProvider("gemini-3.5-flash-lite", client)


def test_gemini_request_shape() -> None:
    client = FakeGemini(gemini_response())
    result = GeminiProvider("gemini-3.5-flash-lite", client).generate(BUNDLE, "explain_v1")
    assert (result.tokens_in, result.tokens_out) == (300, 100)  # thinking billed as output

    config = client.kwargs["config"]
    assert (config.temperature, config.max_output_tokens) == (0.2, 16000)
    assert (config.response_mime_type, config.response_json_schema) == (
        "application/json",
        OUTPUT_JSON_SCHEMA,
    )
    assert config.system_instruction == "SYSTEM"
    [content] = client.kwargs["contents"]
    assert content.parts[1].inline_data.mime_type == "image/jpeg"
    assert content.parts[-1].text == "USER"


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (gemini_response(finish=types.FinishReason.MAX_TOKENS), "cut off"),
        (gemini_response(finish=types.FinishReason.SAFETY), "declined"),
        (gemini_response(blocked=types.BlockedReason.SAFETY), "blocked"),
    ],
)
def test_gemini_billed_stops(response: Any, message: str) -> None:
    with pytest.raises(ProviderError, match=message) as e:
        GeminiProvider("gemini-3.5-flash-lite", FakeGemini(response)).generate(BUNDLE, "explain_v1")
    assert e.value.retryable is False and e.value.usage is not None


@pytest.mark.parametrize(
    ("error", "retryable"),
    [
        (errors.ServerError(503, {"error": {"message": "down"}}), True),
        (errors.ClientError(429, {"error": {"message": "slow down"}}), True),
        (errors.ClientError(400, {"error": {"message": "bad"}}), False),
        (httpx2.ReadTimeout("timed out"), True),
        (httpx2.RemoteProtocolError("server disconnected"), True),
    ],
)
def test_gemini_error_mapping(error: Exception, retryable: bool) -> None:
    with pytest.raises(ProviderError) as e:
        GeminiProvider("gemini-3.5-flash-lite", FakeGemini(error=error)).generate(BUNDLE, "explain_v1")
    assert e.value.retryable is retryable


def test_gemini_connection_errors_never_show_the_key() -> None:
    # httpx2 quotes a malformed key in this error, and teachers see job errors.
    error = httpx2.LocalProtocolError("Illegal header value b'FAKE\\nKEY'")
    with pytest.raises(ProviderError) as e:
        GeminiProvider("gemini-3.5-flash-lite", FakeGemini(error=error)).generate(BUNDLE, "explain_v1")
    assert "KEY" not in str(e.value)
