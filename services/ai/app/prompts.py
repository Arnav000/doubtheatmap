"""Versioned prompts, read from `services/ai/prompts/`, shipped with the service.

A prompt version is a file name (`explain_v1`). Files are immutable once used;
tests/test_prompts.py pins their hashes so CI catches an edit.
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"  # services/ai/prompts
DEFAULT_PROMPT_VERSION = "explain_v1"

# Settings that change the output, pinned per prompt version so they're part
# of what the version means (and of the cache key). Changing one means a new
# version. Claude rejects `temperature` on current models, so only Gemini uses it.
GENERATION_PARAMS: dict[str, dict[str, str | int | float]] = {
    "explain_v1": {"max_tokens": 16000, "claude_effort": "medium", "temperature": 0.2},
}
# The offline eval's LLM judge (Phase 5). Not a generation prompt, so the
# worker never accepts it as a job's prompt version.
JUDGE_PARAMS: dict[str, dict[str, str | int | float]] = {
    "judge_v1": {"max_tokens": 16000, "claude_effort": "medium", "temperature": 0.0},
}
MODEL_PARAMS = GENERATION_PARAMS | JUDGE_PARAMS

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


@dataclass(frozen=True)
class Prompt:
    version: str
    system: str
    user_template: str

    def render_user(self, values: dict[str, str]) -> str:
        """Fills `{{name}}` placeholders. Unknown or missing names are an error,
        so a typo in a prompt file can't silently ship."""
        names = set(_PLACEHOLDER.findall(self.user_template))
        if names != set(values):
            raise KeyError(f"placeholders {sorted(names)} != values {sorted(values)}")
        # One pass with a function, so text inside a value is never re-scanned
        # for placeholders (slide text could contain "{{...}}").
        return _PLACEHOLDER.sub(lambda m: values[m.group(1)], self.user_template)


@cache
def load_prompt(version: str) -> Prompt:
    if version not in MODEL_PARAMS:
        raise KeyError(f"unknown prompt version {version!r}")
    raw = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")
    _, _, rest = raw.partition("\n## System\n")
    system, _, user = rest.partition("\n## User\n")
    if not system.strip() or not user.strip():
        raise ValueError(f"{version}.md needs '## System' and '## User' sections")
    return Prompt(version=version, system=system.strip(), user_template=user.strip() + "\n")


def defuse(tag: str, value: str) -> str:
    """Breaks any closing `</tag>` inside slide material, so the material can't
    end its data block early and smuggle in text that looks like instructions."""
    return re.sub(rf"</\s*{tag}\s*>", f"</ {tag}>", value, flags=re.IGNORECASE)


def as_data(tag: str, value: str) -> str:
    """Wraps slide material in a tag the system prompt says is data."""
    return f"<{tag}>\n{defuse(tag, value)}\n</{tag}>"
