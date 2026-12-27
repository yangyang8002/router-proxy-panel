"""Router Proxy Panel integration for Home Assistant."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RppApi, RppError
from .const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import RppCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Router Proxy Panel from a config entry."""
    session = async_get_clientsession(hass)
    api = RppApi(
        session,
        entry.data[CONF_URL],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = RppCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if not hass.data.get(DOMAIN):
            for service in ("add_ip", "remove_ip", "set_enabled", "set_match",
                            "set_node", "set_mode", "delay_test", "clear_connections"):
                hass.services.async_remove(DOMAIN, service)
    return unload_ok


def _get_coordinator(hass: HomeAssistant) -> RppCoordinator:
    for coordinator in hass.data.get(DOMAIN, {}).values():
        return coordinator
    raise HomeAssistantError("Router Proxy Panel 集成尚未加载完成")


def _register_services(hass: HomeAssistant) -> None:
    """Register panel control services (callable from automations / scripts)."""

    async def _run(call: ServiceCall, action: str) -> dict[str, Any] | None:
        coordinator = _get_coordinator(hass)
        try:
            if action == "add_ip":
                await coordinator.api.add_ip(call.data["ip"], call.data.get("note", ""))
            elif action == "remove_ip":
                await coordinator.api.remove_ip(call.data["ip"])
            elif action == "set_enabled":
                await coordinator.api.toggle(call.data["enabled"])
            elif action == "set_match":
                await coordinator.api.set_match(call.data["match"])
            elif action == "set_node":
                await coordinator.api.set_node(call.data["name"])
            elif action == "set_mode":
                await coordinator.api.set_mode(call.data["mode"])
            elif action == "clear_connections":
                await coordinator.api.clear_connections()
            elif action == "delay_test":
                result = await coordinator.api.delay(call.data.get("name") or None)
                coordinator.delay_result = result
                coordinator.last_delay = result.get("delay")
                coordinator.async_update_listeners()
                return result
        except RppError as err:
            raise HomeAssistantError(str(err)) from err
        await coordinator.async_request_refresh()
        return None

    if hass.services.has_service(DOMAIN, "add_ip"):
        return

    async def handle_add_ip(call: ServiceCall) -> None:
        await _run(call, "add_ip")

    async def handle_remove_ip(call: ServiceCall) -> None:
        await _run(call, "remove_ip")

    async def handle_set_enabled(call: ServiceCall) -> None:
        await _run(call, "set_enabled")

    async def handle_set_match(call: ServiceCall) -> None:
        await _run(call, "set_match")

    async def handle_set_node(call: ServiceCall) -> None:
        await _run(call, "set_node")

    async def handle_set_mode(call: ServiceCall) -> None:
        await _run(call, "set_mode")

    async def handle_clear_connections(call: ServiceCall) -> None:
        await _run(call, "clear_connections")

    async def handle_delay_test(call: ServiceCall) -> dict[str, Any] | None:
        return await _run(call, "delay_test")

    hass.services.async_register(
        DOMAIN, "add_ip", handle_add_ip,
        schema=vol.Schema({vol.Required("ip"): cv.string,
                           vol.Optional("note", default=""): cv.string}),
    )
    hass.services.async_register(
        DOMAIN, "remove_ip", handle_remove_ip,
        schema=vol.Schema({vol.Required("ip"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN, "set_enabled", handle_set_enabled,
        schema=vol.Schema({vol.Required("enabled"): cv.boolean}),
    )
    hass.services.async_register(
        DOMAIN, "set_match", handle_set_match,
        schema=vol.Schema({vol.Required("match"): vol.In(["src", "dst"])}),
    )
    hass.services.async_register(
        DOMAIN, "set_node", handle_set_node,
        schema=vol.Schema({vol.Required("name"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN, "set_mode", handle_set_mode,
        schema=vol.Schema({vol.Required("mode"): vol.In(["rule", "global", "direct"])}),
    )
    hass.services.async_register(
        DOMAIN, "clear_connections", handle_clear_connections,
        schema=vol.Schema({}),
    )
    hass.services.async_register(
        DOMAIN, "delay_test", handle_delay_test,
        schema=vol.Schema({vol.Optional("name"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
