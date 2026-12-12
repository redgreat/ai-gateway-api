import os
from dataclasses import dataclass, field
from hashlib import sha256
from time import monotonic

import httpx

from .metering import Rates


class Circuit:
    """Accessed only on the API event loop. Older requests cannot reset a tripped circuit."""

    def __init__(self):
        self.failures = 0
        self.retry_at = 0
        self.probing = False
        self.generation = 0

    def acquire(self):
        if self.probing or monotonic() < self.retry_at:
            return None
        self.probing = bool(self.retry_at)
        return self.generation

    def finish(self, generation, success):
        if generation != self.generation:
            return
        self.probing = False
        if success:
            self.failures = self.retry_at = 0
        elif success is False:
            self.failures += 1
            if self.failures >= 5:
                self.retry_at = monotonic() + 30
                self.generation += 1

    def status(self):
        remaining = max(0, self.retry_at - monotonic())
        return {"failures": self.failures, "retry_in_seconds": remaining, "probing": self.probing}


@dataclass(frozen=True)
class Channel:
    url: httpx.URL
    model: str
    secret: str = field(repr=False)
    rates: Rates | None
    circuit: Circuit = field(default_factory=Circuit)

    @property
    def config_id(self):
        return sha256(f"{self.url}\n{self.model}".encode()).hexdigest()

    @classmethod
    def load(cls, prefix):
        url = httpx.URL(os.environ[prefix + "URL"])
        if (
            not url.host
            or url.userinfo
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            raise ValueError("Invalid upstream URL")
        return cls(url, os.environ[prefix + "MODEL"], os.environ[prefix + "KEY"], Rates.load(prefix))


def load_channels(key, admin):
    channels = {"primary": Channel.load("UPSTREAM_")}
    if any("SECONDARY_" + field in os.environ for field in ("URL", "MODEL", "KEY")):
        channels["secondary"] = Channel.load("SECONDARY_")
    if key is None and not admin:
        raise ValueError("Set GATEWAY_KEY or GATEWAY_ADMIN_KEY")
    credentials = [c.secret for c in channels.values()]
    if key is not None:
        credentials.append(key)
    if admin is not None:
        credentials.append(admin)
    if len(set(credentials)) != len(credentials) or not all(
        v.strip() and v.isascii() and v.isprintable()
        for v in credentials + [c.model for c in channels.values()]
    ):
        raise ValueError("Invalid credentials or deployment")
    return channels
