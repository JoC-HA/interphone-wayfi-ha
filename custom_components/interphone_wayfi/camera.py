"""Entité caméra : une image fraîche à chaque demande, rien le reste du temps."""

from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.components.camera import Camera
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .cloud import CloudAuthError, CloudError, fetch_keys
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
from .local import KeyRefused, LocalError, read_video, to_jpeg

_LOGGER = logging.getLogger(__name__)

# Les tableaux redemandent l'image en boucle : on ne rouvre pas la vidéo
# plus d'une fois par intervalle.
_FRESH = 5.0
# Une clé refusée n'est redemandée au cloud qu'une fois par heure au plus.
_KEY_RETRY = 3600.0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add) -> None:
    """Ajoute la caméra du moniteur."""
    add([InterphoneCamera(entry)])


class InterphoneCamera(Camera):
    """Caméra de la platine de rue."""

    _attr_has_entity_name = True
    _attr_name = "Caméra"
    _attr_brand = "Fermax"
    _attr_frame_interval = _FRESH

    def __init__(self, entry: ConfigEntry) -> None:
        """Prépare la caméra, sans contacter le moniteur."""
        super().__init__()
        self._entry = entry
        self._attr_model = entry.data.get(CONF_MODEL) or None
        self._attr_unique_id = f"{entry.data[CONF_DEVICE_ID]}_camera"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.data[CONF_DEVICE_ID])},
            name="Interphone vidéo",
            manufacturer="Fermax",
            model=self._attr_model,
        )
        self._lock = asyncio.Lock()
        self._image: bytes | None = None
        self._taken = 0.0
        self._key_asked: float | None = None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Lit une image. Renvoie None en cas d'échec, jamais une vieille image."""
        async with self._lock:
            if self._image and time.monotonic() - self._taken < _FRESH:
                return self._image
            self._image = None
            try:
                video = await self._read()
                self._image = await to_jpeg(
                    get_ffmpeg_manager(self.hass).binary, video
                )
            except LocalError as err:
                _LOGGER.warning("Image de l'interphone indisponible : %s", err)
                return None
            self._taken = time.monotonic()
            return self._image

    async def _read(self) -> bytes:
        data = self._entry.data
        try:
            return await read_video(
                data[CONF_HOST], PORT, data[CONF_KEY], data[CONF_AUTH_CODE]
            )
        except KeyRefused:
            now = time.monotonic()
            if self._key_asked is not None and now - self._key_asked < _KEY_RETRY:
                raise
            self._key_asked = now
            await self._renew_key()
        data = self._entry.data
        return await read_video(
            data[CONF_HOST], PORT, data[CONF_KEY], data[CONF_AUTH_CODE]
        )

    async def _renew_key(self) -> None:
        data = self._entry.data
        try:
            keys = await fetch_keys(
                async_create_clientsession(self.hass),
                data[CONF_ACCOUNT],
                data[CONF_PASSWORD_HASH],
                data[CONF_DEVICE_ID],
            )
        except CloudAuthError as err:
            self._entry.async_start_reauth(self.hass)
            raise LocalError("clé refusée et compte à reconnecter") from err
        except CloudError as err:
            raise LocalError(f"clé refusée, renouvellement impossible : {err}") from err
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={**data, CONF_KEY: keys.key, CONF_AUTH_CODE: keys.auth_code},
        )
