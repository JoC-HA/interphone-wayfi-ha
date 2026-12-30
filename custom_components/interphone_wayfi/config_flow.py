"""Formulaire de configuration."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .cloud import CloudAuthError, CloudError, DeviceKeys, fetch_keys
from .const import (
    CONF_ACCOUNT,
    CONF_AUTH_CODE,
    CONF_DEVICE_ID,
    CONF_KEY,
    CONF_MODEL,
    CONF_PASSWORD_HASH,
    DOMAIN,
    PORT,
)
from .local import LocalError, read_video

_LOGGER = logging.getLogger(__name__)
_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class InterphoneConfigFlow(ConfigFlow, domain=DOMAIN):
    """Demande le compte et l'adresse, puis vérifie la lecture de la vidéo."""

    VERSION = 1

    async def _check(
        self, user_input: dict[str, Any], account: str, device_id: str | None = None
    ) -> tuple[dict[str, Any] | None, dict[str, str]]:
        # Seule l'empreinte du mot de passe est gardée : le cloud n'attend qu'elle.
        digest = hashlib.sha256(user_input[CONF_PASSWORD].encode()).hexdigest()
        host = user_input[CONF_HOST].strip()
        try:
            keys: DeviceKeys = await fetch_keys(
                async_create_clientsession(self.hass), account, digest, device_id
            )
            await read_video(host, PORT, keys.key, keys.auth_code, duration=0)
        except CloudAuthError:
            return None, {"base": "invalid_auth"}
        except CloudError as err:
            _LOGGER.warning("Cloud Fermax : %s", err)
            return None, {"base": "cloud_error"}
        except LocalError as err:
            _LOGGER.warning("Moniteur : %s", err)
            return None, {"base": "cannot_connect"}
        return {
            CONF_HOST: host,
            CONF_ACCOUNT: account,
            CONF_PASSWORD_HASH: digest,
            CONF_DEVICE_ID: keys.device_id,
            CONF_MODEL: keys.model,
            CONF_KEY: keys.key,
            CONF_AUTH_CODE: keys.auth_code,
        }, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Première configuration."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._check(
                user_input, user_input[CONF_ACCOUNT].strip()
            )
            if data:
                await self.async_set_unique_id(data[CONF_DEVICE_ID])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="Interphone vidéo", data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_ACCOUNT): str,
                vol.Required(CONF_PASSWORD): _PASSWORD,
                vol.Required(CONF_HOST): str,
            }
        )
        known = {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, known),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Le compte n'est plus accepté."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Demande de nouveau le mot de passe."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._check(
                {**user_input, CONF_HOST: entry.data[CONF_HOST]},
                entry.data[CONF_ACCOUNT],
                entry.data[CONF_DEVICE_ID],
            )
            if data:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            errors=errors,
        )
