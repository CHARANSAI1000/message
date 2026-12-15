"""New-password screening. Never send the password or its full hash to a third party."""

import hashlib
import logging
import threading
import time
import unicodedata

import httpx

from app.core.config import settings
from app.core.exceptions import InvalidInput, ServiceUnavailable

log = logging.getLogger(__name__)

_COMMON = {
    "password", "password1", "password123", "qwerty123", "letmein123", "iloveyou123",
    "correct horse battery staple", "changeme123", "admin123", "welcome123", "foryou123",
}
_RANGE_URL = "https://api.pwnedpasswords.com/range/{}"
_RANGE_TTL_SECONDS = 3600
_RANGE_CACHE_LIMIT = 256
_range_cache: dict[str, tuple[float, frozenset[str]]] = {}
_cache_lock = threading.Lock()


def normalize_password(password: str) -> str:
    """Use the same canonical Unicode representation when setting and checking passwords."""
    return unicodedata.normalize("NFC", password)


def check_new_password(password: str, username: str = "") -> str:
    """Reject common, context-specific, or breached passwords and return normalized text."""
    value = normalize_password(password)
    lowered = value.casefold()
    if lowered in _COMMON:
        raise InvalidInput("That password is too common. Choose a different passphrase.", code="weak_password")
    if username and normalize_password(username).casefold() in lowered:
        raise InvalidInput("Your password must not include your username.", code="weak_password")
    if _is_breached(value):
        raise InvalidInput("That password has appeared in known data breaches. Choose a different one.",
                           code="breached_password")
    return value


def _is_breached(password: str) -> bool:
    # Automated integration tests do not make external network calls.
    if settings.environment.lower() == "test":
        return False
    digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()  # HIBP's range protocol uses SHA-1.
    prefix, suffix = digest[:5], digest[5:]
    try:
        return suffix in _range_suffixes(prefix)
    except (httpx.HTTPError, ValueError) as exc:
        if settings.is_production:
            log.warning("Password breach screening is unavailable (%s)", type(exc).__name__)
            raise ServiceUnavailable("Password safety checking is temporarily unavailable. Please try again.",
                                     code="password_check_unavailable") from exc
        log.warning("Password breach screening is unavailable in development")
        return False


def _range_suffixes(prefix: str) -> frozenset[str]:
    now = time.monotonic()
    with _cache_lock:
        cached = _range_cache.get(prefix)
        if cached and cached[0] > now:
            return cached[1]

    response = httpx.get(
        _RANGE_URL.format(prefix),
        headers={"Add-Padding": "true", "User-Agent": "ForYou-password-safety-check"},
        timeout=httpx.Timeout(3.0, connect=2.0),
    )
    response.raise_for_status()
    suffixes: set[str] = set()
    for line in response.text.splitlines():
        part = line.split(":", 1)
        if len(part) != 2 or len(part[0]) != 35 or any(c not in "0123456789ABCDEFabcdef" for c in part[0]):
            raise ValueError("Unexpected password range response")
        suffixes.add(part[0].upper())

    result = frozenset(suffixes)
    with _cache_lock:
        expired = [key for key, (expiry, _) in _range_cache.items() if expiry <= now]
        for key in expired:
            _range_cache.pop(key, None)
        if len(_range_cache) >= _RANGE_CACHE_LIMIT:
            oldest = min(_range_cache, key=lambda key: _range_cache[key][0])
            _range_cache.pop(oldest, None)
        _range_cache[prefix] = (now + _RANGE_TTL_SECONDS, result)
    return result
