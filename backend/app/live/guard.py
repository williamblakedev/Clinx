"""What keeps the public upload from being used up: a budget, a limit per visitor and a small puzzle for bots.

Visitor counts are in memory, so a restart forgets them. So is the budget, unless it is given a file that outlives the process.
The limit that always holds is the monthly one on the API key's own workspace, set in the Claude Console.
"""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ..pipeline.prompts.templates import SYSTEM_PROMPT
from ..pipeline.providers.anthropic_provider import FALLBACK_MODELS
from ..pipeline.providers.completion import cost_usd
from ..pipeline.providers.router import AllProvidersFailed, ModelRouter, ProviderChoice

PAUSE = 600  # seconds to stay closed after the account itself says no
MAX_OUTPUT = 16_000  # anthropic_provider's max_tokens


class LimitReached(AllProvidersFailed):
    """No more model calls. An AllProvidersFailed, so the pipeline stops instead of leaving a section empty."""


class Unfinished(AllProvidersFailed):
    """The reply was cut off or declined. Asking again would cost the same and end the same."""


class Budget:
    """Dollars spent today and this month (UTC). The most a call could cost is set aside before it is made."""

    def __init__(self, daily: float, monthly: float, clock: Callable[[], float] = time.time, file: str = ""):
        self.limits, self.clock, self.lock = {"day": daily, "month": monthly}, clock, threading.Lock()
        self.file = Path(file) if file else None
        self.spent: Counter = Counter(json.loads(self.file.read_text()) if self.file and self.file.exists() else {})
        self.closed_until = 0.0

    def _periods(self) -> dict[str, str]:
        now = time.gmtime(self.clock())
        return {"day": time.strftime("%Y-%m-%d", now), "month": time.strftime("%Y-%m", now)}

    def reached(self, more: float = 0.0) -> str | None:
        """The period whose limit `more` dollars would pass."""
        return next((name for name, key in self._periods().items() if self.spent[key] + more > self.limits[name]), None)

    def _add(self, keys: list[str], dollars: float) -> None:
        self.spent.update(dict.fromkeys(keys, dollars))
        if self.file:  # written before the call is made. If it can't be, there is no call
            part = self.file.with_suffix(".part")
            part.write_text(json.dumps(self.spent))
            os.replace(part, self.file)

    def pause(self) -> None:
        self.closed_until = self.clock() + PAUSE

    def paused(self) -> bool:
        return self.clock() < self.closed_until

    def set_aside(self, dollars: float) -> Callable[[float], None]:
        """Returns a function to call with what it really cost."""
        with self.lock:
            if self.paused():
                raise LimitReached("The account is closed for now")
            if period := self.reached(dollars):
                raise LimitReached(f"The {period}'s limit is reached")
            keys = list(self._periods().values())
            self._add(keys, dollars)

        def settle(cost: float) -> None:
            with self.lock:
                self._add(keys, cost - dollars)

        return settle


def account_says_no(exc: BaseException | None) -> bool:
    """No credit left, the workspace's monthly limit reached, or a key that doesn't work: no report can be read until that is fixed."""
    status = getattr(exc, "status_code", None)
    said = str(exc).lower()
    return status in (401, 402, 403) or (status in (400, 429) and ("credit balance" in said or "usage limits" in said))


def most(model: str, prompt: str) -> float:
    """The most one call could cost: a token is at least one byte. 1,000 more are for what the API adds around the messages."""
    cost = cost_usd(model, len((SYSTEM_PROMPT + prompt).encode("utf-8", "replace")) + 1_000, MAX_OUTPUT)
    if cost is None or model.startswith(FALLBACK_MODELS):  # a fallback can bill two models for one call
        raise ValueError(f"No price is known for {model}, so its spending can't be limited")
    return cost



def hide_from_other_processes() -> None:
    """Linux only: stops the process that opens strangers' files from reading the API key out of this one."""
    if sys.platform == "linux" and ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0):  # PR_SET_DUMPABLE
        raise OSError(ctypes.get_errno(), "prctl failed")


class MeteredRouter(ModelRouter):
    """One model, no retries, a fixed number of calls for each report, and never a call the budget can't cover."""

    def __init__(self, model: str, budget: Budget, max_calls: int, on_attempt, seconds: float = 180):
        self.costs: list[float | None] = []

        def attempt(info) -> None:
            self.costs.append(info.cost_usd)
            on_attempt(info)

        super().__init__([ProviderChoice("anthropic", model)], max_retries=0, on_attempt=attempt)
        self.model, self.budget, self.left = model, budget, max_calls
        self.ends = time.monotonic() + seconds

    def extract(self, user_content: str, **options) -> str:
        if self.left <= 0:
            raise LimitReached("This report needed too many calls")
        if time.monotonic() > self.ends:
            raise LimitReached("This report took too long")
        self.left -= 1
        aside = most(self.model, user_content)
        settle = self.budget.set_aside(aside)
        self.costs.clear()
        try:
            reply = super().extract(user_content, **options)
        except AllProvidersFailed as exc:
            if getattr(exc.__cause__, "status_code", None):  # answered with an error, which isn't billed
                settle(0.0)
            if account_says_no(exc.__cause__):
                self.budget.pause()
                raise LimitReached("The account is closed for now") from None
            raise  # no answer at all, such as a timeout: it may be billed, so it stays set aside
        settle(aside if self.costs[-1] is None else self.costs[-1])
        if not reply.strip():
            raise Unfinished("The reply was cut off or declined")
        return reply


class Visitors:
    """Counts by a keyed hash of the address. The key is new at every start and the address itself is never kept."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.key, self.clock, self.day, self.lock = secrets.token_bytes(32), clock, 0, threading.Lock()
        self.seen: Counter = Counter()

    def _who(self, address: str, what: str) -> bytes:
        try:
            ip = ipaddress.ip_address(address)
            if ip.version == 6:  # one household has a whole /64
                address = str(ipaddress.ip_network((ip, 64), strict=False))
        except ValueError:
            address = "unknown"
        return hmac.new(self.key, f"{what}:{address}".encode(), hashlib.sha256).digest()

    def allow(self, address: str, what: str, limit: int) -> bool:
        who = self._who(address, what)
        with self.lock:
            if (today := int(self.clock() // 86400)) != self.day:
                self.day = today
                self.seen.clear()
            if self.seen[who] >= limit:
                return False
            self.seen[who] += 1
            return True

    def give_back(self, address: str, what: str) -> None:
        with self.lock:
            self.seen[self._who(address, what)] -= 1


class Puzzle:
    """The browser has to find a number whose hash starts with zeros: about a second for a visitor, costly for a flood.

    No third-party check, so no cookies and nobody else learns who visited.
    """

    def __init__(self, bits: int = 16, lasts: int = 600, clock: Callable[[], float] = time.time):
        self.key, self.bits, self.lasts, self.clock, self.lock = secrets.token_bytes(32), bits, lasts, clock, threading.Lock()
        self.used: dict[str, float] = {}

    def _sign(self, puzzle: str) -> str:
        return hmac.new(self.key, puzzle.encode(), hashlib.sha256).hexdigest()

    def new(self) -> dict:
        puzzle = f"{secrets.token_hex(8)}.{int(self.clock()) + self.lasts}"
        return {"puzzle": f"{puzzle}.{self._sign(puzzle)}", "bits": self.bits}

    def solved(self, answer: str) -> bool:
        """Each puzzle works once."""
        parts = answer.split(".")
        if len(answer) > 200 or len(parts) != 4 or not parts[1].isdecimal():
            return False
        puzzle, now = f"{parts[0]}.{parts[1]}", self.clock()
        if not hmac.compare_digest(self._sign(puzzle).encode(), parts[2].encode()) or int(parts[1]) < now:
            return False
        if int.from_bytes(hashlib.sha256(answer.encode()).digest()) >> (256 - self.bits):
            return False
        with self.lock:
            self.used = {p: end for p, end in self.used.items() if end >= now}
            if puzzle in self.used:
                return False
            self.used[puzzle] = int(parts[1])
        return True
