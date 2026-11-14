"""通过本地 HTTP API 验证报销、补件检查、人工审批和模拟 ERP。"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import httpx

from packages.core.config import get_settings


def main() -> None:
    root = get_settings().fixtures_dir
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    spec = next(
        item for item in manifest["cases"]
        if item["category"] == "travel" and "normal" in item["tags"]
    )
    employee = {"X-Role": "employee", "X-User-Id": "u_1002"}
    reviewer = {"X-Role": "reviewer", "X-User-Id": "reviewer_demo"}
    # 每次冒烟测试使用不同的发票号和票面日期，避免命中历史查重。
    proof_date = date(2020, 1, 1) + timedelta(days=uuid4().int % 3_650)
    ticket = uuid4().hex[:12]
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=180) as client:
        ready = client.get("/health/ready").raise_for_status().json()
        if ready["status"] != "ready":
            raise RuntimeError(f"本地依赖未就绪：{ready}")
        case = client.post("/cases", headers=employee, json={
            "employee_id": employee["X-User-Id"],
            "amount": spec["amount"],
            "category": spec["category"],
            "description": "本地端到端验证",
        }).raise_for_status().json()
        path = f"/cases/{case['id']}"
        for document in spec["documents"]:
            name = document["filename"]
            file = root / spec["case_id"] / Path(name).name
            content = file.read_text(encoding="utf-8")
            if document["type"] == "invoice":
                content = re.sub(r"(发票号码:\s*)[^\n]+", rf"\g<1>SMOKE-{ticket}", content)
            content = re.sub(r"\d{4}-\d{2}-\d{2}", proof_date.isoformat(), content)
            client.post(
                f"{path}/documents", headers=employee,
                files={"file": (name, content.encode("utf-8"), "text/plain")},
                data={"declared_type": document["type"]},
            ).raise_for_status()
        execution = client.post(f"{path}/run", headers=employee).raise_for_status().json()
        if execution["status"] != "WAITING_APPROVAL":
            raise RuntimeError(f"报销未进入待审核：{execution}")
        approval = client.post(
            f"{path}/approvals", headers=reviewer, json={"action": "approve"},
        ).raise_for_status().json()
        if approval["status"] != "COMPLETED" or not (approval.get("erp") or {}).get("verified"):
            raise RuntimeError(f"模拟 ERP 入账未确认：{approval}")
        print(f"报销 {case['id']} 已通过审批并完成模拟 ERP 入账")


if __name__ == "__main__":
    main()
