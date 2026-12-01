# aipay-watch

Merchant-side watcher for **AIPAY cloud orders**. It discovers a payment with
your own RPC quota (on Tron: your own, or the public, TronGrid index) and reports
**only the transaction hash**; AIPAY re-reads the chain and decides. Nothing in
this package can confirm a payment, hold a key or move funds.

Use it when you want confirmations in seconds instead of the 10–60 s server
sweep, or when you have marked your merchant as `watcher: true` (which stops the
AIPAY cron from scanning your pending orders at all — then this SDK, or a payer's
browser, is what discovers the payment).

## What it does

1. On start-up, reads your pending orders **once** (`GET /v1/orders?status=pending`). It follows exact page cursors and reports an error if reconciliation needs more than 20 pages.
   After that it does not poll the API; the chain is what changes.
2. Every `--interval` ms (default 8 s) it scans only your own receiving address:
   - **EVM**: `eth_getLogs` for the ERC-20 `Transfer` topic, filtered by token and
     recipient, from the last scanned block (remembered with `--state`).
   - **Solana**: `getSignaturesForAddress` on your address, then `getTransaction`
     and a balance-delta check for the order's mint (or native lamports).
   - **Tron**: TronGrid's account index — `GET /v1/accounts/<address>/transactions/trc20`
     for TRC20 and `GET /v1/accounts/<address>/transactions` for native TRX — from
     the oldest still-pending order's time minus 60 s. Both TRC20 **and** native TRX
     are discoverable, because the index lists transfers instead of contract logs.
3. When a transfer matches a pending order it calls
   `POST /v1/orders/:reference/confirm { txHash }` — one call per discovered
   payment, never twice for the same hash.
4. Server answers: `200` confirmed · `202` seen but not deep enough (retried
   later) · `409` verification or attribution conflict (logged, not retried).
   `payment_attribution_review` means the server held settlement. Reconcile
   before fulfillment and keep `reviewed:true` out of automatic reports.
   · `429` per-credential budget reached (backs off, then continues).

Optional every-5-minutes reconciliation (`--reconcile`) exists because new
orders appear while the process runs. It is a heartbeat, not a poll loop.

## What it does not do

- **It cannot confirm anything.** A report is an attestation; the server re-reads
  the receipt, the recipient, the amount and the confirmation depth.
- **Native-coin EVM orders are not guessed at.** There are no logs to scan, so
  they need a transaction hash (or a chain with an account indexer, which this
  SDK does not use for EVM). The CLI says so once per chain. Tron is the
  exception: its index does list native TRX transfers, so TRX is discovered.
- **Detection on Solana and Tron matches on amount + recipient**, because an
  `ap_…` order has no per-order on-chain reference on either chain. Two identical
  pending amounts to one address in the same window are ambiguous — use distinct
  amounts (this is an AIPAY-wide caveat).

## Run it

```bash
# EVM merchant, own node
node bin/aipay-watch.mjs \
  --api-key "$AIPAY_API_KEY" \
  --rpc bsc=https://bsc-dataseed.binance.org \
  --state .aipay-watch-state.json

# Every family, read-only first: prints what it would report
node bin/aipay-watch.mjs --read-only \
  --rpc bsc=https://bsc-dataseed.binance.org,solana=https://api.mainnet-beta.solana.com,tron=https://api.trongrid.io

# One pass, for cron
node bin/aipay-watch.mjs --once --api-key "$AIPAY_API_KEY" --rpc bsc=https://…

# Tron: `tron=` is an HTTP index base, not a JSON-RPC endpoint
node bin/aipay-watch.mjs \
  --api-key "$AIPAY_API_KEY" \
  --rpc tron=https://api.trongrid.io \
  --tron-api-key "$TRON_PRO_API_KEY"

# Tron-only merchant: the public index is the default, so `--rpc` can be omitted
node bin/aipay-watch.mjs --api-key "$AIPAY_API_KEY" --chains tron
```

`--rpc tron=<url>` points at TronGrid (or a mirror that speaks the same
`/v1/accounts/…` API); omitting it falls back to `https://api.trongrid.io`. The
keyless public index is rate limited under load (HTTP 429/451), so a TronGrid pro
key via `--tron-api-key` (or `TRON_PRO_API_KEY`) is recommended for anything
busier than a few orders a minute.

`--register-watcher` additionally calls `PATCH /v1/merchants/me {"watcher":true}`
so AIPAY stops sweeping your pending orders. Only do that once this process is
running under a supervisor: while the flag is on, nobody else is looking.

## Embed it

```js
import { createWatcher } from 'aipay-watch';

const watcher = createWatcher({
  apiKey: process.env.AIPAY_API_KEY,
  rpcUrls: { bsc: process.env.BSC_RPC_URL },
  onDiscover: ({ reference, txHash }) => console.log('found', reference, txHash),
  onReport: ({ reference, httpStatus }) => console.log('server said', reference, httpStatus),
});
watcher.track({ reference: 'ap_…', chainKey: 'bsc', recipient: '0x…', tokenAddress: '0x…', amountBaseUnits: '12500000000000000000' });
await watcher.start();      // runs until watcher.stop() or SIGINT
```

`readOnly: true` keeps everything except the confirm call (and needs no API key).
For a Tron order, `tokenAddress: 'native'` means TRX; the watcher then reads the
native index endpoint instead of the TRC20 one, and `--tron-api-key` becomes
`tronApiKey` in the options object.

## Distribution

No npm package by design (one less supply-chain surface). Download
`aipay-watch-<version>.tgz` from <https://aipay.im/downloads/> or the
`aipay-agent` GitHub release, verify the `.sha256`, and extract — or run
`install-sdk.sh`. The source in this directory is the same code that ships; the
tarball's file list and hashes are in `sdk-latest.json`.
