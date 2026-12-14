"""Verify an AIPAY webhook and hand the caller a parsed, typed event.

The signature covers the **raw request body**, not a re-serialised object: reading
JSON and dumping it again changes the bytes and the HMAC no longer matches. Pass
exactly what arrived (``request.body`` in Flask/Django, ``environ['wsgi.input']``
in WSGI, the raw bytes in a Lambda handler).

    from aipay import verify_webhook

    event = verify_webhook(request.headers, request.body, secret)
    if event.is_test:
        return "ok", 200                      # a console probe, never a sale
    if event.name == "order.confirmed":
        fulfil(event.order["reference"])

Two things this module deliberately does **not** do: compare timestamps with the
local clock only (both directions are bounded), and treat a verified event as
permission to move money (a forged *merchant* is not the threat — a replayed or
mis-read event is).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, Mapping, Optional, Union

from .amounts import parse_amount
from .errors import (
    WebhookError,
    WebhookEventRejected,
    WebhookPayloadError,
    WebhookSignatureError,
    WebhookTimestampError,
)

__all__ = [
    "CONTRACT_EVENTS",
    "Event",
    "SIGNATURE_HEADER",
    "TIMESTAMP_HEADER",
    "sign",
    "verify_webhook",
]

SIGNATURE_HEADER = "x-aipay-signature"
TIMESTAMP_HEADER = "x-aipay-timestamp"
DELIVERY_HEADER = "x-aipay-delivery"
ATTEMPT_HEADER = "x-aipay-attempt"
EVENT_HEADER = "x-aipay-event"

CONTRACT_EVENTS = ("order.confirmed", "order.expired", "order.cancelled")

DEFAULT_TOLERANCE_SECONDS = 300
DEFAULT_FUTURE_SKEW_SECONDS = 60

Headers = Union[Mapping[str, str], Iterable[tuple]]


def _lower_headers(headers: Headers) -> Dict[str, str]:
    if headers is None:
        return {}
    items = getattr(headers, "items", None)
    if callable(items):
        try:
            return {str(key).lower(): str(value) for key, value in items()}
        except TypeError:  # pragma: no cover - exotic mapping
            pass
    try:
        return {str(key).lower(): str(value) for key, value in headers}  # type: ignore[union-attr]
    except (TypeError, ValueError) as error:  # pragma: no cover - misuse
        raise WebhookError("headers must be a mapping of header names to values") from error


def sign(secret: Union[str, bytes], timestamp: Union[int, str], raw_body: Union[bytes, str]) -> str:
    """The ``X-AIPAY-Signature`` value for a body, as AIPAY computes it.

    Exposed because a receiver needs it in its own tests — and because the
    verifier itself must be built from the same primitive it checks.
    """
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    body = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    digest = hmac.new(key, f"{timestamp}.".encode("utf-8") + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@dataclass(frozen=True)
class Event:
    """A verified AIPAY webhook.

    ``payload`` is the parsed JSON; ``raw_body`` is kept so a receiver can archive
    exactly what was signed. ``delivery_id`` is the idempotency key: retries and
    an operator-triggered replay reuse it, so one delivery id must be processed
    once.
    """

    name: str
    payload: Dict[str, Any]
    delivery_id: Optional[str]
    attempt: Optional[int]
    timestamp: int
    raw_body: bytes
    headers: Mapping[str, str]

    @property
    def is_test(self) -> bool:
        """True for a console self-test: no order exists behind it."""
        return self.payload.get("test") is True

    @property
    def order(self) -> Optional[Dict[str, Any]]:
        value = self.payload.get("order")
        return value if isinstance(value, dict) else None

    @property
    def payout(self) -> Optional[Dict[str, Any]]:
        value = self.payload.get("payout")
        return value if isinstance(value, dict) else None

    @property
    def reference(self) -> Optional[str]:
        """The order or payout reference the event is about, when there is one."""
        for container in (self.order, self.payout):
            if container and isinstance(container.get("reference"), str):
                return container["reference"]
        return None

    @property
    def merchant(self) -> Optional[Dict[str, Any]]:
        value = self.payload.get("merchant")
        return value if isinstance(value, dict) else None

    def amount(self) -> Optional[Decimal]:
        """The event's amount in human units, exact, or ``None`` when absent.

        Never a float: the payload's ``amount`` is already a decimal string, and
        a payout carries ``amountBaseUnits`` with ``decimals`` as the authority.
        """
        container = self.order or self.payout
        if not container:
            return None
        if isinstance(container.get("amount"), str) and container["amount"].strip():
            return parse_amount(container["amount"])
        base = container.get("amountBaseUnits")
        decimals = container.get("decimals")
        if isinstance(base, str) and isinstance(decimals, int):
            from .amounts import from_base_units

            return from_base_units(base, decimals)
        return None


def verify_webhook(
    headers: Headers,
    raw_body: Union[bytes, str],
    secret: Union[str, bytes],
    *,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    future_skew_seconds: int = DEFAULT_FUTURE_SKEW_SECONDS,
    now: Optional[int] = None,
    events: Optional[Iterable[str]] = None,
) -> Event:
    """Verify a webhook and return it, or raise a :class:`WebhookError`.

    ``events`` optionally restricts the accepted names; by default any signed
    event is returned (including ``webhook.test``, which :attr:`Event.is_test`
    marks). Switch on :attr:`Event.name` and ignore what you do not understand —
    rejecting an unknown-but-genuinely-signed event only breaks delivery on the
    day AIPAY adds one.
    """
    if not secret:
        raise WebhookError("a webhook secret is required")
    body = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    if not isinstance(body, (bytes, bytearray)):
        raise WebhookError("raw_body must be bytes (the exact request body)")

    lower = _lower_headers(headers)
    provided = (lower.get(SIGNATURE_HEADER) or "").strip()
    raw_timestamp = (lower.get(TIMESTAMP_HEADER) or "").strip()
    if not provided or not raw_timestamp:
        missing = SIGNATURE_HEADER if not provided else TIMESTAMP_HEADER
        raise WebhookSignatureError(f"missing {missing} header")
    if not provided.startswith("sha256="):
        raise WebhookSignatureError("X-AIPAY-Signature must be sha256=<hex>")

    try:
        timestamp = int(raw_timestamp)
    except ValueError as error:
        raise WebhookTimestampError("X-AIPAY-Timestamp must be unix seconds") from error

    expected = sign(secret, timestamp, bytes(body))
    if not hmac.compare_digest(expected, provided):
        raise WebhookSignatureError(
            "signature does not match: check the secret and that the raw body was signed, not re-serialised JSON"
        )

    current = int(time.time()) if now is None else int(now)
    age = current - timestamp
    if age > tolerance_seconds:
        raise WebhookTimestampError(
            f"timestamp is {age}s old (limit {tolerance_seconds}s)",
            timestamp=timestamp,
            now=current,
        )
    if -age > future_skew_seconds:
        raise WebhookTimestampError(
            f"timestamp is {abs(age)}s in the future (limit {future_skew_seconds}s)",
            timestamp=timestamp,
            now=current,
        )

    try:
        payload = json.loads(bytes(body).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise WebhookPayloadError("body is not UTF-8 JSON") from error
    if not isinstance(payload, dict):
        raise WebhookPayloadError("body is not a JSON object")

    name = payload.get("event")
    if not isinstance(name, str) or not name:
        name = (lower.get(EVENT_HEADER) or "").strip()
    if not isinstance(name, str) or not name:
        raise WebhookPayloadError("payload has no event name")
    if events is not None and name not in set(events):
        raise WebhookEventRejected(f"event {name!r} is not accepted by this endpoint")

    delivery = payload.get("delivery")
    delivery_id: Optional[str] = None
    attempt: Optional[int] = None
    if isinstance(delivery, dict):
        if delivery.get("id") is not None:
            delivery_id = str(delivery["id"])
        if isinstance(delivery.get("attempt"), int):
            attempt = delivery["attempt"]
    if delivery_id is None:
        delivery_id = (lower.get(DELIVERY_HEADER) or "").strip() or None
    if attempt is None:
        raw_attempt = (lower.get(ATTEMPT_HEADER) or "").strip()
        attempt = int(raw_attempt) if raw_attempt.isdigit() else None

    return Event(
        name=name,
        payload=payload,
        delivery_id=delivery_id,
        attempt=attempt,
        timestamp=timestamp,
        raw_body=bytes(body),
        headers=lower,
    )
