"""AIPAY for Python: read your books, verify your webhooks. Stdlib only.

Two halves, both read-only with respect to money:

* :class:`aipay.Client` — profile, orders, statistics, payout receipts and CSV
  exports from the merchant API. It cannot confirm a payment or move funds.
* :func:`aipay.verify_webhook` — HMAC-SHA256 verification of the signed
  ``X-AIPAY-Signature`` over the raw body, plus timestamp and delivery ids.

Amounts are :class:`decimal.Decimal` and amounts coming from the API stay the
decimal **strings** the API sent. Nothing here converts an amount to ``float``.
"""

from __future__ import annotations

from .amounts import (
    AmountLike,
    amount_matches,
    format_amount,
    from_base_units,
    parse_amount,
    to_base_units,
)
from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_WEB_URL,
    MAX_PAGE_LIMIT,
    Client,
    CsvPage,
    PaginationError,
    Response,
)
from .errors import (
    AipayError,
    AmountError,
    ApiError,
    TransportError,
    WebhookError,
    WebhookEventRejected,
    WebhookPayloadError,
    WebhookSignatureError,
    WebhookTimestampError,
)
from .webhooks import CONTRACT_EVENTS, Event, sign, verify_webhook

__version__ = "0.1.0"

__all__ = [
    "CONTRACT_EVENTS",
    "DEFAULT_BASE_URL",
    "DEFAULT_WEB_URL",
    "MAX_PAGE_LIMIT",
    "AipayError",
    "AmountError",
    "AmountLike",
    "ApiError",
    "Client",
    "CsvPage",
    "Event",
    "PaginationError",
    "Response",
    "TransportError",
    "WebhookError",
    "WebhookEventRejected",
    "WebhookPayloadError",
    "WebhookSignatureError",
    "WebhookTimestampError",
    "__version__",
    "amount_matches",
    "format_amount",
    "from_base_units",
    "parse_amount",
    "sign",
    "to_base_units",
    "verify_webhook",
]
