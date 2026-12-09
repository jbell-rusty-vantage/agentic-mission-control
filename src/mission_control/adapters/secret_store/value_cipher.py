"""`ValueCipher` (10, 7.5): the one module that holds the installation's secrets key.

The key file of `MC_SECRETS_KEY_FILE` is JSON with exactly `key_id` (text) and `key` (32 bytes,
base64). It is refused unless its path is absolute and, on POSIX, private to its owner, by 01's
rule for the object storage key file; a path under `/run/secrets/` is the engine's own mount and
passes. A value is sealed with AES-256-GCM: the nonce, then the ciphertext and its tag, the
associated data `<tenant id>\n<name>`, so a sealed value moved to another row does not open.
No error of this module carries a byte of a value or of the key.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import secrets
from collections.abc import Callable
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.application.ports.secret_store_port import CipherFailed

NONCE_BYTES = 12
KEY_BYTES = 32


class KeyFileRefused(Exception):
    """The key file is missing, not private, or not of its form; the text names only the reason."""


def mint_key_file_text() -> str:
    """A new key file's text: a key from the operating system's source and its id, the first 16
    hexadecimal characters of the key's SHA-256. For `./dev up` and the installer."""
    key = secrets.token_bytes(KEY_BYTES)
    return json.dumps(
        {"key_id": hashlib.sha256(key).hexdigest()[:16], "key": base64.b64encode(key).decode()}
    )


def _read_key(key_file: Path) -> tuple[str, bytes]:
    if not key_file.is_absolute():
        raise KeyFileRefused("relative path")
    try:
        with key_file.open(encoding="utf-8") as stream:
            if (
                os.name == "posix"
                and not str(key_file).startswith("/run/secrets/")
                and os.fstat(stream.fileno()).st_mode & 0o077
            ):
                raise KeyFileRefused("permissions")
            document = json.load(stream)
    except OSError:
        raise KeyFileRefused("unreadable") from None
    except ValueError:
        raise KeyFileRefused("not json") from None
    if not isinstance(document, dict) or set(document) != {"key_id", "key"}:
        raise KeyFileRefused("fields")
    key_id, encoded = document["key_id"], document["key"]
    if (
        not isinstance(key_id, str)
        or not key_id
        or len(key_id) > 64
        or not isinstance(encoded, str)
    ):
        raise KeyFileRefused("fields")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise KeyFileRefused("key") from None
    if len(key) != KEY_BYTES:
        raise KeyFileRefused("key")
    return key_id, key


class ValueCipher:
    def __init__(
        self, key_file: Path, new_nonce: Callable[[], bytes] = lambda: os.urandom(NONCE_BYTES)
    ) -> None:
        self._key_id, key = _read_key(key_file)
        self._aead = AESGCM(key)
        self._new_nonce = new_nonce

    @property
    def key_id(self) -> str:
        return self._key_id

    @staticmethod
    def _associated(scope: Scope, name: str) -> bytes:
        return f"{str(scope.tenant).lower()}\n{name}".encode()

    def seal(self, scope: Scope, name: str, value: str) -> tuple[bytes, str]:
        nonce = self._new_nonce()
        if len(nonce) != NONCE_BYTES:
            raise CipherFailed("nonce")
        sealed = self._aead.encrypt(nonce, value.encode("utf-8"), self._associated(scope, name))
        return nonce + sealed, self._key_id

    def open(self, scope: Scope, name: str, sealed: bytes, key_id: str) -> str:
        if key_id != self._key_id:
            raise CipherFailed("key_id")
        if len(sealed) < NONCE_BYTES + 16:
            raise CipherFailed("length")
        try:
            plain = self._aead.decrypt(
                sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], self._associated(scope, name)
            )
        except InvalidTag:
            raise CipherFailed("tag") from None
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError:
            raise CipherFailed("text") from None
