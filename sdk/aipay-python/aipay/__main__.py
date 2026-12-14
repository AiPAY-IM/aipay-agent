"""``python -m aipay`` — read your AIPAY books from a terminal.

Every subcommand is a read. There is no ``confirm`` and no ``pay`` here on
purpose; a shell history is not an audit trail and a cron job must not be able to
mark an order paid.

    export AIPAY_API_KEY=aipay_sk_…
    python -m aipay orders --status pending --json
    python -m aipay stats
    python -m aipay payouts --status broadcast
    python -m aipay discovery
    cat body.json | python -m aipay verify --secret "$AIPAY_WEBHOOK_SECRET" \
        --header "X-AIPAY-Signature: sha256=…" --header "X-AIPAY-Timestamp: 1794037900"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .client import Client
from .errors import AipayError, ApiError, TransportError, WebhookError


def _epoch_ms(text: Optional[str], name: str) -> Optional[int]:
    """Epoch milliseconds, or an ISO-8601 date/datetime read as UTC."""
    if text is None or text == "":
        return None
    raw = text.strip()
    if raw.isdigit():
        return int(raw)
    iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(iso)
    except ValueError as error:
        raise SystemExit(f"{name}: expected epoch milliseconds or an ISO-8601 date, got {text!r}") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _print(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=False))
        return
    if isinstance(value, list):
        if not value:
            print("(nothing)")
            return
        for row in value:
            if isinstance(row, dict):
                print(
                    "  ".join(
                        str(row.get(key) if row.get(key) is not None else "-")
                        for key in ("reference", "status", "amount", "asset", "chainKey")
                        if key in row
                    )
                )
            else:
                print(row)
        return
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _build_client(args: argparse.Namespace) -> Client:
    key = args.api_key or os.environ.get("AIPAY_API_KEY")
    base = args.base_url or os.environ.get("AIPAY_BASE_URL")
    if not key:
        raise SystemExit("Set AIPAY_API_KEY (aipay_sk_…) or pass --api-key.")
    return Client(key, base_url=base) if base else Client(key)


def _headers(pairs: List[str]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for item in pairs:
        name, _, value = item.partition(":")
        if not name or not value:
            raise SystemExit(f"--header needs 'Name: value', got {item!r}")
        headers[name.strip()] = value.strip()
    return headers


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="aipay", description="Read-only AIPAY books and webhook verification.")
    parser.add_argument("--api-key", help="merchant key (default: $AIPAY_API_KEY)")
    parser.add_argument("--base-url", help="API base URL (default: $AIPAY_BASE_URL or the public API)")
    parser.add_argument("--json", action="store_true", help="print the raw JSON instead of a table")
    sub = parser.add_subparsers(dest="command", required=True)

    orders = sub.add_parser("orders", help="list orders newest first")
    orders.add_argument("--status", choices=["pending", "confirmed", "expired", "cancelled"])
    orders.add_argument("--limit", type=int, default=50)
    orders.add_argument("--from", dest="created_from", help="created at or after (epoch ms or ISO date)")
    orders.add_argument("--to", dest="created_to", help="created at or before (epoch ms or ISO date)")
    orders.add_argument("--pages", type=int, default=1, help="maximum pages to read (default 1)")

    stats = sub.add_parser("stats", help="daily cohorts and what is still outstanding")
    stats.add_argument("--from", dest="created_from", help="window start (epoch ms or ISO date)")
    stats.add_argument("--to", dest="created_to", help="window end (epoch ms or ISO date)")

    payouts = sub.add_parser("payouts", help="list refund/withdrawal receipts")
    payouts.add_argument("--status", choices=["broadcast", "confirmed", "failed"])
    payouts.add_argument("--kind", choices=["refund", "withdrawal"])
    payouts.add_argument("--reference", help="only receipts linked to this order")
    payouts.add_argument("--limit", type=int, default=50)
    payouts.add_argument("--pages", type=int, default=1)

    sub.add_parser("discovery", help="GET /v1 — chains, confirmation depths, endpoints")
    sub.add_parser("profile", help="GET /v1/merchants/me")

    verify = sub.add_parser("verify", help="verify a webhook body read from stdin")
    verify.add_argument("--secret", help="webhook secret (default: $AIPAY_WEBHOOK_SECRET)")
    verify.add_argument("--header", action="append", default=[], metavar="'Name: value'", help="repeatable")
    verify.add_argument("--body", help="read the raw body from this file instead of stdin")
    verify.add_argument("--tolerance", type=int, default=300, help="accepted age in seconds (default 300)")

    args = parser.parse_args(argv)

    try:
        if args.command == "verify":
            secret = args.secret or os.environ.get("AIPAY_WEBHOOK_SECRET")
            if not secret:
                raise SystemExit("Set AIPAY_WEBHOOK_SECRET or pass --secret.")
            from .webhooks import verify_webhook

            if args.body:
                with open(args.body, "rb") as handle:
                    body = handle.read()
            else:
                body = sys.stdin.buffer.read()
            event = verify_webhook(_headers(args.header), body, secret, tolerance_seconds=args.tolerance)
            amount = event.amount()
            _print(
                {
                    "verified": True,
                    "event": event.name,
                    "test": event.is_test,
                    "deliveryId": event.delivery_id,
                    "attempt": event.attempt,
                    "reference": event.reference,
                    "amount": None if amount is None else format(amount, "f"),
                },
                as_json=True,
            )
            return 0

        client = _build_client(args)
        if args.command == "discovery":
            payload = client.discovery()
            chains = payload.get("chains") if isinstance(payload, dict) else None
            summary = {
                "version": payload.get("version") if isinstance(payload, dict) else None,
                "chains": [chain.get("chainKey") for chain in chains] if isinstance(chains, list) else [],
                "endpoints": payload.get("endpoints") if isinstance(payload, dict) else None,
            }
            _print(summary if not args.json else payload, as_json=True)
            return 0
        if args.command == "profile":
            _print(client.profile(), as_json=args.json)
            return 0
        if args.command == "stats":
            _print(
                client.stats(
                    created_from=_epoch_ms(args.created_from, "--from"),
                    created_to=_epoch_ms(args.created_to, "--to"),
                ),
                as_json=True,
            )
            return 0
        if args.command == "orders":
            rows: List[Dict[str, Any]] = []
            pages = 0
            for page, cursor in client.order_pages(
                status=args.status,
                limit=min(args.limit, 100),
                created_from=_epoch_ms(args.created_from, "--from"),
                created_to=_epoch_ms(args.created_to, "--to"),
                max_pages=max(1, args.pages),
            ):
                rows.extend(page)
                pages += 1
                if not cursor:
                    break
            _print(rows if not args.json else {"orders": rows, "pages": pages}, as_json=args.json)
            return 0
        if args.command == "payouts":
            rows = []
            pages = 0
            for page, cursor in client.payout_pages(
                status=args.status,
                kind=args.kind,
                reference=args.reference,
                limit=min(args.limit, 100),
                max_pages=max(1, args.pages),
            ):
                rows.extend(page)
                pages += 1
                if not cursor:
                    break
            _print(rows if not args.json else {"payouts": rows, "pages": pages}, as_json=args.json)
            return 0
        raise SystemExit(f"unknown command {args.command}")
    except WebhookError as error:
        print(f"NOT VERIFIED: {error}", file=sys.stderr)
        return 3
    except TransportError as error:
        print(f"network error, retry later: {error.reason}", file=sys.stderr)
        return 4
    except ApiError as error:
        suffix = f" (retry after {error.retry_after:g}s)" if error.retry_after is not None else ""
        print(f"{error.status} {error.code}: {error.message}{suffix}", file=sys.stderr)
        return 2
    except AipayError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
