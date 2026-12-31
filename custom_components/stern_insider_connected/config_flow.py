"""Config flow for Stern Insider Connected integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import (
    SternAuthenticationError,
    SternConnectionError,
    SternInsiderConnectedAPI,
    SternInvalidAddressError,
    SternSignIn,
)
from .const import (
    CONF_REDIRECT_ADDRESS,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

SIGN_IN_SCHEMA = vol.Schema({vol.Required(CONF_REDIRECT_ADDRESS): str})


class SternInsiderConnectedConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Stern Insider Connected."""

    VERSION = 2

    def __init__(self) -> None:
        """Initialise the config flow."""
        self._sign_in = SternSignIn()

    async def _async_sign_in(
        self, user_input: dict[str, Any], errors: dict[str, str]
    ) -> tuple[str, dict[str, Any]] | None:
        """Return the account ID and entry data, or None after filling in errors."""
        api = SternInsiderConnectedAPI(
            session=async_create_clientsession(self.hass, cookie_jar=aiohttp.DummyCookieJar()),
        )
        try:
            code = self._sign_in.get_code(user_input[CONF_REDIRECT_ADDRESS])
            account_id = await api.authenticate_with_code(code, self._sign_in.verifier)
        except SternInvalidAddressError:
            errors[CONF_REDIRECT_ADDRESS] = "invalid_address"
        except SternAuthenticationError:
            errors["base"] = "invalid_auth"
        except SternConnectionError as err:
            _LOGGER.debug("Could not complete sign-in: %s", err)
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            return account_id, {CONF_REFRESH_TOKEN: api.refresh_token}
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None and (result := await self._async_sign_in(user_input, errors)):
            account_id, data = result
            await self.async_set_unique_id(account_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Stern Insider Connected", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=SIGN_IN_SCHEMA,
            errors=errors,
            description_placeholders={"sign_in_url": self._sign_in.url},
        )

    async def async_step_reauth(self, _entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Handle reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reauthentication confirmation."""
        errors: dict[str, str] = {}

        if user_input is not None and (result := await self._async_sign_in(user_input, errors)):
            account_id, data = result
            entry = self._get_reauth_entry()
            await self.async_set_unique_id(account_id)
            if entry.unique_id is None:  # Migrated from username and password
                self._abort_if_unique_id_configured()
            else:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(entry, unique_id=account_id, data=data)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=SIGN_IN_SCHEMA,
            errors=errors,
            description_placeholders={"sign_in_url": self._sign_in.url},
        )

    @staticmethod
    @callback
    def async_get_options_flow(_config_entry: ConfigEntry) -> OptionsFlow:
        """Get the options flow for this handler."""
        return SternInsiderConnectedOptionsFlow()


class SternInsiderConnectedOptionsFlow(OptionsFlowWithReload):
    """Handle options flow for Stern Insider Connected."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_interval = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=current_interval,
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    ),
                }
            ),
        )
