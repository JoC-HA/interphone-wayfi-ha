"""Lecture de la caméra sur le réseau local (port 34567).

Ce module ne sait faire que deux choses : demander la vidéo et raccrocher.
Il ne contient volontairement aucune commande d'ouverture.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import struct
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_IV = b"0" * 16
_MAX_PACKET = 5 * 1024 * 1024
_HELLO = b"\xa9" + bytes(31)
_VIDEO = (0xE0, 0xE1, 0xE9, 0xEA)
_TYPE_PLAY = 0x01
_TYPE_CONTROL = 0xFE
_CONTROL_HANGUP = 1


class LocalError(Exception):
    """Le moniteur est injoignable, occupé ou muet."""


class KeyRefused(LocalError):
    """Contact établi, mais pas d'image lisible : la clé n'est peut-être plus bonne."""


def _crypt(key: bytes, data: bytes, encrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(_IV))
    ctx = cipher.encryptor() if encrypt else cipher.decryptor()
    return ctx.update(data) + ctx.finalize()


def _packet(key: bytes, kind: int, body: bytes, flags: bytes) -> bytes:
    size = -(-(len(body) + 32) // 16) * 16
    head = struct.pack("<BQHH", kind, int(time.time()), size, len(body)) + flags
    head = head.ljust(32, b"\0")
    clear = (body + hashlib.sha256(head + body).digest()).ljust(size, b"\0")
    return _crypt(key, head, True) + _crypt(key, clear, True)


async def _read_packet(
    reader: asyncio.StreamReader, key: bytes
) -> tuple[bool, bytes]:
    head = _crypt(key, await reader.readexactly(32), False)
    kind = head[0]
    media = 0xA0 <= kind <= 0xA3
    if not media and kind not in (0x00, _TYPE_PLAY, 0xA9, _TYPE_CONTROL):
        raise KeyRefused(f"paquet illisible (type {kind:#04x})")
    (prefix,) = struct.unpack_from("<H", head, 9)
    size = struct.unpack_from("<I", head, 11)[0] if media else prefix
    if size > _MAX_PACKET:
        raise KeyRefused("taille de paquet invalide")
    body = await reader.readexactly(size) if size else b""
    # Seul le début d'un paquet vidéo est chiffré ; la suite est en clair.
    if media and 0 < prefix <= size and prefix % 16 == 0:
        body = _crypt(key, body[:prefix], False) + body[prefix:]
    return media, body


def _is_block(data: bytes, pos: int = 0) -> bool:
    return (
        len(data) >= pos + 20
        and data[pos : pos + 3] == b"\0\0\1"
        and 0xE0 <= data[pos + 3] <= 0xEA
    )


def _split(data: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    """Découpe en blocs (type, contenu) ; renvoie aussi le bloc inachevé."""
    blocks = []
    pos = 0
    while _is_block(data, pos):
        (length,) = struct.unpack_from("<I", data, pos + 4)
        end = pos + 20 + length
        if length > _MAX_PACKET:
            break
        if end > len(data):
            return blocks, data[pos:]
        blocks.append((data[pos + 3], data[pos + 20 : end]))
        pos = end
    return blocks, b""


def _has_keyframe(frame: bytes) -> bool:
    pos = frame.find(b"\0\0\1")
    while 0 <= pos < len(frame) - 3:
        if frame[pos + 3] & 0x1F == 5:
            return True
        pos = frame.find(b"\0\0\1", pos + 3)
    return False


async def _collect(
    host: str, port: int, key: bytes, password: str, duration: float, state: dict
) -> bytes:
    reader, writer = await asyncio.open_connection(host, port)
    greeted = False
    try:
        writer.write(_HELLO)
        hello = await reader.readexactly(32)
        if hello[0] != 0xA9 or hello[9] != 0:
            raise LocalError(f"moniteur occupé (statut {hello[9]})")
        greeted = state["greeted"] = True
        target = f"adminapp2&&{password}\0/mode=real&idc=1&ids=1&ap=2\0"
        writer.write(_packet(key, _TYPE_PLAY, target.encode(), bytes((1, 0, 1, 0))))
        video: list[bytes] = []
        pending = b""
        end = None
        loop = asyncio.get_running_loop()
        while end is None or loop.time() < end:
            media, body = await _read_packet(reader, key)
            if not media:
                continue
            if pending and not _is_block(body):
                body = pending + body
            blocks, pending = _split(body)
            for kind, frame in blocks:
                if kind not in _VIDEO:
                    continue
                if not video:
                    if not _has_keyframe(frame):
                        continue
                    state["video"] = True
                    end = loop.time() + duration
                video.append(frame)
        return b"".join(video)
    finally:
        if greeted:
            # Raccrocher proprement, sinon le moniteur peut rester occupé.
            with contextlib.suppress(OSError, TimeoutError):
                writer.write(
                    _packet(key, _TYPE_CONTROL, b"\0", bytes((_CONTROL_HANGUP,)))
                )
                await asyncio.wait_for(writer.drain(), 2)
                await asyncio.sleep(0.3)
        writer.close()
        with contextlib.suppress(OSError, TimeoutError):
            await asyncio.wait_for(writer.wait_closed(), 2)


async def read_video(
    host: str,
    port: int,
    key: str,
    auth_code: str,
    duration: float = 1.0,
    timeout: float = 12.0,
) -> bytes:
    """Renvoie environ `duration` secondes de H.264, à partir d'une image complète."""
    password = auth_code
    if len(password) < 64:
        password = hashlib.sha256(password.encode()).hexdigest()
    state: dict[str, bool] = {}

    def failure(text: str) -> LocalError:
        no_video = "greeted" in state and "video" not in state
        return (KeyRefused if no_video else LocalError)(text)

    try:
        async with asyncio.timeout(timeout):
            return await _collect(host, port, key.encode(), password, duration, state)
    except TimeoutError:
        raise failure("le moniteur n'a pas envoyé d'image à temps") from None
    except asyncio.IncompleteReadError:
        raise failure("connexion fermée par le moniteur") from None
    except OSError as err:
        raise LocalError(f"moniteur injoignable ({type(err).__name__})") from None


async def to_jpeg(ffmpeg: str, video: bytes, timeout: float = 15.0) -> bytes:
    """Décode la vidéo et renvoie la dernière image en JPEG."""
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "h264", "-i", "pipe:0",
        "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    try:
        out, _ = await asyncio.wait_for(proc.communicate(video), timeout)
    except BaseException as err:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        if isinstance(err, TimeoutError):
            raise LocalError("décodage de l'image trop long") from None
        raise
    start = out.rfind(b"\xff\xd8\xff")
    if start < 0:
        raise LocalError("image illisible")
    return out[start:]
