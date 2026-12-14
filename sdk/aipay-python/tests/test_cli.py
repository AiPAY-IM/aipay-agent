"""The CLI reads the books and verifies one webhook, both without a network."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from typing import List, Tuple
from unittest import mock

from aipay.__main__ import main
from aipay import sign

SECRET = "whsec_" + "s" * 32
NOW = 1_794_037_900
BODY = json.dumps(
    {
        "event": "order.confirmed",
        "createdAt": NOW,
        "delivery": {"id": 31, "attempt": 1},
        "order": {"reference": "ap_0123456789abcdefghjk", "amount": "12.5", "asset": "USDT", "status": "confirmed"},
    },
    separators=(",", ":"),
).encode()


def run(argv: List[str]) -> Tuple[int, str, str]:
    """Run the CLI with stdout/stderr captured. No subcommand reads stdin here."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class VerifyCommandTests(unittest.TestCase):
    def test_a_real_delivery_verifies_and_prints_only_facts(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as handle:
            handle.write(BODY)
            path = handle.name
        try:
            code, out, err = run(
                [
                    "verify",
                    "--secret",
                    SECRET,
                    "--body",
                    path,
                    "--header",
                    f"X-AIPAY-Signature: {sign(SECRET, NOW, BODY)}",
                    "--header",
                    f"X-AIPAY-Timestamp: {NOW}",
                    # The vector is a fixed instant, not "now": widen the window so
                    # the assertion is about the signature, not about today's date.
                    "--tolerance",
                    str(10**9),
                ]
            )
        finally:
            os.unlink(path)
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertTrue(summary["verified"])
        self.assertEqual(summary["event"], "order.confirmed")
        self.assertEqual(summary["reference"], "ap_0123456789abcdefghjk")
        self.assertEqual(summary["amount"], "12.5")
        self.assertFalse(summary["test"])

    def test_a_bad_signature_exits_three_and_says_not_verified(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as handle:
            handle.write(BODY)
            path = handle.name
        try:
            code, out, err = run(
                [
                    "verify",
                    "--secret",
                    SECRET,
                    "--body",
                    path,
                    "--header",
                    "X-AIPAY-Signature: sha256=" + "0" * 64,
                    "--header",
                    f"X-AIPAY-Timestamp: {NOW}",
                    "--tolerance",
                    str(10**9),
                ]
            )
        finally:
            os.unlink(path)
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("NOT VERIFIED", err)

    def test_a_missing_secret_stops_before_reading_the_body(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIPAY_WEBHOOK_SECRET", None)
            with self.assertRaises(SystemExit):
                run(["verify"])


class ApiCommandTests(unittest.TestCase):
    def test_a_missing_key_stops_before_any_request(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIPAY_API_KEY", None)
            with self.assertRaises(SystemExit):
                run(["orders"])


if __name__ == "__main__":
    unittest.main()
