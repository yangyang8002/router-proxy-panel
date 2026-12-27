"""Async HTTP client for the Router Proxy Panel (RPP) REST API."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import aiohttp

from homeassistant.exceptions import HomeAssistantError


class RppError(HomeAssistantError):
    """Generic RPP API failure."""


class RppAuthError(RppError):
    """Credentials rejected by the RPP panel."""


class RppApi:
    """Small async wrapper around the RPP panel HTTP API (HTTP Basic auth)."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        username: str,
        password: str,
    ) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._auth = aiohttp.BasicAuth(username, password)
        self._timeout = aiohttp.ClientTimeout(total=30)
        self._slow_timeout = aiohttp.ClientTimeout(total=120)

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        slow: bool = False,
    ) -> Any:
        try:
            async with self._session.request(
                method,
                self._url + path,
                json=payload,
                auth=self._auth,
                timeout=self._slow_timeout if slow else self._timeout,
            ) as resp:
                text = await resp.text()
                if resp.status == 401:
                    raise RppAuthError("RPP 面板认证失败 (401)")
                if resp.status >= 400:
                    raise RppError(f"RPP 面板返回 HTTP {resp.status}: {text[:200]}")
                try:
                    data = json.loads(text) if text else {}
                except ValueError as err:
                    raise RppError(f"RPP 面板返回非 JSON: {text[:120]}") from err
                if isinstance(data, dict) and data.get("ok") is False:
                    raise RppError(str(data.get("error") or "RPP 操作失败"))
                return data
        except RppError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise RppError(f"无法连接 RPP 面板 {self._url}: {err}") from err

    # ---- read -------------------------------------------------------------
    async def status(self) -> dict[str, Any]:
        """GET /api/status."""
        return await self._request("GET", "/api/status")

    async def stats(self) -> dict[str, Any]:
        """GET /api/stats (mihomo traffic counters & active connections)."""
        return await self._request("GET", "/api/stats")

    async def nodes(self) -> dict[str, Any]:
        """GET /api/nodes (proxy group, current node, mode)."""
        return await self._request("GET", "/api/nodes")

    # ---- write ------------------------------------------------------------
    async def toggle(self, enabled: bool) -> dict[str, Any]:
        return await self._request("POST", "/api/toggle", {"enabled": bool(enabled)}, slow=True)

    async def add_ip(self, ip: str, note: str = "") -> dict[str, Any]:
        return await self._request("POST", "/api/ip/add", {"ip": ip, "note": note}, slow=True)

    async def remove_ip(self, ip: str) -> dict[str, Any]:
        return await self._request("POST", "/api/ip/remove", {"ip": ip}, slow=True)

    async def set_match(self, match: str) -> dict[str, Any]:
        return await self._request("POST", "/api/match", {"match": match}, slow=True)

    async def set_node(self, name: str) -> dict[str, Any]:
        return await self._request("POST", "/api/node", {"name": name})

    async def delay(self, name: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if name:
            payload["name"] = name
        return await self._request("POST", "/api/delay", payload)

    async def set_mode(self, mode: str) -> dict[str, Any]:
        return await self._request("POST", "/api/mode", {"mode": mode})

    async def clear_connections(self) -> dict[str, Any]:
        return await self._request("POST", "/api/connections/clear", {})
