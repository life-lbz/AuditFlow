"""通用依赖：身份解析与权限校验。

两种模式（AUTH_MODE）：
- dev  ：信任 X-Role / X-User-Id 请求头，仅用于本地演示与自动化测试；
- token：从 Authorization: Bearer 解析 HMAC 签名 Token。

token 模式下若 Token 的 sub 能在 users 表命中，则以数据库中的角色与启用状态为准
（管理员改角色、停用账号后立即生效）；未登记账号（如 SSO 直发 Token）沿用 Token 角色，
便于与既有签发流程兼容。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from packages.core import db as db_module
from packages.core.auth import AuthError, decode_token
from packages.core.config import get_settings
from packages.core.locks import case_lock
from packages.core.models import User
from packages.core.permissions import Action, Role, check_permission


@dataclass(frozen=True)
class RequestIdentity:
    user_id: str
    role: Role
    department_id: str | None = None
    display_name: str = ""
    username: str = ""
    level: str = "employee"
    city_tier: str = "other"


async def _load_user(user_id: str) -> User | None:
    """按用户标识读取账号；数据库不可用时返回 None（不影响只读鉴权）。"""
    try:
        async with db_module.SessionLocal() as session:
            return await session.get(User, user_id)
    except Exception:  # noqa: BLE001 - 表未迁移 / 数据库临时不可用时不阻断身份解析
        return None


async def resolve_identity(
    authorization: str | None,
    x_role: str,
    x_user_id: str,
) -> RequestIdentity:
    settings = get_settings()
    token_mode = (settings.auth_mode or "dev").strip().lower() == "token"
    has_bearer = bool(authorization and authorization.lower().startswith("bearer "))

    if has_bearer:
        try:
            payload = decode_token(authorization.split(" ", 1)[1].strip())
        except AuthError as exc:
            raise HTTPException(
                status_code=401,
                detail=f"身份校验失败: {exc}",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

        user_id = str(payload.get("sub"))
        token_role = str(payload.get("role"))
        user = await _load_user(user_id)
        if user is not None:
            if not user.active:
                raise HTTPException(status_code=401, detail="账号已停用，请联系管理员")
            try:
                role = Role(user.role)
            except ValueError as exc:
                raise HTTPException(status_code=401, detail=f"账号角色非法: {user.role}") from exc
            return RequestIdentity(
                user_id=user.id,
                role=role,
                department_id=user.department_id,
                display_name=user.display_name,
                username=user.username,
                level=user.level or "employee",
                city_tier=user.city_tier or "other",
            )

        if token_role not in {r.value for r in Role}:
            raise HTTPException(status_code=401, detail=f"token 中的角色非法: {token_role}")
        return RequestIdentity(user_id=user_id, role=Role(token_role))

    if token_mode:
        raise HTTPException(
            status_code=401,
            detail="缺少 Bearer Token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        role = Role(x_role)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"unknown role: {x_role}") from None
    user = await _load_user(x_user_id)
    return RequestIdentity(
        user_id=x_user_id,
        role=role,
        department_id=user.department_id if user else None,
        display_name=user.display_name if user else "",
        username=user.username if user else "",
        level=(user.level if user else "employee") or "employee",
        city_tier=(user.city_tier if user else "other") or "other",
    )


async def get_identity(
    authorization: str | None = Header(default=None),
    x_role: str = Header(default="employee"),
    x_user_id: str = Header(default="anonymous"),
) -> RequestIdentity:
    return await resolve_identity(authorization, x_role, x_user_id)


def get_role(identity: RequestIdentity = Depends(get_identity)) -> Role:
    return identity.role


def get_user_id(identity: RequestIdentity = Depends(get_identity)) -> str:
    return identity.user_id


def require(role: Role, action: Action) -> None:
    if not check_permission(role, action):
        raise HTTPException(status_code=403, detail=f"{role.value} not allowed to {action.value}")


def require_case_owner(role: Role, user_id: str, employee_id: str) -> None:
    if role == Role.EMPLOYEE and user_id != employee_id:
        raise HTTPException(status_code=403, detail="无权访问其他员工的报销单")


async def lock_case(case_id: str):
    async with case_lock(case_id):
        yield
