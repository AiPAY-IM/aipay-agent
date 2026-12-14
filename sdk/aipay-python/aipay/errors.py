"""Every failure this package can raise, and what a caller should do about it.

The distinction that matters in an accounting job is *retryable* versus *a fact*:
a network blip must not be written into a ledger as a missing order, and a
`409` must not be retried until the process runs out of budget. `ApiError`
carries the server's own `code` so the caller never has to parse prose.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional


class AipayError(Exception):
    """Base class for everything raised by this package."""


class ApiError(AipayError):
    """The API answered with a non-2xx status.

    ``code`` is the server's machine-readable reason (``validation_failed``,
    ``rate_limited``, ``not_found``, …). ``details`` is the server's ``details``
    object, when it sent one; ``retry_after`` is the ``Retry-After`` header in
    seconds, when present.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: Optional[Mapping[str, Any]] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.details = dict(details or {})
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        """True when the same request may succeed later.

        ``408``/``429``/``5xx`` are worth another attempt; every other ``4xx``
        is a fact about the request, and retrying it only burns the rate limit.
        """
        return self.status in (408, 429) or self.status >= 500

    @property
    def rate_limited(self) -> bool:
        return self.status == 429


class TransportError(AipayError):
    """Nothing usable came back: DNS, TLS, connection reset, or a timeout.

    Always retryable, and never evidence that an order does not exist.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason

    @property
    def retryable(self) -> bool:
        return True


class WebhookError(AipayError):
    """The request is not a webhook this package is willing to hand to a handler."""


class WebhookSignatureError(WebhookError):
    """The HMAC does not match. A wrong secret, a re-serialised body, or a forgery."""


class WebhookTimestampError(WebhookError):
    """The signed timestamp is outside the accepted window (replay, or a wrong clock)."""

    def __init__(self, message: str, *, timestamp: Optional[int] = None, now: Optional[int] = None) -> None:
        super().__init__(message)
        self.timestamp = timestamp
        self.now = now


class WebhookPayloadError(WebhookError):
    """A correctly signed body that is not the JSON object AIPAY sends."""


class WebhookEventRejected(WebhookError):
    """A correctly signed event this endpoint does not accept.

    Only raised when the caller passed an explicit ``events`` allowlist. Without
    one, an unknown-but-signed event is returned and the handler decides.
    """


class AmountError(AipayError, ValueError):
    """An amount that cannot be represented exactly.

    Raised for floats, negative values, NaN/Infinity, scientific notation and
    more decimal places than the asset has. Never rounded silently: a rounded
    amount in a ledger is a wrong amount.
    """
