from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .api import ApiError, AuthError, RateLimited, SpotloApi
from .const import CONF_API_KEY, CONF_SITE, CONF_URL, DEFAULT_URL, DOMAIN


class SpotloConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._url = DEFAULT_URL
        self._key = ""
        self._sites: list[tuple[str, str]] = []

    async def _load_sites(self, url: str, key: str) -> str | None:
        try:
            self._sites = await SpotloApi(async_get_clientsession(self.hass), url, key).sites()
        except AuthError:
            return "invalid_auth"
        except RateLimited:
            return "rate_limited"
        except ApiError:
            return "cannot_connect"
        return "no_sites" if not self._sites else None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input:
            self._url, self._key = user_input[CONF_URL], user_input[CONF_API_KEY]
            if error := await self._load_sites(self._url, self._key):
                errors["base"] = error
            else:
                return await self.async_step_site()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=self._url): str,
                    vol.Required(CONF_API_KEY): str,
                }
            ),
            errors=errors,
        )

    async def async_step_site(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input:
            site = user_input[CONF_SITE]
            await self.async_set_unique_id(f"{self._url}|{site}")
            self._abort_if_unique_id_configured()
            name = dict(self._sites)[site]
            return self.async_create_entry(
                title=name,
                data={CONF_URL: self._url, CONF_API_KEY: self._key, CONF_SITE: site},
            )
        options = [SelectOptionDict(value=i, label=n) for i, n in self._sites]
        return self.async_show_form(
            step_id="site",
            data_schema=vol.Schema(
                {vol.Required(CONF_SITE): SelectSelector(SelectSelectorConfig(options=options))}
            ),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input:
            error = await self._load_sites(entry.data[CONF_URL], user_input[CONF_API_KEY])
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: user_input[CONF_API_KEY]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): str}),
            errors=errors,
        )
