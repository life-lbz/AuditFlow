"""API 层冒烟测试：走真实 ASGI 应用，覆盖「创建 → 上传 → 运行 → 详情 → 审批」全链路。"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import create_app
from packages.core.db import SessionLocal, init_db
from packages.retrieval.indexer import PolicyDocument, index_policy

from .conftest import FIXTURES_DIR, find_case_spec

EMPLOYEE_HEADERS = {"X-Role": "employee", "X-User-Id": "u_1001"}
REVIEWER_HEADERS = {"X-Role": "reviewer", "X-User-Id": "reviewer_01"}
ADMIN_HEADERS = {"X-Role": "admin", "X-User-Id": "admin_01"}


@pytest.fixture(scope="module", autouse=True)
def _prepare_db():
    """API 测试使用 db.py 的全局引擎（conftest 已设为内存 SQLite）。"""
    import asyncio

    from infra.seed.policies_data import ALL_POLICIES
    from packages.gateway.factory import get_gateway

    async def _setup():
        await init_db()
        gateway = get_gateway()
        async with SessionLocal() as session:
            for policy in ALL_POLICIES:
                await index_policy(
                    session,
                    gateway,
                    PolicyDocument(
                        policy_id=policy.policy_id,
                        title=policy.title,
                        version=policy.version,
                        effective_date=policy.effective_date,
                        category=policy.category,
                        markdown=policy.markdown,
                    ),
                )
            await session.commit()

    asyncio.run(_setup())


@pytest.fixture
async def client():
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_health_and_system_info(client):
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    info = await client.get("/system/info")
    assert info.status_code == 200
    body = info.json()
    assert body["model_provider"] == "stub"
    assert "CREATED" in body["statuses"]
    assert body["policy_chunks"] > 0


@pytest.mark.asyncio
async def test_create_case_requires_permission(client):
    payload = {"employee_id": "u_1001", "category": "travel", "amount": 560.0, "description": "上海出差"}
    # reviewer 无创建权限
    denied = await client.post("/cases", json=payload, headers=REVIEWER_HEADERS)
    assert denied.status_code == 403

    ok = await client.post("/cases", json=payload, headers=EMPLOYEE_HEADERS)
    assert ok.status_code == 201
    body = ok.json()
    assert body["status"] == "CREATED"
    assert body["id"].startswith("case_")


@pytest.mark.asyncio
@pytest.mark.parametrize("auto_submit", [False, True])
async def test_invoice_amount_disagreement_blocks_erp(client, auto_submit):
    spec = find_case_spec("normal", category="meal")
    created = await client.post(
        "/cases", headers=EMPLOYEE_HEADERS,
        json={"employee_id": "u_1001", "category": "meal", "amount": 99999, "description": spec["description"]},
    )
    case_id = created.json()["id"]
    for document in spec["documents"]:
        name = document["filename"]
        content = (FIXTURES_DIR / spec["case_id"] / name).read_bytes()
        if auto_submit:
            content = content.replace(b"INV-2026-", b"INV-2027-").replace(b"2026-", b"2027-")
        uploaded = await client.post(
            f"/cases/{case_id}/documents", headers=EMPLOYEE_HEADERS,
            files={"file": (name, content, "text/plain")}, data={"declared_type": document["type"]},
        )
        assert uploaded.status_code == 201
    run = await client.post(
        f"/cases/{case_id}/run", headers=EMPLOYEE_HEADERS, json={"auto_submit": auto_submit},
    )
    assert run.status_code == 200
    if auto_submit:
        assert run.json()["erp"]["status"] == "blocked"
    else:
        approval = await client.post(
            f"/cases/{case_id}/approvals", headers=REVIEWER_HEADERS, json={"action": "approve"},
        )
        assert approval.status_code == 201
        assert approval.json()["erp"]["status"] == "blocked"


@pytest.mark.asyncio
async def test_full_flow_via_api(client):
    """主链路：创建 → 上传三份材料 → 运行 → 待审批 → 批准并提交 ERP。"""
    spec = find_case_spec("normal", category="travel")
    created = await client.post(
        "/cases",
        json={
            "employee_id": "u_1001",
            "category": spec["category"],
            "amount": float(spec["amount"]),
            "description": spec["description"],
        },
        headers=EMPLOYEE_HEADERS,
    )
    assert created.status_code == 201
    case_id = created.json()["id"]

    case_dir = FIXTURES_DIR / spec["case_id"]
    for doc in spec["documents"]:
        content = (case_dir / doc["filename"]).read_bytes()
        resp = await client.post(
            f"/cases/{case_id}/documents",
            files={"file": (doc["filename"], content, "text/plain")},
            data={"declared_type": doc["type"]},
            headers=EMPLOYEE_HEADERS,
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["document_type"] == doc["type"]

    # 详情应聚合出字段、证据与缺失材料信息
    detail = await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)
    assert detail.status_code == 200
    detail_body = detail.json()
    assert len(detail_body["documents"]) == 3
    assert detail_body["extracted_fields"]["amount"]["value"]
    assert detail_body["missing_documents"] == []

    # 运行工作流
    run = await client.post(
        f"/cases/{case_id}/run",
        json={"auto_submit": False, "mode": "single_agent_verifier"},
        headers=EMPLOYEE_HEADERS,
    )
    assert run.status_code == 200, run.text
    run_body = run.json()
    assert run_body["decision"]["decision"] == "approve"
    assert run_body["verifier_status"] == "passed"
    assert run_body["status"] == "WAITING_APPROVAL"

    # 轨迹与回放
    trace = await client.get(f"/cases/{case_id}/trace", headers=EMPLOYEE_HEADERS)
    assert trace.status_code == 200
    event_types = {e["event_type"] for e in trace.json()}
    assert {"state_transition", "document_uploaded", "policy_retrieved", "decision_made"} <= event_types

    replay = await client.get(f"/cases/{case_id}/replay", headers=EMPLOYEE_HEADERS)
    assert replay.status_code == 200
    assert replay.json()["event_count"] > 5

    # 审核员批准
    approved = await client.post(
        f"/cases/{case_id}/approvals",
        json={"action": "approve", "comment": "材料齐全，同意报销"},
        headers=REVIEWER_HEADERS,
    )
    assert approved.status_code == 201, approved.text
    assert approved.json()["action"] == "approve"

    final = await client.get(f"/cases/{case_id}", headers=REVIEWER_HEADERS)
    assert final.status_code == 200
    assert final.json()["approvals"]


@pytest.mark.asyncio
async def test_reject_flow_via_api(client):
    """驳回动作必须让案件终结且留下记录。"""
    spec = find_case_spec(["travel", "over_limit"])
    created = await client.post(
        "/cases",
        json={
            "employee_id": "u_1002",
            "category": spec["category"],
            "amount": float(spec["amount"]),
            "description": spec["description"],
        },
        headers={"X-Role": "employee", "X-User-Id": "u_1002"},
    )
    case_id = created.json()["id"]
    employee_headers = {"X-Role": "employee", "X-User-Id": "u_1002"}

    case_dir = FIXTURES_DIR / spec["case_id"]
    for doc in spec["documents"]:
        content = (case_dir / doc["filename"]).read_bytes()
        await client.post(
            f"/cases/{case_id}/documents",
            files={"file": (doc["filename"], content, "text/plain")},
            data={"declared_type": doc["type"]},
            headers=employee_headers,
        )

    run = await client.post(f"/cases/{case_id}/run", json={}, headers=employee_headers)
    assert run.status_code == 200
    assert run.json()["status"] == "WAITING_APPROVAL"

    rejected = await client.post(
        f"/cases/{case_id}/approvals",
        json={"action": "reject", "comment": "住宿超标且无特殊审批"},
        headers=REVIEWER_HEADERS,
    )
    assert rejected.status_code == 201
    assert rejected.json()["status"] == "REJECTED"


@pytest.mark.asyncio
async def test_policy_search_endpoint(client):
    resp = await client.get(
        "/policies/search",
        params={"q": "住宿 每晚 额度 上限", "category": "travel", "top_k": 3},
        headers=EMPLOYEE_HEADERS,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["hits"]
    assert all("policy_id" in h for h in body["hits"])
    assert body["citations"]


@pytest.mark.asyncio
async def test_field_revision_invalidates_old_conclusions_and_versions(client):
    """人工修订关键字段：内容版本递增、旧决策失效、旧审批不可复用。"""
    spec = find_case_spec("normal", category="travel")
    created = await client.post(
        "/cases",
        json={
            "employee_id": "u_1001",
            "category": spec["category"],
            "amount": float(spec["amount"]),
            "description": spec["description"],
        },
        headers=EMPLOYEE_HEADERS,
    )
    case_id = created.json()["id"]
    for doc in spec["documents"]:
        content = (FIXTURES_DIR / spec["case_id"] / doc["filename"]).read_bytes()
        await client.post(
            f"/cases/{case_id}/documents",
            files={"file": (doc["filename"], content, "text/plain")},
            data={"declared_type": doc["type"]},
            headers=EMPLOYEE_HEADERS,
        )
    first_run = await client.post(f"/cases/{case_id}/run", json={}, headers=EMPLOYEE_HEADERS)
    assert first_run.status_code == 200
    assert first_run.json()["status"] == "WAITING_APPROVAL"

    detail = (await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)).json()
    old_state_version = detail["state_version"]
    old_content_version = detail["content_version"]
    amount_field = detail["extracted_fields"]["amount"]
    assert amount_field["field_id"]

    revised = await client.patch(
        f"/cases/{case_id}/documents/{amount_field['document_id']}/fields/{amount_field['field_id']}",
        json={"value": "560.00", "reason_code": "field_error", "comment": "按月报销制度核对"},
        headers=REVIEWER_HEADERS,
    )
    assert revised.status_code == 200, revised.text
    revised_body = revised.json()
    assert revised_body["content_version"] == old_content_version + 1
    assert revised_body["case_status"] == "EXTRACTED"

    after = (await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)).json()
    assert after["decision"] is None
    assert after["checks"] == []
    assert after["extracted_fields"]["amount"]["source"] == "manual"
    assert len(after["field_revisions"]) == 1

    # 重新运行后，旧页面版本提交审批必须被拒绝
    second_run = await client.post(f"/cases/{case_id}/run", json={}, headers=EMPLOYEE_HEADERS)
    assert second_run.status_code == 200
    stale = await client.post(
        f"/cases/{case_id}/approvals",
        json={"action": "approve", "expected_version": old_state_version},
        headers=REVIEWER_HEADERS,
    )
    assert stale.status_code == 409

    current = (await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)).json()
    approved = await client.post(
        f"/cases/{case_id}/approvals",
        json={
            "action": "approve",
            "comment": "已核对修订后的金额",
            "expected_version": current["state_version"],
        },
        headers=REVIEWER_HEADERS,
    )
    assert approved.status_code == 201, approved.text
    approved_body = approved.json()
    assert approved_body["execution_task_id"]

    final = (await client.get(f"/cases/{case_id}", headers=REVIEWER_HEADERS)).json()
    assert final["approvals"][0]["case_version"] == current["content_version"]
    assert final["approvals"][0]["material_digest"]
    assert final["execution_task"] is not None

    duplicated = await client.post(
        f"/cases/{case_id}/approvals",
        json={"action": "approve", "comment": "重复点击"},
        headers=REVIEWER_HEADERS,
    )
    # 升级件允许财务复核再次确认，但 ERP 仍被金额校验拦截，不会重复入账
    assert duplicated.status_code == 201
    assert duplicated.json()["status"] == "ESCALATED"
    assert not (duplicated.json().get("erp") or {}).get("verified")


@pytest.mark.asyncio
async def test_multiple_supplementary_uploads_after_needs_info(client):
    """退回补件后可连续上传多份材料；材料归属新轮次，提交后才流转状态。"""
    spec = find_case_spec("normal", category="travel")
    created = await client.post(
        "/cases",
        json={
            "employee_id": "u_1001",
            "category": spec["category"],
            "amount": float(spec["amount"]),
            "description": spec["description"],
        },
        headers=EMPLOYEE_HEADERS,
    )
    case_id = created.json()["id"]
    case_dir = FIXTURES_DIR / spec["case_id"]
    invoice = spec["documents"][0]
    await client.post(
        f"/cases/{case_id}/documents",
        files={"file": (invoice["filename"], (case_dir / invoice["filename"]).read_bytes(), "text/plain")},
        data={"declared_type": invoice["type"]},
        headers=EMPLOYEE_HEADERS,
    )
    run = await client.post(f"/cases/{case_id}/run", json={}, headers=EMPLOYEE_HEADERS)
    assert run.status_code == 200
    assert run.json()["status"] == "NEEDS_INFO"

    for doc in spec["documents"][1:]:
        uploaded = await client.post(
            f"/cases/{case_id}/documents",
            files={"file": (doc["filename"], (case_dir / doc["filename"]).read_bytes(), "text/plain")},
            data={"declared_type": doc["type"]},
            headers=EMPLOYEE_HEADERS,
        )
        assert uploaded.status_code == 201, uploaded.text

    detail = (await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)).json()
    # 补件阶段只登记材料，状态保持待补材料，等员工手动提交再进入新一轮审核
    assert detail["status"] == "NEEDS_INFO"
    assert len(detail["documents"]) == 3
    assert [d["round_no"] for d in detail["documents"]] == [1, 2, 2]
    rerun = await client.post(f"/cases/{case_id}/run", json={}, headers=EMPLOYEE_HEADERS)
    assert rerun.status_code == 200
    assert rerun.json()["status"] in {"WAITING_APPROVAL", "ESCALATED"}


@pytest.mark.asyncio
async def test_pending_list_for_reviewer(client):
    resp = await client.get("/approvals/pending", headers=REVIEWER_HEADERS)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)

    denied = await client.get("/approvals/pending", headers=EMPLOYEE_HEADERS)
    assert denied.status_code == 403


@pytest.mark.asyncio
async def test_resubmission_limit_blocks_fourth_upload(client):
    """待补材料最多补充 3 次：次数用尽后上传与重新提交都应被拒绝。"""
    from packages.core.models import Case

    spec = find_case_spec("normal", category="travel")
    created = await client.post(
        "/cases",
        json={
            "employee_id": "u_1001",
            "category": spec["category"],
            "amount": float(spec["amount"]),
            "description": spec["description"],
        },
        headers=EMPLOYEE_HEADERS,
    )
    case_id = created.json()["id"]
    case_dir = FIXTURES_DIR / spec["case_id"]
    invoice = spec["documents"][0]
    await client.post(
        f"/cases/{case_id}/documents",
        files={"file": (invoice["filename"], (case_dir / invoice["filename"]).read_bytes(), "text/plain")},
        data={"declared_type": invoice["type"]},
        headers=EMPLOYEE_HEADERS,
    )
    run = await client.post(f"/cases/{case_id}/run", json={}, headers=EMPLOYEE_HEADERS)
    assert run.status_code == 200
    assert run.json()["status"] == "NEEDS_INFO"

    # 模拟已补充 3 次（首轮 1 + 补充 3 = 送审轮次 4）
    async with SessionLocal() as session:
        case = await session.get(Case, case_id)
        assert case is not None
        case.submission_round = 4
        await session.commit()

    detail = (await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)).json()
    assert detail["resubmit_count"] == 3
    assert detail["resubmit_limit"] == 3
    assert detail["can_resubmit"] is False

    blocked = await client.post(
        f"/cases/{case_id}/documents",
        files={"file": (invoice["filename"], (case_dir / invoice["filename"]).read_bytes(), "text/plain")},
        data={"declared_type": invoice["type"]},
        headers=EMPLOYEE_HEADERS,
    )
    assert blocked.status_code == 409
    assert "补充材料次数已达上限" in blocked.json()["detail"]

    blocked_retry = await client.post(f"/cases/{case_id}/retry", json={}, headers=EMPLOYEE_HEADERS)
    assert blocked_retry.status_code == 409


@pytest.mark.asyncio
async def test_business_status_grouping_and_rejection_reason(client):
    """「审核中」「处理失败」按多状态归并查询；已驳回案件需给出驳回原因。"""
    from packages.core.models import Approval, Case

    async with SessionLocal() as session:
        session.add(
            Case(
                id="case_rejected_demo",
                employee_id="u_1001",
                category="travel",
                amount=120.0,
                description="驳回原因测试",
                status="REJECTED",
                trace_id="trace_rejected_demo",
            )
        )
        session.add(
            Approval(
                id="appr_reject_demo",
                case_id="case_rejected_demo",
                reviewer_id="reviewer_01",
                action="reject",
                comment="发票缺少发票号码，无法核验",
            )
        )
        await session.commit()

    detail = (await client.get("/cases/case_rejected_demo", headers=EMPLOYEE_HEADERS)).json()
    assert any(reason.startswith("驳回原因：") for reason in detail["status_reasons"])

    failed_rows = (
        await client.get(
            "/cases", params={"status": "FAILED,ROLLED_BACK"}, headers=REVIEWER_HEADERS
        )
    ).json()
    assert all(row["status"] in {"FAILED", "ROLLED_BACK"} for row in failed_rows)

    approving = [
        "CREATED",
        "INGESTED",
        "EXTRACTED",
        "EVIDENCE_READY",
        "VALIDATED",
        "DECIDED",
        "VERIFIED",
        "WAITING_APPROVAL",
        "EXECUTING",
        "ESCALATED",
    ]
    approving_rows = (
        await client.get(
            "/cases", params={"status": ",".join(approving)}, headers=REVIEWER_HEADERS
        )
    ).json()
    assert all(row["status"] in set(approving) for row in approving_rows)


@pytest.mark.asyncio
async def test_employee_cannot_view_others_case(client):
    created = await client.post(
        "/cases",
        json={"employee_id": "u_2001", "category": "meal", "amount": 260.0, "description": "工作餐"},
        headers={"X-Role": "employee", "X-User-Id": "u_2001"},
    )
    case_id = created.json()["id"]

    denied = await client.get(f"/cases/{case_id}", headers=EMPLOYEE_HEADERS)
    assert denied.status_code == 403

    allowed = await client.get(f"/cases/{case_id}", headers={"X-Role": "employee", "X-User-Id": "u_2001"})
    assert allowed.status_code == 200
