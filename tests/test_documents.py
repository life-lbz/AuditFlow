from io import BytesIO

from PIL import Image

from packages.documents.extractor import _align_invoice_total, _backfill_required
from packages.documents.parser import clean_pdf_text, parse_bytes
from packages.gateway.base import DocumentType, ExtractionField, ExtractionRequest
from packages.gateway.stub import StubModelGateway

INVOICE_TEXT = (
    "增值税电子普通发票\n"
    "发票号码: INV-2026-000001\n"
    "开票日期: 2026-10-11\n"
    "销售方: 华住酒店\n"
    "金额: 433.02\n"
    "税额: 25.98\n"
    "价税合计: 459.00\n"
)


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


def test_backfill_required_prefers_labels_for_missing_fields():
    """模型漏抽发票号时，按票面「发票号码」标签兜底，且不覆盖模型已抽取的字段。"""
    pages = ["增值税电子普通发票\n发票号码: INV-2026-872246\n金额: 459.00"]
    model_fields = {"amount": ExtractionField(value="459.00", confidence=1.0)}

    filled = _backfill_required(DocumentType.INVOICE, pages, model_fields)

    assert filled["invoice_no"].value == "INV-2026-872246"
    assert filled["invoice_no"].confidence == 0.8
    assert "amount" not in filled


async def test_stub_extracts_tax_inclusive_total_as_amount():
    """stub 抽取统一取价税合计，而不是票面不含税金额。"""
    result = await StubModelGateway().extract_structured(
        ExtractionRequest(document_type=DocumentType.INVOICE, pages=[INVOICE_TEXT])
    )
    assert result.fields["amount"].value == 459.0


def test_align_invoice_total_overrides_net_amount():
    """模型给出不含税金额时，按票面价税合计覆盖并记录覆盖前后值。"""
    fields = {"amount": ExtractionField(value="433.02", confidence=1.0)}
    alignment = _align_invoice_total(DocumentType.INVOICE, [INVOICE_TEXT], fields)

    assert fields["amount"].value == 459.0
    assert fields["amount"].source == "rule"
    assert alignment == {"from": 433.02, "to": 459.0}


def test_align_invoice_total_skips_non_invoice_documents():
    fields = {"amount": ExtractionField(value="433.02", confidence=1.0)}
    assert _align_invoice_total(DocumentType.BANK_STATEMENT, [INVOICE_TEXT], fields) is None
    assert fields["amount"].value == "433.02"


def test_clean_pdf_text_drops_lone_surrogates():
    """真实 PDF 文本层偶现孤立代理字符，必须在解析出口剔除，否则下游无法 UTF-8 编码。"""
    raw = "电子发票（普通发票）\udc80\udc81 价税合计 360.00"

    cleaned = clean_pdf_text(raw)

    assert cleaned == "电子发票（普通发票） 价税合计 360.00"
    cleaned.encode("utf-8")  # 不应抛 UnicodeEncodeError

