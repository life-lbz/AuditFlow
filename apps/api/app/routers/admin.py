"""管理员接口：成员与部门配置（仅 admin 可访问）。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.db import get_session
from packages.core.models import Department, User
from packages.core.permissions import Role
from packages.core.tracing import new_id

from ..deps import RequestIdentity, get_identity

logger = logging.getLogger("auditflow.admin")

router = APIRouter(prefix="/admin", tags=["admin"])

_ASSIGNABLE_ROLES = {
    Role.EMPLOYEE.value,
    Role.MANAGER.value,
    Role.REVIEWER.value,
    Role.EXEC.value,
    Role.CHAIRMAN.value,
    Role.ADMIN.value,
}
_ASSIGNABLE_LEVELS = {"employee", "manager", "director", "vp"}
_ASSIGNABLE_CITY_TIERS = {"tier1", "other"}


def _require_admin(identity: RequestIdentity) -> None:
    if identity.role != Role.ADMIN:
        raise HTTPException(status_code=403, detail="仅管理员可访问成员与部门配置")


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    role: str | None = None
    department_id: str | None = None
    manager_id: str | None = None
    active: bool | None = None
    # 职级与城市档位：住宿、差旅分档校验使用
    level: str | None = None
    city_tier: str | None = None


class DepartmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    parent_id: str | None = None
    manager_id: str | None = None


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    parent_id: str | None = None
    manager_id: str | None = None
    active: bool | None = None


@router.get("/users")
async def list_users(
    identity: RequestIdentity = Depends(get_identity),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_admin(identity)
    users = (await session.execute(select(User).order_by(User.id))).scalars().all()
    departments = {
        row.id: row.name for row in (await session.execute(select(Department))).scalars().all()
    }
    names = {user.id: user.display_name or user.username for user in users}
    return {
        "users": [
            {
                "id": user.id,
                "username": user.username,
                "display_name": user.display_name or user.username,
                "email": user.email,
                "role": user.role,
                "department_id": user.department_id,
                "department_name": departments.get(user.department_id or "", ""),
                "manager_id": user.manager_id,
                "manager_name": names.get(user.manager_id or "", ""),
                "level": user.level,
                "city_tier": user.city_tier,
                "active": user.active,
            }
            for user in users
        ],
        "departments": [
            {
                "id": department.id,
                "name": department.name,
                "parent_id": department.parent_id,
                "manager_id": department.manager_id,
                "manager_name": names.get(department.manager_id or "", ""),
                "active": department.active,
            }
            for department in (
                await session.execute(select(Department).order_by(Department.name))
            ).scalars().all()
        ],
    }


@router.patch("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: UserUpdate,
    identity: RequestIdentity = Depends(get_identity),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """调整成员角色 / 部门 / 主管 / 启用状态。"""
    _require_admin(identity)
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="成员不存在")

    fields = payload.model_fields_set
    changes: dict[str, Any] = {}
    if "role" in fields and payload.role is not None:
        if payload.role not in _ASSIGNABLE_ROLES:
            raise HTTPException(status_code=400, detail=f"非法角色: {payload.role}")
        if user.id == identity.user_id and payload.role != Role.ADMIN.value:
            raise HTTPException(status_code=409, detail="不能取消自己的管理员权限")
        changes["role"] = payload.role
        user.role = payload.role
    if "department_id" in fields:
        if payload.department_id and await session.get(Department, payload.department_id) is None:
            raise HTTPException(status_code=400, detail="部门不存在")
        changes["department_id"] = payload.department_id
        user.department_id = payload.department_id
    if "manager_id" in fields:
        if payload.manager_id:
            manager = await session.get(User, payload.manager_id)
            if manager is None:
                raise HTTPException(status_code=400, detail="主管不存在")
            if manager.id == user.id:
                raise HTTPException(status_code=400, detail="主管不能是自己")
        changes["manager_id"] = payload.manager_id
        user.manager_id = payload.manager_id
    if "active" in fields and payload.active is not None:
        if user.id == identity.user_id and not payload.active:
            raise HTTPException(status_code=409, detail="不能停用当前登录账号")
        changes["active"] = int(payload.active)
        user.active = int(payload.active)
    if "level" in fields and payload.level is not None:
        if payload.level not in _ASSIGNABLE_LEVELS:
            raise HTTPException(status_code=400, detail=f"非法职级: {payload.level}")
        changes["level"] = payload.level
        user.level = payload.level
    if "city_tier" in fields and payload.city_tier is not None:
        if payload.city_tier not in _ASSIGNABLE_CITY_TIERS:
            raise HTTPException(status_code=400, detail=f"非法城市档位: {payload.city_tier}")
        changes["city_tier"] = payload.city_tier
        user.city_tier = payload.city_tier
    if "display_name" in fields and payload.display_name is not None:
        changes["display_name"] = payload.display_name
        user.display_name = payload.display_name
    if "email" in fields and payload.email is not None:
        changes["email"] = payload.email
        user.email = payload.email

    logger.info(
        "admin user updated: actor=%s target=%s changes=%s",
        identity.user_id,
        user.id,
        changes,
    )
    await session.commit()
    return {"id": user.id, "changes": changes}


@router.post("/departments", status_code=201)
async def create_department(
    payload: DepartmentCreate,
    identity: RequestIdentity = Depends(get_identity),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_admin(identity)
    exists = (
        await session.execute(select(Department).where(Department.name == payload.name.strip()))
    ).scalars().first()
    if exists is not None:
        raise HTTPException(status_code=409, detail="部门名称已存在")
    if payload.parent_id and await session.get(Department, payload.parent_id) is None:
        raise HTTPException(status_code=400, detail="上级部门不存在")
    department = Department(
        id=new_id("dept"),
        name=payload.name.strip(),
        parent_id=payload.parent_id,
        manager_id=payload.manager_id,
    )
    session.add(department)
    await session.commit()
    return {"id": department.id, "name": department.name}


@router.patch("/departments/{department_id}")
async def update_department(
    department_id: str,
    payload: DepartmentUpdate,
    identity: RequestIdentity = Depends(get_identity),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_admin(identity)
    department = await session.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="部门不存在")
    fields = payload.model_fields_set
    if "name" in fields and payload.name:
        department.name = payload.name.strip()
    if "parent_id" in fields:
        department.parent_id = payload.parent_id
    if "manager_id" in fields:
        if payload.manager_id and await session.get(User, payload.manager_id) is None:
            raise HTTPException(status_code=400, detail="主管不存在")
        department.manager_id = payload.manager_id
    if "active" in fields and payload.active is not None:
        department.active = int(payload.active)
    await session.commit()
    return {"id": department.id, "name": department.name}
