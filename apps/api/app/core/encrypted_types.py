"""SQLAlchemy column types that encrypt on write and decrypt on read (see app/core/crypto.py).

Use like:  email: Mapped[str | None] = mapped_column(EncryptedText("users.email"))
The code keeps working with plain str/bytes/float; only the database holds ciphertext.
Encrypted columns can't be searched, sorted or range-checked in SQL — use a blind index for exact
lookups and do sorting/validation in Python.
"""

import struct

from sqlalchemy import LargeBinary
from sqlalchemy.types import TypeDecorator

from app.core import crypto


class _Encrypted(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def __init__(self, context: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.context = context

    def to_bytes(self, value) -> bytes:  # pragma: no cover - overridden
        raise NotImplementedError

    def from_bytes(self, data: bytes):  # pragma: no cover - overridden
        raise NotImplementedError

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return crypto.encrypt(self.to_bytes(value), self.context)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return self.from_bytes(crypto.decrypt(bytes(value), self.context))


class EncryptedText(_Encrypted):
    cache_ok = True  # SQLAlchemy requires this on every subclass (cache key includes `context`)

    def to_bytes(self, value: str) -> bytes:
        return value.encode()

    def from_bytes(self, data: bytes) -> str:
        return data.decode()


class EncryptedBytes(_Encrypted):
    cache_ok = True  # SQLAlchemy requires this on every subclass (cache key includes `context`)

    def to_bytes(self, value: bytes) -> bytes:
        return bytes(value)

    def from_bytes(self, data: bytes) -> bytes:
        return data


class EncryptedFloat(_Encrypted):
    cache_ok = True  # SQLAlchemy requires this on every subclass (cache key includes `context`)

    def to_bytes(self, value: float) -> bytes:
        return struct.pack(">d", float(value))

    def from_bytes(self, data: bytes) -> float:
        return struct.unpack(">d", data)[0]


ENCRYPTED_TYPES = (EncryptedText, EncryptedBytes, EncryptedFloat)
