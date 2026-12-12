import re

import pymupdf

# Enough for any real slide; stops a text-dense page from bloating prompts later.
MAX_CHARS_PER_SLIDE = 8000


def clean(text: str) -> str:
    """Collapse runs of spaces/tabs, drop blank lines, trim, cap length."""
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)[:MAX_CHARS_PER_SLIDE]


def extract_page_texts(pdf_bytes: bytes) -> list[str]:
    """Text of each PDF page, in page order. Deterministic for the same file,
    which the later evaluation relies on."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        return [clean(page.get_text("text")) for page in doc]
