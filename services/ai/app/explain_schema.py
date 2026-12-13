"""The model's output contract, validated with Pydantic.

`OUTPUT_JSON_SCHEMA` is the loose shape sent to the provider's structured-output
mode (types and required keys only, which every provider accepts). The strict
rules a JSON schema can't express well (word limit, distinct options, exactly
two questions) are enforced here, after the call.
"""

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MAX_EXPLANATION_WORDS = 120
QUIZ_ITEMS = 2
OPTIONS = 4

_WORD = re.compile(r"\S+")


def word_count(text: str) -> int:
    """Words are runs of non-space characters: "P(A|B)" and "don't" are one word each."""
    return len(_WORD.findall(text))


NonEmpty = Annotated[str, Field(min_length=1)]


class QuizOut(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: NonEmpty
    options: list[NonEmpty]
    answer_index: int = Field(ge=0, le=OPTIONS - 1)
    rationale: NonEmpty

    @field_validator("options")
    @classmethod
    def four_distinct_options(cls, options: list[str]) -> list[str]:
        if len(options) != OPTIONS:
            raise ValueError(f"needs exactly {OPTIONS} options, got {len(options)}")
        normalised = {" ".join(o.split()).casefold() for o in options}
        if len(normalised) != OPTIONS:
            raise ValueError("options must all be different")
        return options


class ExplanationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    region_summary: NonEmpty
    likely_confusion: NonEmpty
    explanation: NonEmpty
    quiz: list[QuizOut]
    confidence: Literal["high", "medium", "low"]
    needs_teacher_attention: bool

    @field_validator("explanation")
    @classmethod
    def at_most_120_words(cls, text: str) -> str:
        n = word_count(text)
        if n > MAX_EXPLANATION_WORDS:
            raise ValueError(f"explanation has {n} words; the limit is {MAX_EXPLANATION_WORDS}")
        return text

    @field_validator("quiz")
    @classmethod
    def exactly_two(cls, quiz: list[QuizOut]) -> list[QuizOut]:
        if len(quiz) != QUIZ_ITEMS:
            raise ValueError(f"needs exactly {QUIZ_ITEMS} quiz items, got {len(quiz)}")
        return quiz


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


OUTPUT_JSON_SCHEMA: dict[str, Any] = _obj(
    {
        "region_summary": {"type": "string"},
        "likely_confusion": {"type": "string"},
        "explanation": {"type": "string"},
        "quiz": {
            "type": "array",
            "items": _obj(
                {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "answer_index": {"type": "integer"},
                    "rationale": {"type": "string"},
                }
            ),
        },
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "needs_teacher_attention": {"type": "boolean"},
    }
)


class OutputInvalid(Exception):
    """The model's output isn't valid JSON or breaks a rule. The message is
    written for the model, because it's sent back in the repair attempt."""


def parse_output(raw: str) -> ExplanationOut:
    text = raw.strip()
    # Tolerate a ```json fence even though structured output shouldn't add one.
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise OutputInvalid(f"The output is not valid JSON ({e.msg} at position {e.pos}).") from None
    try:
        return ExplanationOut.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'output'}: {err['msg']}" for err in e.errors()
        )
        raise OutputInvalid(f"The output broke these rules: {problems}.") from None
