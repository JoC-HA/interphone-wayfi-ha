"""Récupère auprès du cloud Fermax la clé qui sert ensuite à lire la vidéo en local."""

from __future__ import annotations

import re
from dataclasses import dataclass
from xml.sax.saxutils import escape, unescape

import aiohttp

_APP = (
    "<client><app>2021</app><id>003-2021-hacamera01</id>"
    "<oem>G0021</oem><type>3</type></client>"
)
_CLASS = "com.quvii.qvweb.userauth.bean.request."
_REGIONS = range(1, 10)
_SERVERS = (8, 5, 4, 1)
_BAD_LOGIN = "100100003"
_WRONG_REGION = "100101000"
_TIMEOUT = aiohttp.ClientTimeout(total=20)


class CloudError(Exception):
    """Le cloud n'a pas répondu comme prévu."""


class CloudAuthError(CloudError):
    """Compte ou mot de passe refusé."""


@dataclass
class DeviceKeys:
    """Ce qu'il faut pour parler au moniteur en local."""

    device_id: str
    model: str
    key: str
    auth_code: str


def _tag(xml: str, name: str) -> str:
    match = re.search(rf"<{name}>([^<]*)</{name}>", xml)
    return unescape(match.group(1).strip()) if match else ""


async def _post(
    session: aiohttp.ClientSession,
    url: str,
    content_class: str,
    fields: str,
    command: str,
    seq: int,
    sid: str = "",
) -> str:
    tail = (
        f"<session>{escape(sid)}</session>"
        if sid
        else "<user-data></user-data><version>v1.13</version>"
    )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?><envelope>'
        f'<content class="{_CLASS}{content_class}">{fields}</content>'
        f"<header>{_APP}<command>{command}</command><flag>tdkcloud</flag>"
        f"<seq>{seq}</seq>{tail}</header></envelope>"
    )
    async with session.post(
        url,
        data=body.encode(),
        headers={"Content-Type": "application/xml", "User-Agent": "okhttp/4.9.1"},
        timeout=_TIMEOUT,
    ) as resp:
        return await resp.text()


async def _login(
    session: aiohttp.ClientSession, account: str, password_hash: str
) -> tuple[str, str]:
    """Trouve le serveur du compte ; renvoie son adresse et la session."""
    for region in _REGIONS:
        for server in _SERVERS:
            url = f"https://r{region}-{server}-sec.qvcloud.net/auth/user?jus_duplex=up"
            fields = (
                f"<account>{escape(account)}</account><auth-code></auth-code>"
                f"<ip-region-id>{region}</ip-region-id>"
                f"<password>{password_hash}</password><auth-type>0</auth-type>"
            )
            try:
                xml = await _post(session, url, "LoginReqContent", fields, "login", 1)
            except (aiohttp.ClientError, TimeoutError):
                continue
            if match := re.search(r"<session>\s*<id>([^<]+)</id>", xml):
                return url, match.group(1)
            result = _tag(xml, "result")
            if result == _BAD_LOGIN:
                raise CloudAuthError("compte ou mot de passe refusé")
            if result == _WRONG_REGION:
                break
            raise CloudError(f"connexion refusée (code {result or 'inconnu'})")
    raise CloudError("aucun serveur n'a accepté le compte")


async def fetch_keys(
    session: aiohttp.ClientSession,
    account: str,
    password_hash: str,
    device_id: str | None = None,
) -> DeviceKeys:
    """Se connecte et renvoie les clés du moniteur (le premier par défaut)."""
    try:
        url, sid = await _login(session, account, password_hash)
        xml = await _post(
            session,
            url,
            "DevListReqContent",
            "<count>128</count><filter></filter>"
            "<manual-accept-device-share>1</manual-accept-device-share>"
            "<order>0</order><owner></owner><page>0</page>",
            "get-device-list",
            2,
            sid,
        )
        devices = re.findall(r"<device>(.*?)</device>", xml, re.DOTALL)
        device = next(
            (d for d in devices if not device_id or _tag(d, "id") == device_id), None
        )
        if device is None:
            raise CloudError("aucun moniteur sur ce compte")
        found = _tag(device, "id")
        xml = await _post(
            session,
            url,
            "DevDynamicPwdGetReqContent",
            f"<device-id>{escape(found)}</device-id>",
            "get-device-token",
            3,
            sid,
        )
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CloudError(f"cloud injoignable ({type(err).__name__})") from None
    key = _tag(xml, "data-encode-key")
    code = _tag(xml, "auth-code") or _tag(device, "out-auth-code")
    if len(key.encode()) != 32 or not code:
        raise CloudError("clé vidéo absente de la réponse")
    return DeviceKeys(found, _tag(device, "model"), key, code)
