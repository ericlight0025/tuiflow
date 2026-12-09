"""HttpService 基底：建立 httpx.Client 並套用 auth。"""
from __future__ import annotations

import httpx

from tuiflow.errors import AuthExpired
from tuiflow.services.base import Service, ServiceContext


class HttpService(Service):
    def client(self, ctx: ServiceContext) -> httpx.Client:
        kwargs: dict = {
            "base_url": ctx.config.get("base_url", ""),
            "timeout": ctx.config.get("timeout_sec", 30),
            "verify": ctx.config.get("verify_tls", True),
        }
        kwargs = ctx.auth.apply_http(kwargs)
        return httpx.Client(**kwargs)

    @staticmethod
    def check(resp: httpx.Response) -> httpx.Response:
        """401/403 視為登入失效；其他錯誤狀態碼拋 HTTPStatusError。"""
        if resp.status_code in (401, 403):
            raise AuthExpired(f"HTTP {resp.status_code}")
        resp.raise_for_status()
        return resp
