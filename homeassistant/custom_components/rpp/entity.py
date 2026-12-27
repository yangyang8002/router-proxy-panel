"""Base entity for the Router Proxy Panel integration."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL, VERSION
from .coordinator import RppCoordinator


class RppEntity(CoordinatorEntity[RppCoordinator]):
    """Common base: ties the entity to the coordinator and its device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RppCoordinator, entry_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Router Proxy Panel",
            manufacturer=MANUFACTURER,
            model=MODEL,
            sw_version=VERSION,
            configuration_url=self.coordinator.api._url,  # noqa: SLF001
        )

    # ---- convenience accessors -------------------------------------------
    @property
    def status(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("status") or {}

    @property
    def stats(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("stats") or {}

    @property
    def nodes(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("nodes") or {}

    @property
    def api(self):
        return self.coordinator.api
