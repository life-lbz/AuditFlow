"""用合成内容检查模型代理的推理能力。"""

from __future__ import annotations

import asyncio
import io

from PIL import Image, ImageDraw

from packages.documents.ocr import get_ocr_backend
from packages.documents.parser import parse_bytes
from packages.gateway.base import DocumentType, ExtractionRequest
from packages.gateway.factory import get_gateway
from packages.gateway.remote import RemoteModelGateway


async def main() -> None:
    gateway = get_gateway()
    if not isinstance(gateway, RemoteModelGateway):
        raise RuntimeError("请设置远程模型网关")
    text = "发票号码：TEST-001\n金额：123.45"
    extraction = await gateway.extract_structured(
        ExtractionRequest(document_type=DocumentType.INVOICE, pages=[text], hint_schema={"amount": "amount"}),
    )
    if extraction.degraded or str(extraction.value_of("amount")) != "123.45":
        raise RuntimeError("文本抽取检查失败")
    vectors = await gateway.embed(["差旅报销", "办公用品采购"])
    if len(vectors) != 2 or not vectors[0] or len(vectors[0]) != len(vectors[1]):
        raise RuntimeError("向量接口未返回两条同维度向量")
    hits = await gateway.rerank("差旅报销", ["办公采购", "差旅报销"], top_k=1, allow_fallback=False)
    if not hits or hits[0][0] != 1:
        raise RuntimeError("制度重排路径检查失败")
    image = Image.new("RGB", (400, 100), "white")
    ImageDraw.Draw(image).text((24, 28), "TOTAL 123.45", fill="black", font_size=32)
    content = io.BytesIO()
    image.save(content, format="PNG")
    ocr = await get_ocr_backend().recognize(parse_bytes(content.getvalue(), "model-check.png"))
    if ocr.degraded or not any("123.45" in line for line in ocr.pages):
        raise RuntimeError("视觉 OCR 检查失败")
    print("文本抽取、向量检索、重排路径和视觉 OCR 检查通过")


if __name__ == "__main__":
    asyncio.run(main())
