"""组织关系、登录与多级审批测试。"""

from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import create_app
from packages.approval.routing import resolve_steps
from packages.core.auth import create_token
from packages.core.config import get_settings
from packages.core.db import SessionLocal, init_db
from packages.core.models import Case, Department, User
from packages.core.password import hash_password, verify_password

MANAGER_HEADERS = {"X-Role": "manager", "X-User-Id": "mgr_rd"}
REVIEWER_HEADERS = {"X-Role": "reviewer", "X-User-Id": "finance_01"}
ADMIN_HEADERS = {"X-Role": "admin", "X-User-Id": "admin_01"}
EMPLOYEE_HEADERS = {"X-Role": "employee", "X-User-Id": "emp_rd"}


@pytest.fixture(scope="module", autouse=True)
def _prepare_db():
    async def _setup():
        await init_db()
        async with SessionLocal() as session:
            session.add_all(
                [
                    Department(id="dept_rd", name="研发部", manager_id="mgr_rd"),
                    Department(id="dept_fin", name="财务部"),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    User(
                        id="emp_rd",
                        username="emp_rd",
                        display_name="张伟",
                        role="employee",
                        department_id="dept_rd",
                        manager_id="mgr_rd",
                        password_hash=hash_password("demo1234"),
                    ),
                    User(
                        id="mgr_rd",
                        username="mgr_rd",
                        display_name="刘建国",
                        role="manager",
                        department_id="dept_rd",
                    ),
                    User(
                        id="finance_01",
                        username="finance_01",
                        display_name="王敏",
                        role="reviewer",
                        department_id="dept_fin",
                        password_hash=hash_password("demo1234"),
                    ),
                    User(
                        id="disabled_01",
                        username="disabled_01",
                        display_name="离职员工",
                        role="employee",
                        department_id="dept_rd",
                        active=0,
                        password_hash=hash_password("demo1234"),
                    ),
                ]
            )
            await session.commit()

    asyncio.run(_setup())


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _make_waiting_case(case_id: str, *, amount: float, employee_id: str = "emp_rd") -> str:
    async with SessionLocal() as session:
        session.add(
            Case(
                id=case_id,
                employee_id=employee_id,
                department_id="dept_rd",
                category="travel",
                amount=amount,
                description="多级审批测试",
                status="WAITING_APPROVAL",
                risk_level="medium",
                trace_id=f"trace_{case_id}",
            )
        )
        await session.commit()
    return case_id


def test_password_hash_roundtrip():
    stored = hash_password("demo1234", iterations=1000)
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("demo1234", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("demo1234", "bad-format")


@pytest.mark.asyncio
async def test_login_and_me(client):
    resp = await client.post("/auth/login", json={"username": "emp_rd", "password": "demo1234"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["role"] == "employee"
    assert body["department_name"] == "研发部"
    token = body["access_token"]

    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["id"] == "emp_rd"

    bad = await client.post("/auth/login", json={"username": "emp_rd", "password": "nope"})
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_disabled_account_rejected_in_token_mode(client, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "token")
    monkeypatch.setenv("AUTH_SECRET", "unit-test-secret")
    get_settings.cache_clear()
    try:
        token = create_token("disabled_01", "employee")
        resp = await client.get("/cases", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_routing_by_amount_and_org():
    async with SessionLocal() as session:
        low = Case(id="route_low", employee_id="emp_rd", category="meal", amount=500.0)
        mid = Case(id="route_mid", employee_id="emp_rd", category="meal", amount=2000.0)
        high = Case(id="route_high", employee_id="emp_rd", category="meal", amount=8000.0)
        legacy = Case(id="route_legacy", employee_id="unknown_user", category="meal", amount=8000.0)
        for case in (low, mid, high, legacy):
            session.add(case)
        await session.flush()

        assert [s.required_role for s in await resolve_steps(session, low)] == [
            "manager",
            "reviewer",
        ]
        assert [s.required_role for s in await resolve_steps(session, mid)] == [
            "manager",
            "reviewer",
        ]
        assert [s.required_role for s in await resolve_steps(session, high)] == [
            "manager",
            "reviewer",
        ]
        assert [s.required_role for s in await resolve_steps(session, legacy)] == ["reviewer"]
        await session.rollback()


@pytest.mark.asyncio
async def test_multi_step_approval_flow(client):
    case_id = await _make_waiting_case("case_multi_step", amount=2000.0)

    steps = await client.get(f"/cases/{case_id}/approval-steps", headers=MANAGER_HEADERS)
    assert steps.status_code == 200, steps.text
    body = steps.json()
    assert [s["required_role"] for s in body["steps"]] == ["manager", "reviewer"]
    assert body["current_step_no"] == 1
    assert body["can_act"] is True

    # 财务不能越过主管节点
    denied = await client.post(
        f"/cases/{case_id}/approvals",
        headers=REVIEWER_HEADERS,
        json={"action": "approve", "comment": "越级审批"},
    )
    assert denied.status_code == 403

    first = await client.post(
        f"/cases/{case_id}/approvals",
        headers=MANAGER_HEADERS,
        json={"action": "approve", "comment": "主管同意"},
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["status"] == "WAITING_APPROVAL"
    assert first_body["next_step"]["required_role"] == "reviewer"
    assert "erp" not in first_body

    final = await client.post(
        f"/cases/{case_id}/approvals",
        headers=REVIEWER_HEADERS,
        json={"action": "approve", "comment": "财务复核通过"},
    )
    assert final.status_code == 201, final.text
    assert final.json()["status"] != "WAITING_APPROVAL"

    detail = await client.get(f"/cases/{case_id}", headers=REVIEWER_HEADERS)
    assert detail.status_code == 200
    approvals = detail.json()["approval_steps"]
    assert [s["status"] for s in approvals[:2]] == ["approved", "approved"]
    assert approvals[0]["approver_id"] == "mgr_rd"


@pytest.mark.asyncio
async def test_self_approval_forbidden(client):
    case_id = await _make_waiting_case("case_self", amount=100.0, employee_id="finance_01")
    resp = await client.post(
        f"/cases/{case_id}/approvals",
        headers=REVIEWER_HEADERS,
        json={"action": "approve", "comment": "自己批自己"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_reviewer_queue_only_shows_own_nodes(client):
    mid_case = await _make_waiting_case("case_queue_mid", amount=2000.0)
    low_case = await _make_waiting_case("case_queue_low", amount=300.0)

    manager_queue = await client.get("/approvals/pending", headers=MANAGER_HEADERS)
    assert manager_queue.status_code == 200
    manager_ids = {item["id"] for item in manager_queue.json()}
    assert {mid_case, low_case} <= manager_ids

    # 主管未处理时，财务队列不应出现该案件
    reviewer_queue = await client.get("/approvals/pending", headers=REVIEWER_HEADERS)
    assert reviewer_queue.status_code == 200
    reviewer_ids = {item["id"] for item in reviewer_queue.json()}
    assert mid_case not in reviewer_ids
    assert low_case not in reviewer_ids

    await client.post(
        f"/cases/{mid_case}/approvals",
        headers=MANAGER_HEADERS,
        json={"action": "approve", "comment": "主管同意"},
    )
    reviewer_queue = await client.get("/approvals/pending", headers=REVIEWER_HEADERS)
    reviewer_ids = {item["id"] for item in reviewer_queue.json()}
    assert mid_case in reviewer_ids
    # 小额单据只有主管一级，不会进入财务队列
    assert low_case not in reviewer_ids


@pytest.mark.asyncio
async def test_admin_can_override_pending_step(client):
    case_id = await _make_waiting_case("case_admin_override", amount=8000.0)
    resp = await client.post(
        f"/cases/{case_id}/approvals",
        headers=ADMIN_HEADERS,
        json={"action": "approve", "comment": "管理员兜底"},
    )
    assert resp.status_code == 201, resp.text
    # 管理员兜底只消耗当前节点，后续节点仍需按角色处理
    assert resp.json()["status"] == "WAITING_APPROVAL"
    assert resp.json()["next_step"]["required_role"] in {"reviewer", "admin"}
