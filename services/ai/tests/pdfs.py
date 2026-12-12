import pymupdf


def make_pdf(pages: list[str]) -> bytes:
    """A PDF with one page per string ('' gives a blank page)."""
    with pymupdf.open() as doc:
        for body in pages:
            page = doc.new_page()
            if body:
                page.insert_text((72, 72), body)
        return doc.tobytes()
