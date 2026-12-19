"""文档解析：文件校验 → 类型识别 → 页面渲染 → OCR/版式解析。

本地实现只做「结构性解析」：
- PDF：提取文本层（多页）
- 文本：直接读取
- 图片：保留原图字节，文本交由 ocr 模块补齐

需要视觉理解的部分（倾斜、模糊、复杂版面）由 OCR / VLM 负责，
本地通过 stub OCR 以确定性方式提供等价文本，真实视觉能力接入见 ocr.py 的 RemoteVlmOcr。
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

MAX_FILE_BYTES = 20 * 1024 * 1024  # 单文件上限 20MB
MAX_PDF_PAGES = 30
MAX_RENDER_EDGE = 1600
_PDF_RENDER_LOCK = Lock()

TEXT_EXTENSIONS = {".txt", ".md", ".text", ".csv"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
PDF_EXTENSIONS = {".pdf"}
OFFICE_EXTENSIONS = {".docx", ".xlsx"}

_MIME_BY_EXT = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class DocumentParseError(Exception):
    """文档解析失败（常见失败场景）。"""


@dataclass
class ParsedDocument:
    filename: str
    mime: str
    page_count: int
    pages: list[str] = field(default_factory=list)
    page_images: list[bytes | None] = field(default_factory=list)
    has_text_layer: bool = False
    error: str | None = None

    @property
    def full_text(self) -> str:
        return "\n".join(self.pages)


def guess_mime(filename: str) -> str:
    return _MIME_BY_EXT.get(Path(filename).suffix.lower(), "application/octet-stream")


def clean_pdf_text(text: str) -> str:
    """清理 PDF 文本层中的孤立代理字符。

    真实 PDF（尤其带自定义编码字体的税务/银行票面）提取时常出现 \ud800-\udfff
    区间的孤立代理字符，这类字符无法按 UTF-8 编码，会让后续落库、hash、
    日志等环节抛 UnicodeEncodeError，因此在解析出口统一剔除。
    """
    if not text:
        return ""
    return text.encode("utf-8", "ignore").decode("utf-8")


def validate(data: bytes, filename: str) -> None:
    """文件校验：非空、体积、扩展名。"""
    if not data:
        raise DocumentParseError(f"文件为空: {filename}")
    if len(data) > MAX_FILE_BYTES:
        raise DocumentParseError(f"文件超过 {MAX_FILE_BYTES // 1024 // 1024}MB 限制: {filename}")
    suffix = Path(filename).suffix.lower()
    if suffix not in TEXT_EXTENSIONS | IMAGE_EXTENSIONS | PDF_EXTENSIONS | OFFICE_EXTENSIONS:
        raise DocumentParseError(f"不支持的文档格式: {suffix or '(无扩展名)'}")


def parse_bytes(data: bytes, filename: str) -> ParsedDocument:
    """同步解析（CPU 密集，调用方应放到线程中执行）。"""
    validate(data, filename)
    suffix = Path(filename).suffix.lower()
    mime = guess_mime(filename)

    if suffix in TEXT_EXTENSIONS:
        text = data.decode("utf-8", errors="replace")
        return ParsedDocument(
            filename=filename,
            mime=mime,
            page_count=1,
            pages=[text],
            page_images=[None],
            has_text_layer=True,
        )

    if suffix in PDF_EXTENSIONS:
        return _parse_pdf(data, filename, mime)

    if suffix in OFFICE_EXTENSIONS:
        lines = _parse_office(data, filename, suffix)
        return ParsedDocument(
            filename=filename,
            mime=mime,
            page_count=max(1, len(lines)),
            pages=lines or [""],
            page_images=[None] * max(1, len(lines)),
            has_text_layer=any(line.strip() for line in lines),
        )

    # 图片：保留字节，文本由 OCR 补齐
    return ParsedDocument(
        filename=filename,
        mime=mime,
        page_count=1,
        pages=[""],
        page_images=[data],
        has_text_layer=False,
    )


def _parse_pdf(data: bytes, filename: str, mime: str) -> ParsedDocument:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
        raise DocumentParseError("缺少 pypdf 依赖，无法解析 PDF") from exc

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - pypdf 抛出的异常类型很杂
        raise DocumentParseError(f"PDF 解析失败: {exc}") from exc

    pages: list[str] = []
    if len(reader.pages) > MAX_PDF_PAGES:
        raise DocumentParseError(f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后上传")
    for page in reader.pages:
        try:
            pages.append(clean_pdf_text(page.extract_text() or ""))
        except Exception:  # noqa: BLE001 - 单页失败不应导致整份文档失败
            pages.append("")

    images: list[bytes | None] = [None] * max(1, len(pages))
    if pages and any(not text.strip() for text in pages):
        import pypdfium2 as pdfium

        try:
            with _PDF_RENDER_LOCK, pdfium.PdfDocument(data) as pdf:
                for index, text in enumerate(pages):
                    if text.strip():
                        continue
                    with closing(pdf[index]) as page:
                        edge = max(page.get_size())
                        if edge <= 0:
                            raise DocumentParseError("PDF 页面尺寸不合法")
                        with closing(page.render(scale=min(2, MAX_RENDER_EDGE / edge))) as bitmap:
                            buffer = io.BytesIO()
                            bitmap.to_pil().convert("RGB").save(buffer, format="JPEG", quality=85)
                            images[index] = buffer.getvalue()
        except (pdfium.PdfiumError, ValueError) as exc:
            raise DocumentParseError("无法渲染扫描 PDF，请检查文件或以图片形式上传") from exc
    return ParsedDocument(
        filename=filename,
        mime=mime,
        page_count=max(1, len(pages)),
        pages=pages or [""],
        page_images=images,
        has_text_layer=any(p.strip() for p in pages),
    )


_TAG_RE = re.compile(r"<[^>]+>")
_XLSX_SHEET_RE = re.compile(r"xl/worksheets/sheet\d+\.xml$")


def _strip_tags(fragment: str) -> str:
    return html.unescape(_TAG_RE.sub("", fragment)).strip()


def _parse_office(data: bytes, filename: str, suffix: str) -> list[str]:
    """提取 docx / xlsx 的文本层（两者都是 zip 包，直接读 XML，不引入额外依赖）。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if suffix == ".docx":
                xml = archive.read("word/document.xml").decode("utf-8", "ignore")
                # 段落/换行标签先转成换行，避免整篇文字粘成一行
                xml = re.sub(r"</w:p>|<w:br\s*/>", "\n", xml)
                return [line.strip() for line in html.unescape(_TAG_RE.sub("", xml)).splitlines()]
            shared: list[str] = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared_xml = archive.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
                shared = [
                    html.unescape(_TAG_RE.sub("", item))
                    for item in re.findall(r"<si>(.*?)</si>", shared_xml, re.S)
                ]
            lines: list[str] = []
            for name in sorted(n for n in archive.namelist() if _XLSX_SHEET_RE.search(n)):
                sheet_xml = archive.read(name).decode("utf-8", "ignore")
                for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet_xml, re.S):
                    cells: list[str] = []
                    for cell in re.findall(r"<c[^>]*>.*?</c>|<c[^>]*/>", row, re.S):
                        kind = re.search(r't="([^"]+)"', cell)
                        raw = re.search(r"<v>(.*?)</v>", cell, re.S)
                        if kind and kind.group(1) == "s" and raw and raw.group(1).strip().isdigit():
                            index = int(raw.group(1).strip())
                            cells.append(shared[index] if index < len(shared) else "")
                        elif raw:
                            cells.append(html.unescape(raw.group(1)))
                        else:
                            inline = re.search(r"<is>(.*?)</is>", cell, re.S)
                            cells.append(_strip_tags(inline.group(1)) if inline else "")
                    if any(cell.strip() for cell in cells):
                        lines.append("\t".join(cells))
            return lines
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise DocumentParseError(f"{suffix} 文档解析失败: {filename}") from exc
