"""Login safety helpers (BP07): where a login may send the browser next, and
how many wrong passwords are processed before a wait.

Both are deliberately small and have no storage of their own: counts live in
this process, which is sound while the app runs as one process (see the
Dockerfile). Before a second web process is added they must move to
PostgreSQL. A restart clears them.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import OrderedDict
from typing import Callable
from urllib.parse import unquote, urlsplit


def safe_next(value: str | None) -> str | None:
    """`value` if it is a plain path on this site, else None (the caller then
    uses its normal destination). Refuses anything a browser could read as
    another site: a scheme or host, `//`, backslashes, control characters,
    and percent-encoded forms of those in the path."""
    if not value or not value.startswith("/") or len(value) > 2000:
        return None
    path = value.split("?", 1)[0].split("#", 1)[0]
    for _ in range(3):  # encoded, and doubly encoded, forms
        if path.startswith("//") or "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
            return None
        path = unquote(path)
    if "\\" in value or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    return value if not parts.scheme and not parts.netloc else None


WINDOW_SECONDS = 15 * 60
WAIT_SECONDS = 15 * 60
ACCOUNT_AND_ADDRESS_LIMIT = 5
ACCOUNT_LIMIT = 30
ADDRESS_LIMIT = 50


class _Entry:
    __slots__ = ("times", "announced")

    def __init__(self) -> None:
        self.times: list[float] = []
        self.announced = False


class LoginLimiter:
    """Failed logins per account+address, per account, and per address.

    An attempt is counted before the password is checked and taken back if it
    was right, so a burst of simultaneous guesses cannot slip past a limit.
    Once a limit is reached, the wait runs from the last counted attempt;
    refused attempts do not extend it. Names are held only as hashes, and
    `max_keys` bounds memory by dropping the oldest entries."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, max_keys: int = 20_000) -> None:
        self._clock, self._max_keys = clock, max_keys
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    @staticmethod
    def _keys(realm: str, account: str, address: str) -> list[tuple[str, int]]:
        who = hashlib.sha256(account.strip().lower().encode("utf-8", "replace")).hexdigest()[:32]
        return [(f"{realm}|account and address|{who}|{address}", ACCOUNT_AND_ADDRESS_LIMIT),
                (f"{realm}|account|{who}", ACCOUNT_LIMIT),
                (f"{realm}|address|{address}", ADDRESS_LIMIT)]

    def attempt(self, realm: str, account: str, address: str) -> int:
        """0 when the password may be checked (the attempt is now counted),
        otherwise the seconds still to wait."""
        now, keys = self._clock(), self._keys(realm, account, address)
        with self._lock:
            wait = 0.0
            for key, limit in keys:
                entry = self._entries.get(key)
                if entry is None:
                    continue
                if len(entry.times) >= limit:
                    left = entry.times[-1] + WAIT_SECONDS - now
                    if left > 0:
                        wait = max(wait, left)
                    else:
                        del self._entries[key]
                else:
                    entry.times = [t for t in entry.times if now - t < WINDOW_SECONDS]
            if wait:
                return math.ceil(wait)
            for key, _ in keys:
                entry = self._entries.pop(key, None) or _Entry()
                entry.times.append(now)
                self._entries[key] = entry
            while len(self._entries) > self._max_keys:
                self._entries.popitem(last=False)
        return 0

    def failed(self, realm: str, account: str, address: str) -> list[str]:
        """Call after a wrong password. Returns the limits whose wait has just
        begun, each exactly once, so the caller can audit them."""
        began = []
        with self._lock:
            for key, limit in self._keys(realm, account, address):
                entry = self._entries.get(key)
                if entry is not None and len(entry.times) >= limit and not entry.announced:
                    entry.announced = True
                    began.append(key.split("|")[1])
        return began

    def succeeded(self, realm: str, account: str, address: str) -> None:
        """A correct password clears that account's count for that address and
        takes this attempt back from the two wider counts."""
        with self._lock:
            both, *wider = (key for key, _ in self._keys(realm, account, address))
            self._entries.pop(both, None)
            for key in wider:
                entry = self._entries.get(key)
                if entry is not None:
                    entry.times = entry.times[:-1]
                    if not entry.times:
                        del self._entries[key]
