"""RBAC 权限矩阵。

Action Gateway 使用服务级权限，不暴露给 Agent 直接调用。
"""

from __future__ import annotations

import enum


class Role(str, enum.Enum):
    EMPLOYEE = "employee"
    MANAGER = "manager"  # 部门主管：审批本部门员工单据，不参与财务终审
    REVIEWER = "reviewer"  # 财务复核
    EXEC = "exec"  # 分管副总：1 万至 5 万区间的大额审批
    CHAIRMAN = "chairman"  # 总经理：5 万以上大额审批
    ADMIN = "admin"
    ACTION_GATEWAY = "action_gateway"  # 服务级身份


class Action(str, enum.Enum):
    CREATE_CASE = "create_case"
    VIEW_OWN_CASE = "view_own_case"
    VIEW_PENDING_CASES = "view_pending_cases"
    MODIFY_FIELDS = "modify_fields"
    APPROVE_REJECT = "approve_reject"
    MANAGE_POLICIES = "manage_policies"
    SUBMIT_ERP = "submit_erp"
    VIEW_TRACE = "view_trace"


# (Role, Action) -> bool；True=允许，False=禁止
_PERMISSION_MATRIX: dict[tuple[Role, Action], bool] = {
    (Role.EMPLOYEE, Action.CREATE_CASE): True,
    (Role.EMPLOYEE, Action.VIEW_OWN_CASE): True,
    (Role.EMPLOYEE, Action.VIEW_PENDING_CASES): False,
    (Role.EMPLOYEE, Action.MODIFY_FIELDS): True,   # 仅未提交，业务层再校验
    (Role.EMPLOYEE, Action.APPROVE_REJECT): False,
    (Role.EMPLOYEE, Action.MANAGE_POLICIES): False,
    (Role.EMPLOYEE, Action.SUBMIT_ERP): False,
    (Role.EMPLOYEE, Action.VIEW_TRACE): True,      # 仅自己的只读视图

    (Role.MANAGER, Action.CREATE_CASE): True,    # 主管本人也会报销
    (Role.MANAGER, Action.VIEW_OWN_CASE): True,
    (Role.MANAGER, Action.VIEW_PENDING_CASES): True,
    (Role.MANAGER, Action.MODIFY_FIELDS): True,
    (Role.MANAGER, Action.APPROVE_REJECT): True,
    (Role.MANAGER, Action.MANAGE_POLICIES): False,
    (Role.MANAGER, Action.SUBMIT_ERP): False,
    (Role.MANAGER, Action.VIEW_TRACE): True,

    (Role.REVIEWER, Action.CREATE_CASE): False,
    (Role.REVIEWER, Action.VIEW_OWN_CASE): False,
    (Role.REVIEWER, Action.VIEW_PENDING_CASES): True,
    (Role.REVIEWER, Action.MODIFY_FIELDS): True,
    (Role.REVIEWER, Action.APPROVE_REJECT): True,
    (Role.REVIEWER, Action.MANAGE_POLICIES): False,
    (Role.REVIEWER, Action.SUBMIT_ERP): False,
    (Role.REVIEWER, Action.VIEW_TRACE): True,

    # 分管副总与总经理：只参与审批与查看，不建单、不改材料、不配置成员
    (Role.EXEC, Action.CREATE_CASE): False,
    (Role.EXEC, Action.VIEW_OWN_CASE): False,
    (Role.EXEC, Action.VIEW_PENDING_CASES): True,
    (Role.EXEC, Action.MODIFY_FIELDS): False,
    (Role.EXEC, Action.APPROVE_REJECT): True,
    (Role.EXEC, Action.MANAGE_POLICIES): False,
    (Role.EXEC, Action.SUBMIT_ERP): False,
    (Role.EXEC, Action.VIEW_TRACE): True,

    (Role.CHAIRMAN, Action.CREATE_CASE): False,
    (Role.CHAIRMAN, Action.VIEW_OWN_CASE): False,
    (Role.CHAIRMAN, Action.VIEW_PENDING_CASES): True,
    (Role.CHAIRMAN, Action.MODIFY_FIELDS): False,
    (Role.CHAIRMAN, Action.APPROVE_REJECT): True,
    (Role.CHAIRMAN, Action.MANAGE_POLICIES): False,
    (Role.CHAIRMAN, Action.SUBMIT_ERP): False,
    (Role.CHAIRMAN, Action.VIEW_TRACE): True,

    (Role.ADMIN, Action.CREATE_CASE): False,
    (Role.ADMIN, Action.VIEW_OWN_CASE): True,
    (Role.ADMIN, Action.VIEW_PENDING_CASES): True,
    (Role.ADMIN, Action.MODIFY_FIELDS): True,
    (Role.ADMIN, Action.APPROVE_REJECT): True,
    (Role.ADMIN, Action.MANAGE_POLICIES): True,
    (Role.ADMIN, Action.SUBMIT_ERP): False,
    (Role.ADMIN, Action.VIEW_TRACE): True,

    (Role.ACTION_GATEWAY, Action.CREATE_CASE): False,
    (Role.ACTION_GATEWAY, Action.VIEW_OWN_CASE): False,
    (Role.ACTION_GATEWAY, Action.VIEW_PENDING_CASES): False,
    (Role.ACTION_GATEWAY, Action.MODIFY_FIELDS): False,
    (Role.ACTION_GATEWAY, Action.APPROVE_REJECT): False,
    (Role.ACTION_GATEWAY, Action.MANAGE_POLICIES): False,
    (Role.ACTION_GATEWAY, Action.SUBMIT_ERP): True,  # 唯一可提交 ERP 的身份
    (Role.ACTION_GATEWAY, Action.VIEW_TRACE): True,  # 只读
}


class PermissionDenied(Exception):
    pass


def check_permission(role: Role, action: Action) -> bool:
    return _PERMISSION_MATRIX.get((role, action), False)


def require_permission(role: Role, action: Action) -> None:
    if not check_permission(role, action):
        raise PermissionDenied(f"{role.value} is not allowed to {action.value}")
