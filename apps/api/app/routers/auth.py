"""登录与当前用户信息（账号来自 users 表，角色由管理员分配）。"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.auth import create_token
from packages.core.config import get_settings
from packages.core.db import get_session
from packages.core.models import Department, User
from packages.core.password import verify_password

from ..deps import RequestIdentity, get_identity

router = APIRouter(tags=["auth"], prefix="/auth")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    # 联系电话（报销申请页展示）
    phone: str = ""
    role: str
    department_id: str | None = None
    department_name: str = ""
    manager_id: str | None = None
    level: str = "employee"
    city_tier: str = "other"
    active: int = 1


class LoginResponse(UserOut):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


def _user_out(user: User, department_name: str = "") -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name or user.username,
        phone=user.phone or "",
        role=user.role,
        department_id=user.department_id,
        department_name=department_name,
        manager_id=user.manager_id,
        level=user.level or "employee",
        city_tier=user.city_tier or "other",
        active=user.active,
    )


async def _department_name(session: AsyncSession, department_id: str | None) -> str:
    if not department_id:
        return ""
    department = await session.get(Department, department_id)
    return department.name if department else ""


@router.get("/mode")
async def auth_mode() -> dict[str, str]:
    return {"mode": get_settings().auth_mode.strip().lower()}


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_session),
) -> LoginResponse:
    """账号口令登录：支持用户名或手机号，校验通过后签发访问 Token。"""
    from sqlalchemy import or_, select

    identifier = payload.username.strip()
    user = (
        await session.execute(
            select(User)
            .where(or_(User.username == identifier, User.phone == identifier))
            .order_by(User.id)
        )
    ).scalars().first()
    if user is None or not verify_password(payload.password, user.password_hash or ""):
        raise HTTPException(status_code=401, detail="用户名/手机号或密码错误")
    if not user.active:
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")

    settings = get_settings()
    ttl = settings.auth_token_ttl_secs
    token = create_token(user.id, user.role, ttl_seconds=ttl)
    department = await _department_name(session, user.department_id)
    return LoginResponse(
        **_user_out(user, department).model_dump(),
        access_token=token,
        expires_in=ttl,
    )


@router.get("/me", response_model=UserOut)
async def current_user(
    identity: RequestIdentity = Depends(get_identity),
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    user = await session.get(User, identity.user_id)
    if user is None:
        return UserOut(
            id=identity.user_id,
            username=identity.username or identity.user_id,
            display_name=identity.display_name or identity.user_id,
            role=identity.role.value,
            department_id=identity.department_id,
        )
    return _user_out(user, await _department_name(session, user.department_id))


@router.post("/logout")
async def logout() -> dict[str, str]:
    """无状态 Token：前端清除本地令牌即可。"""
    return {"detail": "已退出登录"}


class TokenRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64, description="用户标识")
    role: Literal["employee", "manager", "reviewer", "admin"] = "employee"
    ttl_seconds: int | None = Field(default=None, ge=60, le=86400)


@router.post("/token")
async def issue_token(payload: TokenRequest) -> dict[str, Any]:
    """签发访问令牌（仅 AUTH_MODE=dev 开放；生产由企业 SSO 或命令行签发）。"""
    settings = get_settings()
    if (settings.auth_mode or "dev").strip().lower() != "dev":
        raise HTTPException(
            status_code=403,
            detail="当前为 token 鉴权模式，请使用企业 SSO 或 python -m packages.core.auth 签发",
        )
    ttl = payload.ttl_seconds or settings.auth_token_ttl_secs
    return {
        "access_token": create_token(payload.user_id, payload.role, ttl_seconds=ttl),
        "token_type": "bearer",
        "expires_in": ttl,
        "role": payload.role,
    }
