"""字段抽取。

抽取由 ModelGateway 完成；本模块负责：
1. 组装抽取请求（页面文本 + 文档类型 + 提示 schema）
2. 调用网关
3. 落库 ExtractedField（含 confidence / page_no / bbox）
4. 汇总案件级字段视图与最低置信度
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..gateway.base import (
    DocumentType,
    ExtractionField,
    ExtractionRequest,
    ExtractionResult,
    ModelGateway,
)
from ..core.money import normalize_amount
from ..core.models import Document, ExtractedField, ExtractedField as _EF  # noqa: F401
from ..core.tracing import EVENT_DOCUMENT_EXTRACTED, emit_trace, new_id
from .schema import EXTRACTION_HINTS, FIELD_LABELS, REQUIRED_FIELDS
from .parser import ParsedDocument


@dataclass
class CaseFields:
    """案件级字段汇总视图。"""

    values: dict[str, Any] = field(default_factory=dict)
    confidences: dict[str, float] = field(default_factory=dict)
    by_document: dict[str, dict[str, Any]] = field(default_factory=dict)
    low_confidence_documents: list[str] = field(default_factory=list)

    @property
    def min_confidence(self) -> float:
        return min(self.confidences.values()) if self.confidences else 1.0

    def as_prompt_view(self) -> dict[str, dict[str, Any]]:
        return {
            name: {"value": self.values[name], "confidence": self.confidences.get(name, 0.0)}
            for name in self.values
        }


async def extract_document(
    session: AsyncSession,
    gateway: ModelGateway,
    *,
    case_id: str,
    document: Document,
    parsed: ParsedDocument,
    trace_id: str | None = None,
    persist: bool = True,
) -> ExtractionResult:
    """对单个文档执行结构化抽取并落库。"""
    doc_type = _doc_type(document.type)
    hint_fields = tuple(dict.fromkeys((*REQUIRED_FIELDS.get(doc_type, ()), *EXTRACTION_HINTS.get(doc_type, ()))))
    # 提示里带上中文字段说明，模型对「金额 / 发票号」这类标签的识别更稳定
    hint = {f: FIELD_LABELS.get(f, f) for f in hint_fields}
    request = ExtractionRequest(
        document_type=_doc_type(document.type),
        pages=parsed.pages,
        image_keys=None,
        hint_schema=hint,
    )
    result = await gateway.extract_structured(request)
    backfilled = _backfill_required(doc_type, parsed.pages, result.fields)
    result.fields.update(backfilled)
    alignment = _align_invoice_total(doc_type, parsed.pages, result.fields)

    if persist:
        for name, ef in result.fields.items():
            if ef.value is None or (isinstance(ef.value, str) and not ef.value.strip()):
                # 模型偶尔返回空字符串占位，落库会污染案件字段视图
                continue
            raw = _stringify(ef.value)
            session.add(
                ExtractedField(
                    id=new_id("fld"),
                    document_id=document.id,
                    field_name=name,
                    value=raw,
                    confidence=float(ef.confidence),
                    page_no=ef.page_no,
                    bbox=ef.bbox,
                    raw_text=raw,
                    normalized_value=normalize_field_value(name, ef.value),
                    source="rule" if (name in backfilled or (alignment and name == "amount")) else "model",
                )
            )

    await emit_trace(
        session,
        case_id=case_id,
        trace_id=trace_id,
        event_type=EVENT_DOCUMENT_EXTRACTED,
        actor="document_service",
        payload={
            "document_id": document.id,
            "document_type": document.type,
            "fields": {k: {"value": v.value, "confidence": v.confidence} for k, v in result.fields.items()},
            "backfilled": sorted(backfilled),
            "amount_alignment": alignment,
            "degraded": result.degraded,
            "error": result.error,
        },
        model_record=result.call,
    )
    return result


# 模型漏抽必需字段时的确定性兜底：按票面固定标签取值（只补缺失字段，不覆盖模型结果）
_LABEL_PATTERNS: dict[str, tuple[str, ...]] = {
    "invoice_no": ("发票号码", "发票号"),
    "amount": ("价税合计", "金额"),
    "date": ("开票日期", "日期"),
    "vendor": ("销售方", "供应商"),
    "merchant": ("商户", "商家"),
    "transaction_time": ("交易时间",),
    "counterparty": ("对方户名",),
    "transaction_no": ("交易单号",),
    "approver": ("审批人",),
    "approval_result": ("审批结果",),
}


def _backfill_required(
    doc_type, pages: list[str], fields: dict[str, ExtractionField]
) -> dict[str, ExtractionField]:
    """必需字段缺失时按票面标签兜底抽取，返回新增字段（不覆盖模型已抽取的值）。"""
    missing = [f for f in REQUIRED_FIELDS.get(doc_type, ()) if f not in fields]
    if not missing or not pages:
        return {}
    text = "\n".join(pages)
    found: dict[str, ExtractionField] = {}
    for name in missing:
        for label in _LABEL_PATTERNS.get(name, ()):
            match = re.search(rf"{label}\s*[:：]\s*([^\n]+)", text)
            if not match:
                continue
            value = match.group(1).strip()
            if value:
                found[name] = ExtractionField(value=value, confidence=0.8, page_no=1, source="rule")
                break
    return found


_INVOICE_TOTAL_RE = re.compile(
    r"(?:价税合计|合计金额|小写)\s*[:：]?\s*(?:¥|￥|RMB)?\s*([0-9][0-9,]*\.?[0-9]{0,2})"
)


def _to_number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").replace("¥", "").replace("￥", "").strip())
    except (TypeError, ValueError):
        return None


def _align_invoice_total(
    doc_type, pages: list[str], fields: dict[str, ExtractionField]
) -> dict[str, Any] | None:
    """统一报销口径：发票金额一律取票面「价税合计」（含税总额）。

    模型常把不含税的「金额」当成报销金额，同一张票在不同轮次会得出不同结论；
    这里以票面价税合计为准覆盖，并把覆盖前后的值写入 Trace 便于审计。
    """
    if doc_type != DocumentType.INVOICE or not pages:
        return None
    match = _INVOICE_TOTAL_RE.search("\n".join(pages))
    if not match:
        return None
    total = _to_number(match.group(1))
    if total is None or total <= 0:
        return None
    prior = fields.get("amount")
    current = _to_number(prior.value) if prior is not None else None
    if current is not None and abs(current - total) < 0.01:
        return None
    fields["amount"] = ExtractionField(
        value=total,
        confidence=0.9,
        page_no=prior.page_no if prior is not None else 1,
        bbox=prior.bbox if prior is not None else None,
        source="rule",
    )
    return {"from": current, "to": total}


async def load_case_fields(session: AsyncSession, case_id: str) -> CaseFields:
    """汇总案件下所有文档的抽取字段。

    同一字段在多个文档出现时（如发票金额与流水金额），以第一个出现的值为准，
    并记录每个文档各自的字段集，供规则引擎做交叉比对。

    Document.extracted_fields 已通过 selectin 懒加载配置随主查询一并拉取，
    此处无需额外 per-doc 查询（原实现有 N+1）。
    """
    docs = (
        await session.execute(select(Document).where(Document.case_id == case_id))
    ).scalars().all()

    cf = CaseFields()
    for doc in docs:
        per_doc: dict[str, Any] = {}
        for row in doc.extracted_fields:
            raw_value = row.normalized_value or row.value
            per_doc[row.field_name] = _parse_value(raw_value)
            cf.confidences.setdefault(row.field_name, row.confidence)
            if row.field_name not in cf.values:
                cf.values[row.field_name] = _parse_value(raw_value)
        cf.by_document[doc.id] = per_doc
        if per_doc and min(
            (r.confidence for r in doc.extracted_fields), default=1.0
        ) < 0.7:
            cf.low_confidence_documents.append(doc.id)
    return cf


def _doc_type(raw: str):
    from ..gateway.base import DocumentType

    try:
        return DocumentType(raw)
    except ValueError:
        return DocumentType.UNKNOWN


def _stringify(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


_AMOUNT_FIELDS = {"amount", "total_amount", "tax_amount"}


def normalize_field_value(name: str, value: Any) -> str:
    """把字段值规范化为可持久化、可比较的字符串（金额按分四舍五入）。"""
    if name in _AMOUNT_FIELDS:
        normalized = normalize_amount(value)
        if normalized is not None:
            return normalized
    return _stringify(value)


def _parse_value(raw: str) -> Any:
    """把库中字符串还原为数字/字符串（金额与日期需要按类型参与规则计算）。"""
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        if text.replace(".", "", 1).replace("-", "", 1).isdigit() and "." in text:
            return float(text)
        if text.isdigit():
            return int(text)
    except (ValueError, AttributeError):
        pass
    return text
