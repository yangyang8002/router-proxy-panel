"""Data update coordinator for the Router Proxy Panel integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import RppApi, RppAuthError, RppError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class RppCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the RPP panel every 20 seconds."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: RppApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} ({entry.data.get('url')})",
            update_interval=timedelta(seconds=20),
        )
        self.api = api
        self.delay_result: dict[str, Any] | None = None
        self.last_delay: int | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            status = await self.api.status()
        except RppAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except RppError as err:
            raise UpdateFailed(str(err)) from err

        data: dict[str, Any] = {
            "status": status,
            "stats": {},
            "nodes": {},
            "stats_error": None,
            "nodes_error": None,
        }
        try:
            data["stats"] = await self.api.stats()
        except RppError as err:
            data["stats_error"] = str(err)
        try:
            data["nodes"] = await self.api.nodes()
        except RppError as err:
            data["nodes_error"] = str(err)
        return data
