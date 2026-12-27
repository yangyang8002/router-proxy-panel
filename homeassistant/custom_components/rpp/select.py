"""Select platform for the Router Proxy Panel integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import RppError
from .const import DOMAIN
from .coordinator import RppCoordinator
from .entity import RppEntity

MATCH_OPTIONS = ["src", "dst"]
MODE_OPTIONS = ["rule", "global", "direct"]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c: RppCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            RppNodeSelect(c, entry.entry_id),
            RppMatchSelect(c, entry.entry_id),
            RppModeSelect(c, entry.entry_id),
        ]
    )


class RppNodeSelect(RppEntity, SelectEntity):
    """Choose which node the main proxy group uses."""

    _attr_name = "代理节点"
    _attr_icon = "mdi:server-network"

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "node_select")

    @property
    def options(self) -> list[str]:
        return [n["name"] for n in (self.nodes.get("nodes") or []) if n.get("name")]

    @property
    def current_option(self) -> str | None:
        now = self.nodes.get("now")
        return now if now in self.options else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"group": self.nodes.get("group"), "route_mode": self.nodes.get("mode")}

    async def async_select_option(self, option: str) -> None:
        try:
            await self.api.set_node(option)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()


class RppMatchSelect(RppEntity, SelectEntity):
    """Switch between source-device mode (src) and destination-IP mode (dst)."""

    _attr_name = "分流匹配方式"
    _attr_icon = "mdi:filter"
    _attr_options = MATCH_OPTIONS

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "match_select")

    @property
    def current_option(self) -> str | None:
        v = self.status.get("match")
        return v if v in MATCH_OPTIONS else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"desc_zh": "src=来源设备，dst=目标 IP"}

    async def async_select_option(self, option: str) -> None:
        try:
            await self.api.set_match(option)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()


class RppModeSelect(RppEntity, SelectEntity):
    """mihomo routing mode: rule / global / direct."""

    _attr_name = "代理路由模式"
    _attr_icon = "mdi:shuffle-variant"
    _attr_options = MODE_OPTIONS

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "mode_select")

    @property
    def current_option(self) -> str | None:
        v = self.nodes.get("mode")
        return v if v in MODE_OPTIONS else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"desc_zh": "rule=规则分流，global=全局代理，direct=直连"}

    async def async_select_option(self, option: str) -> None:
        try:
            await self.api.set_mode(option)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
