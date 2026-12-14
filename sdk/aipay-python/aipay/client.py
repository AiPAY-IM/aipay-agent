"""A read-only client for the AIPAY merchant API, built on the stdlib only.

What this client can do is deliberately narrow: read your own profile, orders,
statistics, payouts and CSV exports, and verify an incoming webhook. It cannot
create an order, confirm a payment, move money, or rotate a key. Reconciliation
and fulfilment are the two jobs a second-language integration actually has, and
both are reads.

No third-party dependency is used (``urllib.request`` is the transport), because
an accounting host is often the one machine that cannot reach PyPI. Any
``transport`` callable can be injected, which is also how the tests run without
a network.
"""

from __future__ import annotations

import csv
import io
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

from .errors import AipayError, ApiError, TransportError

__all__ = [
    "Client",
    "CsvPage",
    "Response",
    "DEFAULT_BASE_URL",
    "DEFAULT_WEB_URL",
    "MAX_PAGE_LIMIT",
    "urllib_transport",
]

DEFAULT_BASE_URL = "https://api.aipay.im"
DEFAULT_WEB_URL = "https://aipay.im"
DEFAULT_TIMEOUT = 15.0
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 100
DEFAULT_MAX_PAGES = 50

ORDER_STATUSES = ("pending", "confirmed", "expired", "cancelled")
PAYOUT_STATUSES = ("broadcast", "confirmed", "failed")
PAYOUT_KINDS = ("refund", "withdrawal")


class PaginationError(AipayError):
    """A scan needed more pages than the caller allowed.

    Raised rather than returning a partial list: a silently truncated ledger is
    worse than a loud failure. Re-run with a higher ``max_pages``, or narrow the
    window.
    """


@dataclass(frozen=True)
class Response:
    """One HTTP exchange, normalised for the transport contract."""

    status: int
    headers: Mapping[str, str]
    body: bytes

    def header(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.headers.get(name.lower(), default)

    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))


Transport = Callable[[str, str, Mapping[str, str], Optional[bytes], float], Response]


def urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: Optional[bytes],
    timeout: float,
) -> Response:
    """The default transport: one request, no retries, no redirect rewriting.

    ``urllib`` honours ``HTTPS_PROXY`` and the system trust store, which is what
    an operator expects on an accounting host. A non-2xx status is returned, not
    raised, so the caller can read the server's error envelope.
    """
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return Response(
                status=int(response.status),
                headers={str(k).lower(): str(v) for k, v in response.headers.items()},
                body=response.read(),
            )
    except urllib.error.HTTPError as error:  # a real answer with a non-2xx status
        return Response(
            status=int(error.code),
            headers={str(k).lower(): str(v) for k, v in (error.headers or {}).items()},
            body=error.read(),
        )
    except urllib.error.URLError as error:
        raise TransportError(f"network_error: {error.reason}") from error
    except (socket.timeout, TimeoutError) as error:  # pragma: no cover - timing
        raise TransportError(f"timeout_after_{int(timeout * 1000)}ms") from error
    except OSError as error:
        raise TransportError(f"network_error: {error}") from error


@dataclass(frozen=True)
class CsvPage:
    """One page of ``GET /v1/orders/export.csv``."""

    rows: List[Dict[str, str]]
    next_cursor: Optional[str] = None
    truncated: bool = False


def _check_limit(limit: int, *, maximum: int = MAX_PAGE_LIMIT) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    return min(limit, maximum)


def _order_filters(
    *,
    created_from: Optional[int] = None,
    created_to: Optional[int] = None,
    confirmed_from: Optional[int] = None,
    confirmed_to: Optional[int] = None,
) -> Dict[str, Union[int, str]]:
    params: Dict[str, Union[int, str]] = {}
    for key, value in (
        ("from", created_from),
        ("to", created_to),
        ("confirmedFrom", confirmed_from),
        ("confirmedTo", confirmed_to),
    ):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{key} must be epoch milliseconds (a non-negative int)")
        params[key] = value
    return params


class Client:
    """Read-only AIPAY merchant API client.

    >>> client = Client.from_env()            # AIPAY_API_KEY
    >>> for order in client.orders(status="pending"):
    ...     print(order["reference"], order["amount"], order["asset"])

    ``api_key`` may be omitted for the two public reads (``status`` and the
    public view of an order), which is useful on a payer's machine.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        web_base_url: str = DEFAULT_WEB_URL,
        timeout: float = DEFAULT_TIMEOUT,
        transport: Optional[Transport] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        self._api_key: Optional[str] = None
        if api_key is not None:
            key = str(api_key).strip()
            if not key.startswith("aipay_sk_"):
                raise ValueError("api_key must be a merchant API key (aipay_sk_…)")
            self._api_key = key
        if not base_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("base_url must be https (plain http only for a loopback sandbox)")
        self.base_url = base_url.rstrip("/")
        self.web_base_url = web_base_url.rstrip("/")
        self.timeout = float(timeout)
        self._transport = transport or urllib_transport
        self._user_agent = user_agent or "aipay-python/0.1.0"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None, **options: Any) -> "Client":
        """Build a client from ``AIPAY_API_KEY`` / ``AIPAY_BASE_URL``."""
        source = os.environ if env is None else env
        key = source.get("AIPAY_API_KEY") or None
        base_url = source.get("AIPAY_BASE_URL") or DEFAULT_BASE_URL
        return cls(key, base_url=base_url, **options)

    # -- plumbing ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        body: Optional[Any] = None,
        auth: bool = True,
    ) -> Response:
        if auth and not self._api_key:
            raise ValueError(f"{path} needs a merchant API key; construct Client(api_key=…)")
        url = f"{self.base_url}{path}"
        if query:
            pairs = [(key, str(value)) for key, value in query.items() if value is not None]
            if pairs:
                url = f"{url}?{urllib.parse.urlencode(pairs)}"
        payload = None
        headers: Dict[str, str] = {
            "accept": "application/json",
            "user-agent": self._user_agent,
        }
        if body is not None:
            payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            headers["content-type"] = "application/json"
        if self._api_key and auth:
            headers["authorization"] = f"Bearer {self._api_key}"
        response = self._transport(method, url, headers, payload, self.timeout)
        if 200 <= response.status < 300:
            return response
        raise self._error(response)

    @staticmethod
    def _error(response: Response) -> ApiError:
        code = f"http_{response.status}"
        message = f"Request failed with HTTP {response.status}."
        details: Mapping[str, Any] = {}
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                code = str(error.get("code") or code)
                message = str(error.get("message") or message)
                if isinstance(error.get("details"), dict):
                    details = error["details"]
            elif isinstance(error, str):
                code = error
                message = str(payload.get("message") or message)
        retry_after: Optional[float] = None
        raw_retry = response.header("retry-after")
        if raw_retry:
            try:
                retry_after = float(raw_retry)
            except ValueError:
                retry_after = None
        return ApiError(response.status, code, message, details, retry_after)

    def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._request(method, path, **kwargs).json()

    # -- reads ------------------------------------------------------------

    def discovery(self) -> Dict[str, Any]:
        """``GET /v1`` — chains, confirmation depths, endpoint list. No key."""
        return self._json("GET", "/v1", auth=False)

    def profile(self) -> Dict[str, Any]:
        """``GET /v1/merchants/me`` — shop, address, quota, notification readiness."""
        payload = self._json("GET", "/v1/merchants/me")
        if isinstance(payload, dict) and isinstance(payload.get("merchant"), dict):
            return payload["merchant"]
        return payload

    def orders(
        self,
        *,
        status: Optional[str] = None,
        limit: int = DEFAULT_PAGE_LIMIT,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
        confirmed_from: Optional[int] = None,
        confirmed_to: Optional[int] = None,
        page_cursor: Optional[str] = None,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> Iterator[Dict[str, Any]]:
        """Yield orders newest-first, following ``nextPageCursor`` exactly.

        Pages are live, not a snapshot: an order confirmed between two pages can
        move out of a ``status=pending`` filter. Persist the cursor next to the
        rows you committed (``next_page_cursor`` from :meth:`order_pages`), and
        deduplicate by ``reference`` when you resume.
        """
        for page, _cursor in self.order_pages(
            status=status,
            limit=limit,
            created_from=created_from,
            created_to=created_to,
            confirmed_from=confirmed_from,
            confirmed_to=confirmed_to,
            page_cursor=page_cursor,
            max_pages=max_pages,
        ):
            for order in page:
                yield order

    def order_pages(
        self,
        *,
        status: Optional[str] = None,
        limit: int = DEFAULT_PAGE_LIMIT,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
        confirmed_from: Optional[int] = None,
        confirmed_to: Optional[int] = None,
        page_cursor: Optional[str] = None,
        max_pages: int = DEFAULT_MAX_PAGES,
        allow_truncation: bool = False,
    ) -> Iterator[Tuple[List[Dict[str, Any]], Optional[str]]]:
        """Yield ``(orders, next_page_cursor)`` per page, cursor ``None`` at the end.

        A scan that hits ``max_pages`` with a page still pending raises
        :class:`PaginationError` unless ``allow_truncation`` is set, in which case
        the last pair carries the cursor to continue from. Truncation is only
        acceptable when the cursor is persisted — that is what
        :meth:`reconcile` does.
        """
        if status is not None and status not in ORDER_STATUSES:
            raise ValueError(f"status must be one of {', '.join(ORDER_STATUSES)}")
        limit = _check_limit(limit)
        base = _order_filters(
            created_from=created_from,
            created_to=created_to,
            confirmed_from=confirmed_from,
            confirmed_to=confirmed_to,
        )
        cursor = page_cursor
        for _page in range(max_pages):
            query: Dict[str, Any] = dict(base)
            query["limit"] = limit
            if status is not None:
                query["status"] = status
            if cursor is not None:
                query["pageCursor"] = cursor
            payload = self._json("GET", "/v1/orders", query=query)
            rows = payload.get("orders") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise AipayError("GET /v1/orders did not return an orders array")
            cursor = payload.get("nextPageCursor")
            yield rows, cursor
            if not cursor:
                return
        if allow_truncation:
            return
        raise PaginationError(
            f"more than {max_pages} pages of orders; re-run with a higher max_pages or a narrower window"
        )

    def list_orders(self, **filters: Any) -> List[Dict[str, Any]]:
        return list(self.orders(**filters))

    def reconcile(
        self,
        *,
        status: Optional[str] = None,
        page_size: int = DEFAULT_PAGE_LIMIT,
        max_pages: int = 100,
        page_cursor: Optional[str] = None,
        on_page: Optional[Callable[[Dict[str, Any]], None]] = None,
        **filters: Any,
    ) -> Dict[str, Any]:
        """Read up to ``max_pages``, returning the rows and a resumable checkpoint.

        ``on_page`` is called as ``{"orders": [...], "checkpoint": {"cursor": …}}``
        per page: commit the rows and the checkpoint in one transaction, so a
        crash re-reads a page instead of skipping one. A non-``None`` checkpoint
        means the scan was truncated — pass it back to continue.
        """
        rows: List[Dict[str, Any]] = []
        cursor: Optional[str] = page_cursor
        pages = 0
        for page, next_cursor in self.order_pages(
            status=status,
            limit=page_size,
            page_cursor=page_cursor,
            max_pages=max_pages,
            allow_truncation=True,
            **filters,
        ):
            rows.extend(page)
            cursor = next_cursor
            pages += 1
            if on_page is not None:
                on_page({"orders": page, "checkpoint": {"cursor": cursor}})
            if not next_cursor:
                break
        return {"orders": rows, "checkpoint": {"cursor": cursor}, "pages": pages}

    def order(self, reference: str, *, merchant: bool = False) -> Dict[str, Any]:
        """One order. Without a key this is the public receipt view.

        With ``merchant=True`` (and a key) it includes your private fields and
        the per-delivery ``notifications[]`` rows.
        """
        self._check_reference(reference)
        payload = self._json("GET", f"/v1/orders/{urllib.parse.quote(reference, safe='')}", auth=merchant)
        return _unwrap(payload, "order")

    def status(self, reference: str) -> Dict[str, Any]:
        """``GET /v1/orders/:reference/status`` — the tiny public payer poll."""
        self._check_reference(reference)
        payload = self._json("GET", f"/v1/orders/{urllib.parse.quote(reference, safe='')}/status", auth=False)
        return _unwrap(payload, "status")

    def stats(
        self,
        *,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
    ) -> Dict[str, Any]:
        """``GET /v1/orders/stats`` — daily cohorts plus ``outstanding``."""
        query = _order_filters(created_from=created_from, created_to=created_to)
        payload = self._json("GET", "/v1/orders/stats", query=query)
        return payload if isinstance(payload, dict) else {}

    def payouts(
        self,
        *,
        status: Optional[str] = None,
        kind: Optional[str] = None,
        reference: Optional[str] = None,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
        limit: int = DEFAULT_PAGE_LIMIT,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> Iterator[Dict[str, Any]]:
        """Yield payout receipts (refunds and withdrawals you reported).

        A payout row is a receipt of a transfer your own wallet already signed;
        reading it is not a way to send money, and a missing row is not proof
        that no money moved — the chain is.
        """
        for page, _cursor in self.payout_pages(
            status=status,
            kind=kind,
            reference=reference,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            max_pages=max_pages,
        ):
            for payout in page:
                yield payout

    def payout_pages(
        self,
        *,
        status: Optional[str] = None,
        kind: Optional[str] = None,
        reference: Optional[str] = None,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
        limit: int = DEFAULT_PAGE_LIMIT,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> Iterator[Tuple[List[Dict[str, Any]], Optional[str]]]:
        if status is not None and status not in PAYOUT_STATUSES:
            raise ValueError(f"status must be one of {', '.join(PAYOUT_STATUSES)}")
        if kind is not None and kind not in PAYOUT_KINDS:
            raise ValueError(f"kind must be one of {', '.join(PAYOUT_KINDS)}")
        limit = _check_limit(limit)
        cursor: Optional[str] = None
        for _page in range(max_pages):
            query: Dict[str, Any] = {
                "limit": limit,
                "status": status,
                "kind": kind,
                "reference": reference,
                **_order_filters(created_from=created_from, created_to=created_to),
            }
            if cursor is not None:
                query["cursor"] = cursor
            payload = self._json("GET", "/v1/payouts", query=query)
            rows = payload.get("payouts") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise AipayError("GET /v1/payouts did not return a payouts array")
            cursor = payload.get("nextCursor")
            yield rows, cursor
            if not cursor:
                return
        raise PaginationError(
            f"more than {max_pages} pages of payouts; re-run with a higher max_pages or a narrower window"
        )

    def payout(self, payout_id: str) -> Dict[str, Any]:
        if not isinstance(payout_id, str) or not payout_id.startswith("po_"):
            raise ValueError("payout_id must look like po_…")
        payload = self._json("GET", f"/v1/payouts/{urllib.parse.quote(payout_id, safe='')}")
        return _unwrap(payload, "payout")

    def csv_pages(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 5000,
        created_from: Optional[int] = None,
        created_to: Optional[int] = None,
        confirmed_from: Optional[int] = None,
        confirmed_to: Optional[int] = None,
        page_cursor: Optional[str] = None,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> Iterator[CsvPage]:
        """Yield CSV pages; the continuation lives in ``X-AIPAY-Next-Cursor``.

        The header row is identical on every page, so a consumer writes it once.
        Values are strings: parse amounts with :mod:`aipay.amounts`, not float.
        """
        if status is not None and status not in ORDER_STATUSES:
            raise ValueError(f"status must be one of {', '.join(ORDER_STATUSES)}")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        base = _order_filters(
            created_from=created_from,
            created_to=created_to,
            confirmed_from=confirmed_from,
            confirmed_to=confirmed_to,
        )
        cursor = page_cursor
        for _page in range(max_pages):
            query: Dict[str, Any] = dict(base)
            query["limit"] = min(limit, 5000)
            if status is not None:
                query["status"] = status
            if cursor is not None:
                query["pageCursor"] = cursor
            response = self._request("GET", "/v1/orders/export.csv", query=query)
            text = response.body.decode("utf-8-sig")
            rows = [dict(row) for row in csv.DictReader(io.StringIO(text))]
            cursor = response.header("x-aipay-next-cursor")
            yield CsvPage(
                rows=rows,
                next_cursor=cursor,
                truncated=(response.header("x-aipay-truncated") or "").lower() == "true",
            )
            if not cursor:
                return
        raise PaginationError(
            f"more than {max_pages} CSV pages; re-run with a higher max_pages or a narrower window"
        )

    def csv_rows(self, **filters: Any) -> Iterator[Dict[str, str]]:
        for page in self.csv_pages(**filters):
            for row in page.rows:
                yield row

    def checkout_url(self, reference: str) -> str:
        """The customer-facing page for an order on the public site."""
        self._check_reference(reference)
        return f"{self.web_base_url}/pay/{urllib.parse.quote(reference, safe='')}"

    @staticmethod
    def _check_reference(reference: str) -> None:
        if not isinstance(reference, str) or not reference.startswith("ap_") or len(reference) < 8:
            raise ValueError("reference must look like ap_…")


def _unwrap(payload: Any, key: str) -> Dict[str, Any]:
    if isinstance(payload, dict) and isinstance(payload.get(key), dict):
        return payload[key]
    if isinstance(payload, dict):
        return payload
    raise AipayError(f"unexpected payload shape for {key}: {type(payload).__name__}")
