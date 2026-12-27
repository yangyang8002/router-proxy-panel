"""Config flow for the Router Proxy Panel integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RppApi, RppAuthError, RppError
from .const import CONF_PASSWORD, CONF_URL, CONF_USERNAME, DEFAULT_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class RppConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Router Proxy Panel."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                CONF_URL: str(user_input[CONF_URL]).strip().rstrip("/"),
                CONF_USERNAME: str(user_input[CONF_USERNAME]).strip(),
                CONF_PASSWORD: str(user_input[CONF_PASSWORD]),
            }
            session = async_get_clientsession(self.hass)
            api = RppApi(session, data[CONF_URL], data[CONF_USERNAME], data[CONF_PASSWORD])
            try:
                await api.status()
            except RppAuthError:
                errors["base"] = "auth"
            except RppError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error while validating RPP panel")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(data[CONF_URL])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="Router Proxy Panel", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=DEFAULT_URL): str,
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )
