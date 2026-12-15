"""Config flow: sign in to the Aqara account that owns the FP2s.

The password is used once, to sign in, and is not stored. The entry keeps the
session (token, user id, PhoneId, region); a token lives about 30 days and is
refreshed by the integration. When the session ends, HA asks to sign in again.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (SelectOptionDict, SelectSelector,
                                            SelectSelectorConfig, SelectSelectorMode,
                                            TextSelector, TextSelectorConfig, TextSelectorType)

from .api import CODE_ACCOUNT_UNKNOWN, AqaraAuthError, AqaraClient, AqaraError
from .const import CONF_ACCOUNT, CONF_COUNTRY, CONF_PASSWORD, CONF_SESSION, DOMAIN
from .regions import COUNTRIES

_LOGGER = logging.getLogger(__name__)

COUNTRY_SELECTOR = SelectSelector(SelectSelectorConfig(
    options=[SelectOptionDict(value=code, label=name) for code, name, _area in COUNTRIES],
    mode=SelectSelectorMode.DROPDOWN, sort=False))
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username"))


class Fp2TargetsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _sign_in(self, account: str, password: str, country: str,
                       previous: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, str]]:
        try:
            session = await AqaraClient.sign_in(async_get_clientsession(self.hass), account,
                                                password, country, previous)
        except AqaraAuthError:
            return None, {"base": "invalid_auth"}
        except AqaraError as exc:
            if exc.code is None:
                return None, {"base": "cannot_connect"}
            if exc.code == CODE_ACCOUNT_UNKNOWN:
                return None, {"base": "unknown_account"}
            _LOGGER.warning("Aqara sign-in refused: code %s", exc.code)
            return None, {"base": "invalid_auth"}
        except ValueError:
            return None, {"base": "unknown_country"}
        return session, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            account = user_input[CONF_ACCOUNT].strip()
            await self.async_set_unique_id(account.lower())
            self._abort_if_unique_id_configured()
            session, errors = await self._sign_in(account, user_input[CONF_PASSWORD],
                                                  user_input[CONF_COUNTRY], None)
            if session is not None:
                return self.async_create_entry(
                    title=account, data={CONF_ACCOUNT: account,
                                         CONF_COUNTRY: user_input[CONF_COUNTRY],
                                         CONF_SESSION: session})
        defaults = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_ACCOUNT, default=defaults.get(CONF_ACCOUNT, "")): EMAIL_SELECTOR,
                vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                vol.Required(CONF_COUNTRY, default=defaults.get(CONF_COUNTRY, "IT")): COUNTRY_SELECTOR,
            }),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            session, errors = await self._sign_in(entry.data[CONF_ACCOUNT], user_input[CONF_PASSWORD],
                                                  entry.data[CONF_COUNTRY], entry.data.get(CONF_SESSION))
            if session is not None:
                return self.async_update_reload_and_abort(
                    entry, data={**entry.data, CONF_SESSION: session})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"account": entry.data[CONF_ACCOUNT]},
            errors=errors,
        )
