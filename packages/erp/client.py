"""Mock ERP HTTP 客户端（文档 §14.2 API 契约）。"""

from __future__ import annotations

import functools
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from ..core.config import get_settings


@functools.lru_cache(maxsize=1)
def _default_transport() -> httpx.AsyncBaseTransport | None:
    """MOCK_ERP_INPROCESS=1 时走进程内 ASGI，避免测试依赖 Docker 中的 Mock ERP 服务。"""
    if not get_settings().mock_erp_inprocess:
        return None
    from apps.mock_erp.main import app as mock_erp_app  # 延迟导入，避免 packages 反向依赖 apps

    return httpx.ASGITransport(app=mock_erp_app)


class ErpClientError(Exception):
    def __init__(
        self, message: str, status_code: int | None = None,
        payload: dict[str, Any] | None = None, *, uncertain: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}
        self.uncertain = uncertain


class ErpAdapter(Protocol):
    async def create_expense(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]: ...
    async def submit_expense(self, erp_id: str) -> dict[str, Any]: ...
    async def get_expense(self, erp_id: str) -> dict[str, Any]: ...
    async def get_history(self, erp_id: str) -> dict[str, Any]: ...
    async def health(self) -> bool: ...


class ErpClient:
    """调用 Mock ERP。把「HTTP 200」与「业务成功」区分开，交由上层判断（文档 §14.4）。"""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self.external = base_url is None and bool(settings.erp_base_url)
        self.enabled = base_url is not None or self.external or not settings.is_production
        self.base_url = (base_url or settings.erp_base_url or settings.mock_erp_url).rstrip("/")
        self.headers = (
            {"Authorization": f"Bearer {settings.erp_api_token}"}
            if self.external and settings.erp_api_token else {}
        )
        self.timeout = timeout
        self._transport = transport

    def _new_client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=timeout or self.timeout,
            transport=self._transport or (None if self.external else _default_transport()),
            headers=self.headers,
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.enabled:
            raise ErpClientError("生产 ERP 适配地址未配置", status_code=400)
        try:
            async with self._new_client() as client:
                return await client.request(method, f"{self.base_url}{path}", **kwargs)
        except httpx.RequestError as exc:
            raise ErpClientError(f"ERP 通信异常：{type(exc).__name__}", uncertain=True) from exc

    @staticmethod
    def _record(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise ErpClientError("ERP 返回无法解析", uncertain=True) from exc
        if not isinstance(data, dict):
            raise ErpClientError("ERP 响应须为对象", uncertain=True)
        return data

    async def create_expense(self, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        resp = await self._request(
            "POST", "/expenses", json=payload, headers={"Idempotency-Key": idempotency_key},
        )
        if resp.status_code >= 400:
            raise ErpClientError(
                f"ERP 创建报销单失败: HTTP {resp.status_code}",
                status_code=resp.status_code,
                payload=_safe_json(resp),
                uncertain=self.external and resp.status_code >= 500,
            )
        return self._record(resp)

    async def submit_expense(self, erp_id: str) -> dict[str, Any]:
        resp = await self._request("POST", f"/expenses/{quote(erp_id, safe='')}/submit")
        if resp.status_code >= 400:
            raise ErpClientError(
                f"ERP 提交失败: HTTP {resp.status_code}",
                status_code=resp.status_code,
                payload=_safe_json(resp),
                uncertain=self.external and resp.status_code >= 500,
            )
        return self._record(resp)

    async def get_expense(self, erp_id: str) -> dict[str, Any]:
        resp = await self._request("GET", f"/expenses/{quote(erp_id, safe='')}")
        if resp.status_code == 404:
            raise ErpClientError("ERP 单据不存在", status_code=404)
        if resp.status_code >= 400:
            raise ErpClientError(
                f"ERP 查询失败: HTTP {resp.status_code}",
                status_code=resp.status_code,
                payload=_safe_json(resp),
            )
        return self._record(resp)

    async def get_history(self, erp_id: str) -> dict[str, Any]:
        resp = await self._request("GET", f"/expenses/{quote(erp_id, safe='')}/history")
        if resp.status_code >= 400:
            raise ErpClientError(f"ERP 历史查询失败: HTTP {resp.status_code}", status_code=resp.status_code)
        return self._record(resp)

    async def set_failure_mode(self, mode: str, **kwargs: Any) -> dict[str, Any]:
        async with self._new_client() as client:
            resp = await client.post(
                f"{self.base_url}/admin/failure-mode",
                json={"mode": mode, **kwargs},
            )
        resp.raise_for_status()
        return resp.json()

    async def reset(self) -> dict[str, Any]:
        async with self._new_client() as client:
            resp = await client.post(f"{self.base_url}/admin/reset")
        resp.raise_for_status()
        return resp.json()

    async def health(self) -> bool:
        if not self.enabled:
            return False
        try:
            async with self._new_client(timeout=3.0) as client:
                path = "/health" if self.external else "/admin/state"
                resp = await client.get(f"{self.base_url}{path}")
            return resp.is_success
        except Exception:  # noqa: BLE001
            return False


def _safe_json(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}
    except Exception:  # noqa: BLE001
        return {"text": resp.text[:300]}
