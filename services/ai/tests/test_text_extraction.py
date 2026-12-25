from app.text_extraction import MAX_CHARS_PER_SLIDE, clean


def test_clean_collapses_whitespace_and_blank_lines() -> None:
    assert clean("  a \t  b  \n\n\n  c  d  \n") == "a b\nc d"


def test_clean_caps_length() -> None:
    assert len(clean("x" * (MAX_CHARS_PER_SLIDE + 500))) == MAX_CHARS_PER_SLIDE
