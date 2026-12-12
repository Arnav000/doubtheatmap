from app.text_extraction import MAX_CHARS_PER_SLIDE, clean, extract_page_texts
from tests.pdfs import make_pdf


def test_extracts_each_page_in_order() -> None:
    pdf = make_pdf(["Entropy always increases", "", "Second law\nof thermodynamics"])
    assert extract_page_texts(pdf) == [
        "Entropy always increases",
        "",
        "Second law\nof thermodynamics",
    ]


def test_is_deterministic() -> None:
    pdf = make_pdf(["Carnot cycle", "Heat engines"])
    assert extract_page_texts(pdf) == extract_page_texts(pdf)


def test_clean_collapses_whitespace_and_blank_lines() -> None:
    assert clean("  a \t  b  \n\n\n  c  d  \n") == "a b\nc d"


def test_clean_caps_length() -> None:
    assert len(clean("x" * (MAX_CHARS_PER_SLIDE + 500))) == MAX_CHARS_PER_SLIDE
