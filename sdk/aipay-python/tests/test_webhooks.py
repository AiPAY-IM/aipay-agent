"""Webhook verification: the signature covers the raw body, always."""

from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from decimal import Decimal

from aipay import sign, verify_webhook
from aipay.errors import (
    WebhookError,
    WebhookEventRejected,
    WebhookPayloadError,
    WebhookSignatureError,
    WebhookTimestampError,
)

SECRET = "whsec_" + "s" * 32
NOW = 1_794_037_900


def body(event: str = "order.confirmed", **overrides):
    payload = {
        "event": event,
        "createdAt": NOW,
        "delivery": {"id": 31, "attempt": 1},
        "order": {
            "reference": "ap_0123456789abcdefghjk",
            "status": "confirmed",
            "chainKey": "bsc",
            "asset": "USDT",
            "amount": "12.5",
            "amountBaseUnits": "12500000000000000000",
            "decimals": 18,
            "txHash": "0x" + "c" * 64,
            "blockNumber": 61234567,
            "confirmations": 23,
        },
        "merchant": {"shopName": "Blue Bottle Coffee"},
    }
    payload.update(overrides)
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def headers(raw: bytes, secret: str = SECRET, timestamp: int = NOW, **extra) -> dict:
    return {
        "x-aipay-signature": sign(secret, timestamp, raw),
        "x-aipay-timestamp": str(timestamp),
        "x-aipay-event": "order.confirmed",
        "x-aipay-delivery": "31",
        "x-aipay-attempt": "1",
        **extra,
    }


class SignatureTests(unittest.TestCase):
    def test_sign_is_hmac_sha256_over_timestamp_dot_body(self) -> None:
        raw = body()
        expected = "sha256=" + hmac.new(SECRET.encode(), f"{NOW}.".encode() + raw, hashlib.sha256).hexdigest()
        self.assertEqual(sign(SECRET, NOW, raw), expected)
        self.assertEqual(sign(SECRET, NOW, raw), sign(SECRET.encode(), str(NOW), raw.decode()))

    def test_a_verified_event_is_parsed(self) -> None:
        raw = body()
        event = verify_webhook(headers(raw), raw, SECRET, now=NOW)
        self.assertEqual(event.name, "order.confirmed")
        self.assertFalse(event.is_test)
        self.assertEqual(event.delivery_id, "31")
        self.assertEqual(event.attempt, 1)
        self.assertEqual(event.reference, "ap_0123456789abcdefghjk")
        self.assertEqual(event.amount(), Decimal("12.5"))
        self.assertIsInstance(event.amount(), Decimal)
        self.assertEqual(event.merchant, {"shopName": "Blue Bottle Coffee"})

    def test_the_signature_is_checked_before_the_timestamp_so_a_forgery_never_reaches_it(self) -> None:
        raw = body()
        supplied = headers(raw)
        supplied["x-aipay-timestamp"] = "1"
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(supplied, raw, SECRET, now=NOW)

    def test_a_re_serialised_body_does_not_verify(self) -> None:
        raw = body()
        supplied = headers(raw)
        reserialised = json.dumps(json.loads(raw), indent=2).encode()
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(supplied, reserialised, SECRET, now=NOW)

    def test_a_tampered_body_does_not_verify(self) -> None:
        raw = body()
        supplied = headers(raw)
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(supplied, raw.replace(b"12.5", b"99.5"), SECRET, now=NOW)

    def test_the_wrong_secret_does_not_verify(self) -> None:
        raw = body()
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(headers(raw), raw, "whsec_wrong", now=NOW)

    def test_header_names_are_case_insensitive_and_a_prefix_is_required(self) -> None:
        raw = body()
        supplied = headers(raw)
        shouted = {"X-AIPAY-Signature": supplied["x-aipay-signature"], "X-AIPAY-Timestamp": supplied["x-aipay-timestamp"]}
        self.assertEqual(verify_webhook(shouted, raw, SECRET, now=NOW).name, "order.confirmed")
        missing = dict(supplied)
        missing.pop("x-aipay-signature")
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(missing, raw, SECRET, now=NOW)
        swapped = dict(supplied)
        swapped["x-aipay-signature"] = supplied["x-aipay-signature"].split("=", 1)[1]
        with self.assertRaises(WebhookSignatureError):
            verify_webhook(swapped, raw, SECRET, now=NOW)


class TimestampTests(unittest.TestCase):
    def test_old_events_are_rejected_inside_the_window_by_one_second_and_accepted_at_it(self) -> None:
        raw = body()
        with self.assertRaises(WebhookTimestampError) as caught:
            verify_webhook(headers(raw, timestamp=NOW - 301), raw, SECRET, now=NOW)
        self.assertEqual(caught.exception.timestamp, NOW - 301)
        self.assertEqual(caught.exception.now, NOW)
        self.assertEqual(verify_webhook(headers(raw, timestamp=NOW - 300), raw, SECRET, now=NOW).timestamp, NOW - 300)

    def test_a_clock_far_in_the_future_is_not_accepted_either(self) -> None:
        raw = body()
        with self.assertRaises(WebhookTimestampError):
            verify_webhook(headers(raw, timestamp=NOW + 61), raw, SECRET, now=NOW)
        self.assertEqual(verify_webhook(headers(raw, timestamp=NOW + 60), raw, SECRET, now=NOW).timestamp, NOW + 60)

    def test_a_non_numeric_timestamp_is_named(self) -> None:
        raw = body()
        supplied = headers(raw)
        supplied["x-aipay-timestamp"] = "yesterday"
        with self.assertRaises(WebhookTimestampError):
            verify_webhook(supplied, raw, SECRET, now=NOW)


class PayloadTests(unittest.TestCase):
    def test_a_signed_non_json_body_is_a_payload_error_not_a_signature_error(self) -> None:
        raw = b"not json at all"
        with self.assertRaises(WebhookPayloadError):
            verify_webhook(headers(raw), raw, SECRET, now=NOW)

    def test_a_signed_json_array_is_not_an_event(self) -> None:
        raw = b"[1,2,3]"
        with self.assertRaises(WebhookPayloadError):
            verify_webhook(headers(raw), raw, SECRET, now=NOW)

    def test_a_signed_body_without_an_event_name_falls_back_to_the_header(self) -> None:
        raw = json.dumps({"order": {"reference": "ap_1"}, "delivery": {"id": 9}}).encode()
        supplied = headers(raw, **{"x-aipay-event": "order.expired"})
        self.assertEqual(verify_webhook(supplied, raw, SECRET, now=NOW).name, "order.expired")
        stripped = dict(supplied)
        stripped.pop("x-aipay-event")
        with self.assertRaises(WebhookPayloadError):
            verify_webhook(stripped, raw, SECRET, now=NOW)

    def test_an_allowlist_rejects_other_signed_events(self) -> None:
        raw = body("webhook.test")
        with self.assertRaises(WebhookEventRejected):
            verify_webhook(headers(raw), raw, SECRET, now=NOW, events=("order.confirmed",))

    def test_a_console_probe_is_flagged_and_is_not_a_sale(self) -> None:
        raw = body("order.confirmed", test=True)
        event = verify_webhook(headers(raw), raw, SECRET, now=NOW)
        self.assertTrue(event.is_test)
        self.assertEqual(event.name, "order.confirmed")

    def test_a_payout_amount_comes_from_base_units_and_decimals(self) -> None:
        raw = json.dumps(
            {
                "event": "payout.confirmed",
                "createdAt": NOW,
                "delivery": {"id": 31, "attempt": 1},
                "payout": {
                    "id": "po_0123456789",
                    "kind": "refund",
                    "status": "confirmed",
                    "asset": "USDC",
                    "amount": "0.1",
                    "amountBaseUnits": "100000",
                    "decimals": 6,
                    "reference": "ap_0123456789abcdefghjk",
                },
            },
            separators=(",", ":"),
        ).encode()
        event = verify_webhook(headers(raw), raw, SECRET, now=NOW)
        self.assertEqual(event.name, "payout.confirmed")
        self.assertEqual(event.payout["kind"], "refund")
        self.assertEqual(event.amount(), Decimal("0.1"))
        self.assertEqual(event.reference, "ap_0123456789abcdefghjk")

    def test_delivery_identity_falls_back_to_headers(self) -> None:
        raw = json.dumps({"event": "order.expired", "order": {"reference": "ap_1"}}).encode()
        supplied = headers(raw, **{"x-aipay-delivery": "77", "x-aipay-attempt": "3"})
        event = verify_webhook(supplied, raw, SECRET, now=NOW)
        self.assertEqual(event.delivery_id, "77")
        self.assertEqual(event.attempt, 3)

    def test_a_missing_secret_is_a_caller_error_not_an_accept(self) -> None:
        raw = body()
        with self.assertRaises(WebhookError):
            verify_webhook(headers(raw), raw, "", now=NOW)


if __name__ == "__main__":
    unittest.main()
