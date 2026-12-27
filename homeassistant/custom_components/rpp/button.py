"""Button platform for the Router Proxy Panel integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import RppError
from .const import DOMAIN
from .coordinator import RppCoordinator
from .entity import RppEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c: RppCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            RppDelayButton(c, entry.entry_id),
            RppClearConnectionsButton(c, entry.entry_id),
            RppRefreshButton(c, entry.entry_id),
        ]
    )


class RppDelayButton(RppEntity, ButtonEntity):
    """Run a delay test on the currently selected node."""

    _attr_name = "测速当前节点"
    _attr_icon = "mdi:speedometer"

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "delay_button")

    async def async_press(self) -> None:
        name = self.nodes.get("now")
        try:
            result = await self.api.delay(name)
        except RppError as err:
            raise HomeAssistantError(f"测速失败: {err}") from err
        self.coordinator.delay_result = result
        self.coordinator.last_delay = result.get("delay")
        self.coordinator.async_update_listeners()


class RppClearConnectionsButton(RppEntity, ButtonEntity):
    """Close all active connections in mihomo."""

    _attr_name = "清空代理连接"
    _attr_icon = "mdi:lan-disconnect"

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "clear_connections_button")

    async def async_press(self) -> None:
        try:
            await self.api.clear_connections()
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()


class RppRefreshButton(RppEntity, ButtonEntity):
    """Force an immediate refresh of the panel data."""

    _attr_name = "刷新面板数据"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "refresh_button")

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()
