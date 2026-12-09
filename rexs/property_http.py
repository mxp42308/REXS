"""GET transport for configured property sources; Python 3.12+.

One client per long-lived event loop. A successful fetch is not proof of a
complete inventory scrape. Never pass blocked/failed content to the parser.
"""
from __future__ import annotations

import asyncio
import math
import random
import re
import time
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Literal, Sequence
from urllib.parse import urljoin, urlsplit

import httpx

State = Literal["ok", "blocked", "rate_limited", "failed", "redirect"]
RETRYABLE_HTTP = {429, 502, 503, 504}


@dataclass(frozen=True)
class FetchResult:
    url: str
    state: State
    status_code: int | None = None
    text: str = field(default="", repr=False)
    attempts: int = 0
    reason: str | None = None
    retry_at: float | None = None  # UNIX seconds; scheduler must honor this.
    redirect_url: str | None = None


@dataclass
class _HostState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_start: float = 0.0
    cooldown_until: float = 0.0
    cooldown_state: State = "failed"
    cooldown_reason: str = "cooldown"


@dataclass
class _Progress:
    attempts: int = 0
    status_code: int | None = None


def backoff_seconds(attempt: int) -> float:
    return min(30.0, 2.0 ** min(attempt, 5)) + random.uniform(0.0, 1.0)


def retry_after_seconds(value: str | None, *, now: float | None = None) -> float | None:
    """Read Retry-After seconds or HTTP-date. Invalid values use backoff."""
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        try:
            delay = float(value)
        except (ValueError, OverflowError):
            return None
        return delay if math.isfinite(delay) else None
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, dt.timestamp() - (time.time() if now is None else now))
    except (ValueError, TypeError, OverflowError):
        return None


def challenge_reason(headers: dict[str, str], text: str) -> str | None:
    """Cloudflare's documented signal, plus deliberately labeled heuristics."""
    headers = {k.lower(): v for k, v in headers.items()}
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return "cloudflare_challenge"
    lower = text[:100_000].lower()
    if "<title>just a moment...</title>" in lower and "/cdn-cgi/challenge-platform/" in lower:
        return "suspected_cloudflare_challenge"
    captcha_frame = re.search(
        r"""<iframe\b[^>]*\ssrc\s*=\s*["'](?:https:)?//(?:[a-z0-9-]+\.)*captcha-delivery\.com/""",
        lower,
    )
    if captcha_frame and re.search(r'verify (?:that )?you are human|security check|enable javascript and cookies', lower):
        return "suspected_datadome_challenge"
    return None


class PropertyHTTPClient:
    def __init__(
        self, *,
        min_interval: float = 2.0, max_attempts: int = 3,
        request_timeout: float = 15.0, total_timeout: float = 45.0,
        block_cooldown: float = 300.0, session=None,
    ):
        values = (min_interval, request_timeout, total_timeout, block_cooldown)
        if not all(math.isfinite(x) and x >= 0 for x in values):
            raise ValueError("Timeouts and intervals must be finite and nonnegative")
        if request_timeout == 0 or total_timeout == 0 or max_attempts < 1:
            raise ValueError("Timeouts and max_attempts must be positive")
        self.min_interval = min_interval
        self.max_attempts = max_attempts
        self.request_timeout = request_timeout
        self.total_timeout = total_timeout
        self.block_cooldown = block_cooldown
        self._hosts: dict[str, _HostState] = {}
        self._loop = None
        self._owns_session = session is None
        self._session = session

    async def __aenter__(self):
        self._loop = asyncio.get_running_loop()
        if self._session is None:
            self._session = httpx.AsyncClient(trust_env=False)
        return self

    async def __aexit__(self, *_):
        if self._owns_session and self._session is not None:
            await self._session.aclose()
        self._session = None

    def _defer(self, host: _HostState, delay: float, state: State, reason: str):
        host.cooldown_until = time.monotonic() + delay
        host.cooldown_state = state
        host.cooldown_reason = reason

    async def get(self, url: str, *, timeout: float | None = None) -> FetchResult:
        """Return redirects for identity verification; never follow them blindly."""
        if self._session is None or asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("Use async with; keep this client on its owning event loop")
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            raise ValueError("Expected a configured HTTP(S) source URL without credentials")
        # Host-wide throttling covers different ports/schemes for the same hostname.
        host = self._hosts.setdefault(parts.hostname.lower(), _HostState())
        progress = _Progress()
        budget = self.total_timeout if timeout is None else min(timeout, self.total_timeout)
        deadline = time.monotonic() + budget
        try:
            async with asyncio.timeout(budget):
                async with host.lock:
                    return await self._get_locked(url, host, progress, deadline)
        except TimeoutError:
            return FetchResult(url, "failed", progress.status_code,
                               attempts=progress.attempts, reason="active_budget_exhausted")

    async def _get_locked(self, url, host, progress, deadline):
        last_status = None
        for attempt in range(1, self.max_attempts + 1):
            now = time.monotonic()
            cooldown = max(0.0, host.cooldown_until - now)
            # A block opens the circuit immediately. Long rate limits are
            # returned to the scheduler instead of being truncated and retried.
            if cooldown and (host.cooldown_state == "blocked" or cooldown >= deadline - now):
                return FetchResult(
                    url, host.cooldown_state, status_code=last_status,
                    attempts=attempt - 1, reason=host.cooldown_reason,
                    retry_at=time.time() + cooldown,
                )
            wait = max(cooldown, host.next_start - now, 0.0)
            if wait:
                await asyncio.sleep(wait)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return FetchResult(url, "failed", attempts=attempt - 1, reason="active_budget_exhausted")
            host.next_start = time.monotonic() + self.min_interval
            progress.attempts = attempt
            progress.status_code = None
            try:
                response = await self._session.get(
                    url, follow_redirects=False,
                    timeout=min(self.request_timeout, remaining),
                )
            except httpx.RequestError as exc:
                reason = type(exc).__name__
                if not isinstance(exc, (httpx.TimeoutException, httpx.ReadError, httpx.WriteError)):
                    return FetchResult(url, "failed", attempts=attempt, reason=reason)
                state: State = "failed"
                retry_after = None
                last_status = None
            else:
                last_status = response.status_code
                progress.status_code = last_status
                headers = {k.lower(): v for k, v in response.headers.items()}
                reason = challenge_reason(headers, response.text)
                if reason or last_status in {401, 403}:
                    reason = reason or ("authentication_required" if last_status == 401 else "access_denied")
                    delay = max(self.block_cooldown, retry_after_seconds(headers.get("retry-after")) or 0)
                    self._defer(host, delay, "blocked", reason)
                    return FetchResult(url, "blocked", last_status, attempts=attempt,
                                       reason=reason, retry_at=time.time() + delay)
                if last_status == 200:
                    return FetchResult(url, "ok", last_status, response.text, attempt)
                if last_status in {301, 302, 303, 307, 308}:
                    location = headers.get("location")
                    return FetchResult(
                        url, "redirect" if location else "failed", last_status,
                        attempts=attempt, reason="verify_redirect" if location else "missing_location",
                        redirect_url=urljoin(url, location) if location else None,
                    )
                if last_status not in RETRYABLE_HTTP:
                    # Includes 204/206/304: none establishes a full new snapshot.
                    return FetchResult(url, "failed", last_status, attempts=attempt,
                                       reason=f"unexpected_http_{last_status}")
                state = "rate_limited" if last_status == 429 else "failed"
                reason = f"http_{last_status}"
                retry_after = retry_after_seconds(headers.get("retry-after"))
            backoff = backoff_seconds(attempt)
            delay = max(backoff, retry_after or 0.0)
            self._defer(host, delay, state, reason)
            if attempt == self.max_attempts or delay >= deadline - time.monotonic():
                return FetchResult(url, state, last_status, attempts=attempt,
                                   reason=reason, retry_at=time.time() + delay)
        raise AssertionError("Unreachable")


def can_replace_inventory(
    required_fetches: Sequence[FetchResult], *, identity_verified: bool,
    extraction_valid: bool, all_pages_visited: bool,
) -> bool:
    """A parser returning [] by itself is NOT evidence of empty inventory.

For an empty snapshot, extraction_valid requires a verified provider empty
state or validated API response. Count only required inventory reads here.
"""
    return bool(required_fetches) and all(
        result.state == "ok" for result in required_fetches
    ) and identity_verified and extraction_valid and all_pages_visited
