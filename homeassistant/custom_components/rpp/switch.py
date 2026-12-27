"""Switch platform for the Router Proxy Panel integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    coordinator: RppCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([RppEnabledSwitch(coordinator, entry.entry_id)])


class RppEnabledSwitch(RppEntity, SwitchEntity):
    """Master switch: turn the router traffic diversion on / off."""

    _attr_name = "代理转发总开关"
    _attr_icon = "mdi:router-wireless"

    def __init__(self, coordinator: RppCoordinator, entry_id: str) -> None:
        super().__init__(coordinator, entry_id, "master_switch")

    @property
    def is_on(self) -> bool:
        return bool(self.status.get("enabled"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self.status
        router = st.get("router") or {}
        return {
            "match": st.get("match"),
            "paused": st.get("paused"),
            "ip_count": len(st.get("ips") or []),
            "ips": [i.get("ip") for i in (st.get("ips") or [])],
            "router_rule": router.get("rule"),
            "router_nat": router.get("nat"),
            "router_forward": router.get("fwd"),
            "router_iprule": router.get("iprule"),
            "router_route": router.get("route"),
            "proxy_online": st.get("proxy_online"),
            "router_error": st.get("router_error"),
        }

    async def _set(self, enabled: bool) -> None:
        try:
            await self.api.toggle(enabled)
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
