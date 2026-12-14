# aipay — Python client for AIPAY

Read your books and verify your webhooks, from Python, with **no third-party
dependency**. One file installs from a tarball you can check the sha256 of; there
is no PyPI package, no install-time network call beyond the download, and no
`requests`.

Two jobs, both read-only:

| Job | What you get |
| --- | --- |
| Reconciliation | Your profile, orders (paged, resumable), daily statistics, payout receipts and the resumable CSV export. |
| Webhook verification | `verify_webhook()` — HMAC-SHA256 over the **raw** body, timestamp window, delivery id. |

It cannot create an order, confirm a payment, move money, rotate a key or refund
anything. That is deliberate: a reconciliation host is the machine with your
ledger, and it should not also be able to mark a payment as received.

Amounts are `decimal.Decimal`, and amounts that come from the API stay the
decimal **strings** the API sent. `float` is rejected with an explanation, not
converted — 18 decimals do not fit in a float, and a rounded amount in a ledger
is a wrong amount.

## Install

The release is a source tarball on the AIPAY site (built from this directory,
reproducibly, with a published sha256):

```bash
curl -fsSLO https://aipay.im/downloads/python/aipay-0.1.0.tar.gz
curl -fsSLO https://aipay.im/downloads/python/aipay-0.1.0.tar.gz.sha256
sha256sum -c aipay-0.1.0.tar.gz.sha256        # verify before installing
pip install ./aipay-0.1.0.tar.gz
```

On a host that cannot reach PyPI, pip's build isolation cannot fetch
`setuptools`; install with the interpreter's own copy instead:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install --no-build-isolation ./aipay-0.1.0.tar.gz
```

Or skip packaging entirely — copy the `aipay/` directory next to your script and
`import aipay` (it is stdlib-only, so nothing else is needed):

```bash
tar xf aipay-0.1.0.tar.gz
cp -r aipay-0.1.0/aipay ./vendor_aipay && PYTHONPATH=./vendor_aipay python3 your_job.py
```

Python 3.8+.

## Quick start

```python
from aipay import Client

client = Client.from_env()          # AIPAY_API_KEY=aipay_sk_…

me = client.profile()
print(me["shopName"], me["addresses"] if "addresses" in me else me.get("recipientAddress"))

for order in client.orders(status="pending"):
    print(order["reference"], order["amount"], order["asset"], order["chainKey"])
```

`orders()` follows `nextPageCursor` exactly and raises rather than returning a
partial scan when the page budget runs out. For a job that resumes, keep the
cursor with the rows:

```python
from aipay import Client

client = Client.from_env()
result = client.reconcile(
    status="confirmed",
    created_from=yesterday_ms,
    on_page=lambda page: db.commit(page["orders"], page["checkpoint"]),
)
# result["checkpoint"]["cursor"] is None when the scan completed;
# otherwise pass it back on the next run.
```

Daily numbers and what is still owed:

```python
stats = client.stats(created_from=start_ms, created_to=end_ms)
print(stats["outstanding"]["pendingOrders"], stats["outstanding"]["assets"])
```

The CSV is the same rows finance already keeps, paged by a response header:

```python
for page in client.csv_pages(status="confirmed", created_from=start_ms, created_to=end_ms):
    write_rows_once(page.rows)          # header once; page.next_cursor is the continuation
```

Payout receipts are money that left your own wallet (a refund or a withdrawal you
signed in the console):

```python
for payout in client.payouts(status="broadcast"):
    print(payout["id"], payout["kind"], payout["amount"], payout["asset"])
```

A payout row is a receipt, not a balance: a transfer you never reported is
invisible to the server, and a missing row is not evidence that no money moved —
the chain is the evidence.

## Verify a webhook

```python
from aipay import verify_webhook

@app.post("/aipay/webhook")
def aipay_webhook():
    raw = request.get_data()                      # the exact bytes, no re-encoding
    event = verify_webhook(request.headers, raw, os.environ["AIPAY_WEBHOOK_SECRET"])
    if event.is_test:
        return "", 200                            # a console probe, never a sale
    if event.name == "order.confirmed" and claim(event.delivery_id):
        fulfil(event.order["reference"], event.amount())
    return "", 200
```

`verify_webhook` raises, it does not return a boolean:

| Exception | Means |
| --- | --- |
| `WebhookSignatureError` | The HMAC does not match: wrong secret, a re-serialised body, or a forgery. |
| `WebhookTimestampError` | Older than 300 s (or more than 60 s in the future): a replay, or a wrong clock. |
| `WebhookPayloadError` | Correctly signed but not the JSON object AIPAY sends. |
| `WebhookEventRejected` | Correctly signed, but not in the `events=` allowlist you passed. |

Rules that matter more than the code:

- **Sign the raw bytes.** `json.loads` then `json.dumps` changes the body, so
  every signature fails. `request.get_data()` / `request.body` / the WSGI input
  stream — not a parsed object.
- **Deduplicate on `event.delivery_id`.** Retries and an operator-triggered
  replay reuse the same id; it is the same logical notification.
- **Switch on `event.name`** (`order.confirmed`, `order.expired`,
  `order.cancelled`, `payout.confirmed`, `payout.failed`) and ignore anything
  else. An explicit `events=("order.confirmed",)` allowlist is available, and it
  will reject `webhook.test` on purpose.
- A `payout.confirmed` event says a transfer **you** signed was seen on chain.
  It carries `custody: "none"`, `executedBy: "merchant_wallet"` and nothing to
  re-execute.

Errors from the API are exceptions carrying the server's own code, so you never
parse prose:

```python
from aipay import ApiError, TransportError

try:
    for order in client.orders(status="pending"):
        ...
except ApiError as error:
    if error.retryable:                        # 408/429/5xx
        sleep(error.retry_after or 5)
    else:
        raise                                  # a fact about the request
except TransportError:
    retry_later()                              # never "the order is missing"
```

## Command line

The same reads from a shell, for an operator or a cron job:

```bash
export AIPAY_API_KEY=aipay_sk_…
python -m aipay orders --status pending
python -m aipay stats --from 2026-12-01 --to 2026-12-02
python -m aipay payouts --status broadcast
python -m aipay discovery --json

# verify one captured delivery (headers from your web server's log)
cat body.json | python -m aipay verify --secret "$AIPAY_WEBHOOK_SECRET" \
  --header "X-AIPAY-Signature: sha256=…" --header "X-AIPAY-Timestamp: 1794037900"
```

Exit codes: `0` verified/ok, `2` the API refused (or misuse), `3` not verified,
`4` network error (retry later).

## Tests

```bash
cd sdk/aipay-python
python3 -m unittest discover -s tests -t .
```

No network and no fixtures to download: the API is a fake transport and the
webhook vectors are computed in the test. What they pin is the contract — raw-body
signing, `nextPageCursor` handling, `Retry-After`, 18-decimal exactness, and that
a float never reaches a ledger.

## What this package will not do

- It does not decide that a payment happened. Only the server does that, by
  reading the chain. There is no `confirm()` here.
- It does not poll. Pages are live; run your reconciliation on a schedule.
- It does not publish keys. `Client` keeps the merchant key in memory and puts it
  in one header; nothing logs it, and `repr()` does not show it.

## Related

- Merchant API reference: <https://aipay.im/docs/merchant-order-service.md>
- The Node watcher SDK (finds payments with your own RPC quota):
  <https://aipay.im/docs/sdk-watch.md>
- A single-file, write-capable reference client (create order, confirm, retry):
  `examples/merchant-python/aipay.py` in the AIPAY repository.
