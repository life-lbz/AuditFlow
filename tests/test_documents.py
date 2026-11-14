from io import BytesIO

from PIL import Image

from packages.documents.parser import parse_bytes


def test_scanned_pdf_renders_each_page_for_ocr():
    document = BytesIO()
    first = Image.new("RGB", (500, 600), "white")
    second = Image.new("RGB", (400, 400), "black")
    first.save(document, format="PDF", save_all=True, append_images=[second])

    parsed = parse_bytes(document.getvalue(), "scan.pdf")

    assert parsed.page_count == 2
    assert parsed.pages == ["", ""]
    for page in parsed.page_images:
        assert page is not None
        with Image.open(BytesIO(page)) as rendered:
            assert rendered.format == "JPEG"
            assert max(rendered.size) <= 1600
