"""The client is exercised against a fake transport: no sockets, no network."""

from __future__ import annotations

import json
import unittest
import urllib.parse
from typing import Any, Dict, List, Optional

from aipay import Client, CsvPage, PaginationError, Response, TransportError
from aipay.errors import ApiError

API_KEY = "aipay_sk_" + "k" * 43


class FakeTransport:
    """Records what the client asked for and replays queued answers."""

    def __init__(self, answers: List[Any]) -> None:
        self.answers = list(answers)
        self.calls: List[Dict[str, Any]] = []

    def __call__(self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes], timeout: float) -> Response:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": body,
                "timeout": timeout,
                "query": urllib.parse.parse_qs(urllib.parse.urlsplit(url).query, keep_blank_values=True),
            }
        )
        if not self.answers:
            raise AssertionError(f"unexpected call {method} {url}")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def json_response(payload: Any, status: int = 200, headers: Optional[Dict[str, str]] = None) -> Response:
    return Response(
        status=status,
        headers={key.lower(): value for key, value in (headers or {}).items()},
        body=json.dumps(payload).encode("utf-8"),
    )


def client(transport: FakeTransport) -> Client:
    return Client(API_KEY, transport=transport, timeout=5.0)


class ConstructionTests(unittest.TestCase):
    def test_rejects_a_key_that_is_not_a_merchant_key(self) -> None:
        with self.assertRaises(ValueError):
            Client("sk_live_abc")

    def test_rejects_plain_http_off_loopback(self) -> None:
        with self.assertRaises(ValueError):
            Client(API_KEY, base_url="http://api.example.com")

    def test_from_env(self) -> None:
        built = Client.from_env({"AIPAY_API_KEY": API_KEY, "AIPAY_BASE_URL": "https://api.aipay.im"})
        self.assertEqual(built.base_url, "https://api.aipay.im")

    def test_a_read_that_needs_a_key_says_so_instead_of_sending_nothing(self) -> None:
        transport = FakeTransport([])
        anonymous = Client(None, transport=transport)
        with self.assertRaises(ValueError):
            list(anonymous.orders())  # the generator body runs on first next()
        self.assertEqual(transport.calls, [])


class RequestShapeTests(unittest.TestCase):
    def test_reads_use_the_key_as_a_bearer_and_ask_for_json(self) -> None:
        transport = FakeTransport([json_response({"merchant": {"shopName": "Blue Bottle"}})])
        self.assertEqual(client(transport).profile(), {"shopName": "Blue Bottle"})
        call = transport.calls[0]
        self.assertEqual(call["method"], "GET")
        self.assertEqual(call["url"], "https://api.aipay.im/v1/merchants/me")
        self.assertEqual(call["headers"]["authorization"], f"Bearer {API_KEY}")
        self.assertEqual(call["headers"]["accept"], "application/json")
        self.assertEqual(call["body"], None)

    def test_public_status_poll_sends_no_authorization(self) -> None:
        transport = FakeTransport([json_response({"reference": "ap_1", "status": "pending", "paid": False})])
        result = client(transport).status("ap_0123456789")
        self.assertEqual(result["status"], "pending")
        self.assertNotIn("authorization", transport.calls[0]["headers"])

    def test_query_booleans_and_ids_are_url_encoded(self) -> None:
        transport = FakeTransport([json_response({"orders": []})])
        list(client(transport).order_pages(status="pending", limit=25, created_from=1, created_to=2))
        query = transport.calls[0]["query"]
        self.assertEqual(query["status"], ["pending"])
        self.assertEqual(query["limit"], ["25"])
        self.assertEqual(query["from"], ["1"])
        self.assertEqual(query["to"], ["2"])

    def test_bad_input_is_rejected_before_spending_a_request(self) -> None:
        transport = FakeTransport([])
        api = client(transport)
        for kwargs in ({"status": "paid"}, {"limit": 0}, {"created_from": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                list(api.order_pages(**kwargs))
        with self.assertRaises(ValueError):
            api.order("nope")
        self.assertEqual(transport.calls, [])


class PaginationTests(unittest.TestCase):
    def test_orders_follow_next_page_cursor_exactly_and_stop_on_null(self) -> None:
        transport = FakeTransport(
            [
                json_response({"orders": [{"reference": "a"}], "nextPageCursor": "1000:ap_a"}),
                json_response({"orders": [{"reference": "b"}], "nextPageCursor": None}),
            ]
        )
        rows = list(client(transport).orders(status="pending"))
        self.assertEqual([row["reference"] for row in rows], ["a", "b"])
        self.assertNotIn("pageCursor", transport.calls[0]["query"])
        self.assertEqual(transport.calls[1]["query"]["pageCursor"], ["1000:ap_a"])
        self.assertNotIn("cursor", transport.calls[1]["query"])

    def test_a_scan_that_needs_more_pages_raises_instead_of_truncating(self) -> None:
        page = json_response({"orders": [{"reference": "a"}], "nextPageCursor": "1:ap_a"})
        transport = FakeTransport([page, page])
        with self.assertRaises(PaginationError):
            list(client(transport).orders(max_pages=2))

    def test_payouts_use_their_own_cursor_field(self) -> None:
        transport = FakeTransport(
            [
                json_response({"payouts": [{"id": "po_1"}], "nextCursor": "1000:po_1"}),
                json_response({"payouts": [{"id": "po_2"}], "nextCursor": None}),
            ]
        )
        rows = list(client(transport).payouts(status="broadcast"))
        self.assertEqual([row["id"] for row in rows], ["po_1", "po_2"])
        self.assertEqual(transport.calls[1]["query"]["cursor"], ["1000:po_1"])

    def test_payout_filters_are_validated(self) -> None:
        transport = FakeTransport([])
        with self.assertRaises(ValueError):
            list(client(transport).payouts(status="sent"))
        with self.assertRaises(ValueError):
            list(client(transport).payouts(kind="salary"))


class CsvTests(unittest.TestCase):
    CSV = (
        "reference,status,amount,asset,decimals,amount_base_units\r\n"
        'ap_1,confirmed,"12.5",USDT,18,12500000000000000000\r\n'
        "ap_2,pending,0.000001,USDC,6,1\r\n"
    )

    def test_pages_carry_their_own_continuation_and_strip_a_bom(self) -> None:
        transport = FakeTransport(
            [
                Response(
                    status=200,
                    headers={"x-aipay-next-cursor": "1000:ap_2", "x-aipay-truncated": "true"},
                    body=("\ufeff" + self.CSV).encode("utf-8"),
                ),
                Response(status=200, headers={}, body=("\ufeff" + self.CSV).encode("utf-8")),
            ]
        )
        pages = list(client(transport).csv_pages(status="confirmed", limit=10))
        self.assertEqual(len(pages), 2)
        self.assertIsInstance(pages[0], CsvPage)
        self.assertEqual(pages[0].next_cursor, "1000:ap_2")
        self.assertTrue(pages[0].truncated)
        self.assertEqual(pages[0].rows[0]["amount"], "12.5")
        self.assertEqual(pages[0].rows[0]["reference"], "ap_1")
        self.assertIsNone(pages[1].next_cursor)
        self.assertEqual(transport.calls[1]["query"]["pageCursor"], ["1000:ap_2"])


class ErrorTests(unittest.TestCase):
    def test_the_servers_code_and_message_survive(self) -> None:
        transport = FakeTransport(
            [
                json_response(
                    {"error": {"code": "validation_failed", "message": "limit must be a positive integer.", "details": {"field": "limit"}}},
                    status=400,
                )
            ]
        )
        with self.assertRaises(ApiError) as caught:
            client(transport).payout("po_012345")
        error = caught.exception
        self.assertEqual(error.status, 400)
        self.assertEqual(error.code, "validation_failed")
        self.assertEqual(error.details["field"], "limit")
        self.assertFalse(error.retryable)

    def test_rate_limits_are_retryable_and_quote_retry_after(self) -> None:
        transport = FakeTransport(
            [json_response({"error": {"code": "rate_limited", "message": "slow down"}}, status=429, headers={"Retry-After": "7"})]
        )
        with self.assertRaises(ApiError) as caught:
            client(transport).profile()
        self.assertEqual(caught.exception.retry_after, 7.0)
        self.assertTrue(caught.exception.retryable)
        self.assertTrue(caught.exception.rate_limited)

    def test_a_non_json_error_body_still_produces_an_api_error(self) -> None:
        transport = FakeTransport([Response(status=502, headers={}, body=b"<html>bad gateway</html>")])
        with self.assertRaises(ApiError) as caught:
            client(transport).profile()
        self.assertEqual(caught.exception.status, 502)
        self.assertEqual(caught.exception.code, "http_502")
        self.assertTrue(caught.exception.retryable)

    def test_network_failures_are_not_confused_with_a_missing_order(self) -> None:
        transport = FakeTransport([TransportError("network_error: connection refused")])
        with self.assertRaises(TransportError):
            client(transport).profile()


class ReconcileTests(unittest.TestCase):
    def test_reconcile_returns_the_checkpoint_and_streams_pages(self) -> None:
        transport = FakeTransport(
            [
                json_response({"orders": [{"reference": "a"}], "nextPageCursor": "1000:ap_a"}),
                json_response({"orders": [{"reference": "b"}], "nextPageCursor": None}),
            ]
        )
        seen = []
        result = client(transport).reconcile(status="confirmed", on_page=seen.append)
        self.assertEqual([row["reference"] for row in result["orders"]], ["a", "b"])
        self.assertEqual(result["pages"], 2)
        self.assertIsNone(result["checkpoint"]["cursor"])
        self.assertEqual([page["checkpoint"]["cursor"] for page in seen], ["1000:ap_a", None])

    def test_a_truncated_scan_reports_the_cursor_to_continue_from(self) -> None:
        page = json_response({"orders": [{"reference": "a"}], "nextPageCursor": "1000:ap_a"})
        transport = FakeTransport([page])
        result = client(transport).reconcile(max_pages=1)
        self.assertEqual(result["checkpoint"]["cursor"], "1000:ap_a")


class ReferenceTests(unittest.TestCase):
    def test_checkout_url_is_the_public_pay_page(self) -> None:
        api = Client(API_KEY, transport=FakeTransport([]))
        self.assertEqual(api.checkout_url("ap_0123456789"), "https://aipay.im/pay/ap_0123456789")

    def test_unknown_shapes_are_not_silently_returned_as_empty(self) -> None:
        transport = FakeTransport([json_response({"orders": "nope"})])
        with self.assertRaises(Exception):
            list(client(transport).orders())


if __name__ == "__main__":
    unittest.main()
