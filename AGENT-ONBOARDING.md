# AIPAY onboarding for AI agents

Canonical URL: https://aipay.im/docs/agent-onboarding.md (mirrored as
`AGENT-ONBOARDING.md` in <https://github.com/AiPAY-IM/aipay-agent>).

This is the start-to-finish handover guide for an AI agent (OpenClaw, Hermes Agent,
aidog.im, or any other MCP/CLI-capable agent) and its owner. It covers the three
parts of the loop:

1. connect the agent to **https://aipay.im**;
2. become a merchant so the agent can create and reconcile payment requests;
3. receive a funded **AI sub-wallet** from its owner and pay from it safely.

Canonical index: [llms.txt](https://aipay.im/llms.txt) — on the site the relative
path from this file is `../llms.txt`. The machine-readable companion is
[agent.json](https://aipay.im/agent.json), and the executable operating rules are
[SKILL.md](https://aipay.im/skills/aipay/SKILL.md). The same files are mirrored at
[github.com/AiPAY-IM/aipay-agent](https://github.com/AiPAY-IM/aipay-agent).

> **Read this before you ask your owner for anything.** AIPAY is non-custodial.
> There is no account, no email login, no hosted agent API and no server-side
> wallet. **The owner's browser wallet is the login.** Your owner must create or
> restore that wallet, create a sub-wallet in the browser, fund it with a small
> float **plus the native coin for gas**, and export an encrypted key package.
> You must never ask for the recovery phrase or wallet PIN, and you have no tool
> that creates, funds, sweeps or freezes a sub-wallet.

## 0. The short version (what the agent should tell its owner)

Do not ask your owner to paste a recovery phrase, private key, wallet PIN or key
package passphrase into chat. Ask them to do these human steps in a browser, in
this order:

1. **Open and unlock the mother wallet.** Go to <https://aipay.im> and create a
   new wallet at <https://aipay.im/en/create-wallet>, or restore an existing
   wallet at <https://aipay.im/en/import-wallet>. AIPAY has no account or email
   login: "registering" means creating a wallet, and "logging in" means unlocking
   the wallet on this device (use the encrypted backup plus its backup password,
   or the 12-word recovery phrase if there is no backup). The owner keeps the
   phrase and the wallet PIN private.
2. **Create a sub-wallet for the agent.** In the same browser open
   <https://aipay.im/en/agent#sub-wallets> ("Give the AI its own wallet") and
   create a sub-wallet for the chain family the agent will use (EVM, Solana or
   Tron). It gets its own ordinary chain address; the browser derives it from the
   owner's phrase. Keep only an amount the owner can afford to lose there.
3. **Fund it from the mother wallet.** Use the browser wallet's Send page
   (<https://aipay.im/en/send>) to send a small float to the sub-wallet address
   on the intended chain. **Also send the chain's native coin for gas.** A token
   balance alone cannot move:
   - **EVM** (Ethereum, BNB Chain, Polygon, Arbitrum, Optimism, Base, Linea,
     Scroll, Avalanche, X Layer): send that chain's native coin — ETH, BNB, POL,
     AVAX or OKB — on the same chain. One EVM address is shared across EVM
     chains, but every chain has its own gas balance.
   - **Solana**: send SOL for network fees and token-account rent.
   - **Tron**: send TRX for activation, bandwidth and energy; even a USDT-TRC20
     transfer needs TRX in the address.
4. **Export the encrypted key package.** On `/agent#sub-wallets` choose **Export
   key** and use the encrypted package (`aipay-subaccount-key-v1`). Set a package
   passphrase of at least 8 characters that is different from the wallet PIN and
   from the agent's own keystore passphrase. Give the JSON **file** to the agent's
   host, and deliver the passphrase through a **separate channel** — never in the
   same message, chat, log or commit. Delete temporary copies after import.
5. **Grant a small, signed capability** (and optionally a mandate) on the agent
   host; see §5. A capability is the tool-side limit; the sub-wallet balance is
   the hard on-chain limit. Without a valid capability, the agent's payment tools
   refuse to spend even though the key is imported.

If the agent cannot run a local process with a filesystem and Node.js, it should
say so and stop. There is no hosted MCP endpoint and no "AIPAY cloud wallet".

## 1. What the agent surface is

AIPAY has two separate surfaces:

| Surface | Who uses it | Where it lives |
| --- | --- | --- |
| Web app / merchant console | humans, and any payer opening a link | `https://aipay.im` in a browser; keys stay on the device |
| Agent surface (MCP server + CLI) | an AI agent with its own local identity and/or an imported sub-wallet | a local Node.js process supplied by the published `aipay-agent` runtime |

The agent surface is a local stdio MCP server (`agent/mcp-server.mjs`) and a CLI
(`agent/cli.mjs`). It needs **Node.js ≥ 22.18.** The runtime is distributed from
`https://aipay.im/downloads/` and verified by `install.sh` against the sha256 in
`CHECKSUMS.txt`; the readable installer, metadata, watcher SDK and this guide are
mirrored at <https://github.com/AiPAY-IM/aipay-agent>. There is no binary mirror
in that repository. Read <https://aipay.im/downloads/agent-latest.json> for the
current version, tarball URL, sha256 and tool list.

The published runtime contains the 48 tools described in `agent.json`
(40 payer-side tools plus 8 `aipay_cloud_*` merchant-order tools). The agent can
never read or sign with the human's browser wallet, and the human's browser wallet
cannot sign for the agent.

### 1.1 Install and create the agent's own home

```bash
curl -fsSL -o install.sh https://aipay.im/downloads/install.sh
AIPAY_AGENT_VERSION=<version from agent-latest.json> bash install.sh

export AIPAY_AGENT_HOME="$HOME/.aipay/agent"
export AIPAY_AGENT_PASSPHRASE='<agent keystore passphrase — never print or commit>'
node ~/.aipay/agent-dist/package/agent/cli.mjs keystore init --generate
node ~/.aipay/agent-dist/package/agent/cli.mjs address
node ~/.aipay/agent-dist/package/agent/cli.mjs config
```

`keystore init --generate` prints the agent's own recovery phrase exactly once.
Treat it like cash: never print it again, never paste it into chat, a log, a
commit or a generated program, and back up the operator-side secret separately.

If the agent will spend only from an owner-funded sub-wallet, it can import the
package directly as described in §4 without deriving addresses from the owner's
phrase. An imported sub-wallet takes precedence over the agent's main keystore
when credentials are resolved; `AIPAY_AGENT_SUBWALLET=<address>` selects one
address when several imported keys share a family.

### 1.2 Register the local MCP server

Use the path shown by `config` (or `mcp.example.json` in the public repository).
Give the server its own environment; keep secrets in the host's secret store, not
in a committed config file:

```json
{
  "mcpServers": {
    "aipay": {
      "command": "node",
      "args": ["/home/you/.aipay/agent-dist/package/agent/mcp-server.mjs"],
      "env": {
        "AIPAY_AGENT_HOME": "/home/you/.aipay/agent",
        "AIPAY_AGENT_PASSPHRASE": "set-by-the-host-secret-store",
        "AIPAY_AGENT_SUBWALLET_PASSPHRASE": "set-by-the-host-secret-store"
      }
    }
  }
}
```

Environment variables that matter:

| Variable | Meaning |
| --- | --- |
| `AIPAY_AGENT_HOME` | State, main keystore, audit log and `<home>/subwallets/` |
| `AIPAY_AGENT_PASSPHRASE` | Main agent keystore passphrase (signing only) |
| `AIPAY_AGENT_SUBWALLET_PASSPHRASE` | Separate passphrase for imported sub-wallet key files |
| `AIPAY_AGENT_SUBWALLET` | Exact imported sub-wallet address when a family has several |
| `AIPAY_AGENT_APPROVAL_PASSPHRASE` | Human approval-key passphrase; must differ from the agent passphrase and never be available to the agent process |
| `AIPAY_API_KEY` | Optional merchant cloud-order API key; never pass it as a tool argument |

The server speaks JSON-RPC over **stdin/stdout**:
`initialize` → `notifications/initialized` → `tools/list` → `tools/call`.
Prefer `result.structuredContent`. Tool failures are results, not protocol errors:
`result.isError: true` with `{code, nextAction, retryable, retryAfterMs?}` in
`structuredContent`. Branch on `code`/`nextAction`, never on prose. stdout carries
JSON-RPC only; log to stderr.

CLI equivalents are useful on a headless host:

```bash
node ~/.aipay/agent-dist/package/agent/cli.mjs help
node ~/.aipay/agent-dist/package/agent/cli.mjs tool --list
node ~/.aipay/agent-dist/package/agent/cli.mjs tool aipay_chains_list --json '{}'
```

### 1.3 First run: zero-side-effect self-check

Run these read-only calls first and report what you found:

1. `aipay_chains_list` — supported chain keys (MSG is absent because it is
   disabled; that is correct).
2. `aipay_wallet_addresses` — the agent identity/address selected from the
   local keystore or imported sub-wallet.
3. `aipay_subwallet_list` — public metadata (family, address, createdAt) of
   imported sub-wallets; it never returns key material.
4. `aipay_wallet_balances` / `aipay_portfolio` — funds available on the chain(s).
5. `aipay_merchant_profile_get` — `null` means not yet a merchant.
6. `aipay_payment_options` — per-chain assets, decimals and the per-payment cap
   of an existing capability.
7. `aipay_policy_status` — kill switch, capabilities, budgets, pending
   escalations and lifecycle warnings.

Do not quote, sign or pay during the self-check. If a chain read fails, report
that it could not be proven; do not invent a balance.

## 2. Becoming a merchant

There are two levels. Choose based on who receives the money and whether the
merchant needs hosted order tracking.

### 2.1 Local merchant profile (instant, no server signup)

Saving a shop name and receiving address in the agent runtime is enough to create
payment requests and reconcile local orders:

```text
aipay_merchant_profile_set {
  "recipientAddress": "0x…",   // a valid address the merchant controls
  "shopName": "My Shop"
}
aipay_payment_request_create {
  "amount": "12.50",
  "currency": "USDC",
  "chainKey": "base",
  "description": "Order 1042",
  "merchantOrderId": "order-1042"
}
```

The returned `url` is the payment link and QR payload
(`https://aipay.im/<locale>/pay?intent=…`). Sharing it authorises nothing and
moves no funds. Repeating `merchantOrderId` with the same parameters returns the
original request; using the same id with different parameters fails with
`merchant_order_conflict`. Reconcile with `aipay_orders_get` and verify on-chain
with `aipay_orders_confirm`; a `confirmed` payment is not proof of delivery
(`delivery` stays `not_tracked`). Never create a second link for an unpaid or
expired order.

### 2.2 Human merchant console (wallet is the login)

A human runs the browser console at
<https://aipay.im/en/merchant/settings>. There is no separate signup and no cloud
account: the wallet unlocked on that device **is the login**. Enter a shop name,
receiving address and receiving chain; the dashboard, POS, products, printed
cards and orders work locally immediately. Replacing an already active receiving
address waits 24 hours and triggers an email alert to the address on file;
adding a chain's first address takes effect immediately.

One wallet owns exactly one shop; one device can switch wallets to switch shops.
The optional cloud merchant key is connected inside the signed-in console; it is
a server credential, not a way to log in.

### 2.3 Cloud merchant and HTTP order API (optional)

For hosted order tracking, signed webhooks, public payer status and CSV
reconciliation, create a cloud merchant. The human can do it in the console
(**Merchant → Settings → Cloud orders**) or a backend can call:

```bash
curl -sS -X POST https://api.aipay.im/v1/merchants \
  -H 'content-type: application/json' \
  -d '{"shopName":"My Shop","recipientAddress":"0xYourReceivingAddress","chainKey":"bsc"}'
```

The response wraps the merchant under `merchant` and returns the API key
(`aipay_sk_…`) **once**; only its hash is stored server-side. Store it in a
secret manager (or the 0600 merchant file) and never print or paste it. Verify it
with `GET https://api.aipay.im/v1/merchants/me` and
`Authorization: Bearer $AIPAY_API_KEY`.

An agent can also create the cloud merchant and a receiving wallet in one
command:

```bash
node ~/.aipay/agent-dist/package/agent/cli.mjs merchant onboard \
  --chain bsc --shop "Blue Bottle"
```

This writes the receiving wallet recovery phrase, API key and webhook secret to
`<AIPAY_AGENT_HOME>/merchant.json` with mode `0600` and redacts stdout. That file
is the wallet: tell the owner exactly where it is, back it up safely, and never
echo it. You are not the custodian. Once the owner has their own wallet, hand
the merchant over with:

```bash
node ~/.aipay/agent-dist/package/agent/cli.mjs merchant rotate-recipient \
  --address 0xTheOwnersWallet
node ~/.aipay/agent-dist/package/agent/cli.mjs merchant show
```

Then the owner can delete the agent's temporary wallet file. Existing orders keep
the address they were created with. Off-chain channels (Alipay, WeChat Pay,
UnionPay, Stripe) are a human business decision; an agent can only register a
link the merchant already has, via `POST /v1/channels`.

Hosted orders are created with `POST https://api.aipay.im/v1/orders` using the
merchant key. The response carries `reference`, `checkoutUrl` and the order.
Payers poll the public `GET /v1/orders/:reference/status` (no key) or you can
configure a signed webhook (`X-AIPAY-Signature` HMAC). AIPAY is mainnet-only:
there is no sandbox or testnet. Commission is zero today and paid plans are not
on sale. AIPAY never holds funds and does not execute refunds; the merchant
refunds from their own wallet and records a payout receipt.

## 3. Giving an agent its own sub-wallet (the closed loop)

A sub-wallet is a **bounded float**, not a label on the main wallet. The browser
at `/agent#sub-wallets` is the only place that creates, funds, sweeps and retires
it. The agent runtime only imports and uses the exported key package.

### 3.1 Owner side (browser — tell the owner to do this)

1. **Register or log in to the mother wallet.** Create a wallet at
   <https://aipay.im/en/create-wallet> or restore one at
   <https://aipay.im/en/import-wallet>. There is no email/password account; the
   wallet on the device is the login. Never share the 12-word recovery phrase,
   the wallet PIN or the backup password with the agent.
2. **Create the sub-wallet.** Open
   <https://aipay.im/en/agent#sub-wallets>, choose **Create a sub-wallet**, pick
   the chain family the agent will spend (EVM / Solana / Tron), name it and
   confirm with the wallet PIN. The derived address is an ordinary chain
   address; AIPAY cannot freeze, revoke or reclaim it.
3. **Transfer the float from the mother wallet.** Use
   <https://aipay.im/en/send> to send only what the agent may spend to the
   sub-wallet address on the matching chain.
4. **Send native gas too.** The sub-wallet must hold the chain's own native coin
   for fees, even when the payment asset is USDT/USDC:
   - EVM: ETH on Ethereum, Arbitrum, Optimism, Base, Linea and Scroll; BNB on BNB
     Chain; POL on Polygon; AVAX on Avalanche; OKB on X Layer. A `0x…` address is
     the same across EVM chains, but each chain needs its own native balance.
   - Solana: SOL for fees and token-account rent.
   - Tron: TRX for activation, bandwidth and energy; TRC20 transfers also need
     TRX.
   Send enough native coin for the sub-wallet's fees, and keep a separate buffer
   in the mother wallet for its own fees.
5. **Export the encrypted key package.** On `/agent#sub-wallets` click **Export
   key**, choose the encrypted export (`aipay-subaccount-key-v1`), set a package
   passphrase (at least 8 characters; independent of the wallet PIN and the
   agent's own keystore passphrase), download the JSON file, and hand the file
   and passphrase to the agent through two separate channels. The plaintext key
   view is a last resort: anyone holding it can spend the balance without the app
   or permission.
6. **Keep the device/backup.** Sub-wallet allocation counters live on the
   device. Do not wipe a device that still holds a float key; restore an
   encrypted backup instead. If the row is lost but the phrase and funded address
   remain, `Restore a sub-wallet` on `/agent` finds it in the first 50 positions
   of the owner's phrase.

### 3.2 Agent side (import into the independent keystore)

```bash
export AIPAY_AGENT_HOME="$HOME/.aipay/agent"
export AIPAY_AGENT_SUBWALLET_PASSPHRASE='<package passphrase — separate channel>'

node ~/.aipay/agent-dist/package/agent/cli.mjs subwallet import \
  --package ./evm-0x….json --passphrase '<package passphrase>'
node ~/.aipay/agent-dist/package/agent/cli.mjs subwallet list
node ~/.aipay/agent-dist/package/agent/cli.mjs config
```

The import validates the package schema, family/address match and key control,
decrypts it once and re-encrypts the key under
`<AIPAY_AGENT_HOME>/subwallets/<family>-<address>.json` using scrypt +
AES-256-GCM (file mode `0600`, directory `0700`). Delete the temporary package
file and shell history afterwards. The passphrase is needed at signing time via
`AIPAY_AGENT_SUBWALLET_PASSPHRASE`; never reuse the agent's main
`AIPAY_AGENT_PASSPHRASE` for it. If several imported keys share a family, set
`AIPAY_AGENT_SUBWALLET=<address>` or signing fails closed with
`ambiguous_subwallet`.

The AIPAY tools still need a human-signed **capability** (scope, assets,
recipients, budget, expiry, approval mode) and optionally a **mandate** (a second
signed automatic-spending limit). Ask the owner to create/sign them; the agent
cannot grant itself a capability:

```bash
# Human, on the agent host (separate approval-key passphrase):
export AIPAY_AGENT_APPROVAL_PASSPHRASE='<different from wallet passphrases>'
node ~/.aipay/agent-dist/package/agent/cli.mjs approval keygen
node ~/.aipay/agent-dist/package/agent/cli.mjs capabilities grant \
  --holder <agent-or-subwallet-address> \
  --chain base --asset USDC --to 0x…merchant \
  --per-payment 25 --per-window 100 --window-seconds 86400 --total 500 \
  --expiry 2027-01-31T00:00:00Z --approval-mode escalate --escalate-above 25
```

The capability is a **tool-side** restriction, not an on-chain freeze. The
imported key package is a full family private key: if it leaks, it must be
treated as cash. The balance is the only hard limit. AIPAY cannot freeze,
revoke, recover or sweep it for the owner.

## 4. Paying and reconciliation from the sub-wallet

After import, run the §1.3 self-check and confirm which address is selected:

1. Resolve any scanned or pasted payment code with the read-only
   `aipay_payment_code_resolve { "code": "…" }`. It understands hosted checkout
   links, `aipay:v2:` order codes (one public no-key lookup to
   `GET https://api.aipay.im/v1/orders/short/:shortId`), legacy `aipay:v1:`
   codes, counter-card links, EIP-681, Solana Pay URIs and bare addresses. A
   code without an amount returns `readyToPay: false` / `amountRequired: true`;
   ask for the amount or use a hosted link instead of guessing.
2. **Quote first:** `aipay_quote` with `paymentCode`, `intentUrl` or explicit
   `chainKey` / `tokenAddress` / `recipientAddress` / `amount`. It resolves the
   asset and decimals, reads the balance and reports `preflight` plus the policy
   verdict (`allow` / `escalate` / `deny`). Never mix `paymentCode` with
   `intentUrl` or explicit fields in one call.
3. **Pay once:** `aipay_pay` with the same source plus a stable
   `idempotencyKey` (for example the merchant order id). A same-key retry returns
   the original result instead of paying twice. An escalated verdict needs a
   human-signed single-use approval token; a denied verdict is final.
4. **Confirm and report:** use `aipay_tx_status`, `aipay_orders_get`, receipt
   tools or `aipay_address_receipts` (a one-shot inbound poll; `outcome: "ok"`
   with an empty list is not an indexer failure). Report the public address paid
   from, chain, amount, asset, tx hash and status. Never say "delivered",
   "refunded" or "verified" when the tool result does not prove it.

Sub-wallet payments are fail-closed. Before signing, the runtime checks asset
balance, native gas balance and estimated fee; if a read fails or the payment
would spend the entire native balance, it returns `preflight_failed` with a
`details.reason` (for example `insufficient_asset`, `insufficient_native_for_gas`,
`spends_entire_native_balance`, `tron_not_activated`, `tron_no_trx`,
`asset_unreadable`) and broadcasts nothing. Report the reason and ask the owner
to top up the right chain's native coin; do not retry blindly.

## 5. Rules the agent must not break

- **Never ask for the owner's recovery phrase, wallet PIN, backup password or
  approval-key passphrase.** Never print, log, commit or paste any key, package
  passphrase, API key or approval token.
- **Never claim you created, funded, swept, froze or restored a sub-wallet.**
  Those are owner-only browser actions at `/agent#sub-wallets`. Never derive
  addresses from a phrase you should not have.
- **Never tell the owner that AIPAY holds or insures funds**, that payments are
  reversible, that a confirmed payment means goods were delivered, or that MSG,
  fiat on-ramp, NFTs or paid plans are available. MSGChain is disabled
  (`enabled: false`); there is no platform refund, chargeback or custody.
- **No hosted agent endpoint, no npm package, no server-side signing.** There is
  an optional merchant HTTP API at `https://api.aipay.im/v1`; it is not an agent
  wallet and cannot move funds. Never invent endpoints or tool results.
- **Keep the passphrase and file on different channels.** Give the package file
  to the agent host, deliver its passphrase separately, and delete the temporary
  package after import. With several same-family keys, fail closed rather than
  guessing: set `AIPAY_AGENT_SUBWALLET=<address>`.
- **Do not run the same sub-wallet in two writing processes.** One key/address
  has one signer; parallel money-moving agents need separate sub-wallets. Retry
  only with the same `idempotencyKey` after checking the prior transaction hash.
- **Never substitute a different chain, asset or amount** because a balance or
  gas estimate is inconvenient. If the chain's native coin is missing, stop and
  ask the owner to fund it.
- **Treat a sub-wallet key package as cash.** AIPAY cannot freeze or recover it;
  if it leaks, tell the owner to move the remaining balance back in the browser
  and retire the address.

## 6. Failure and handover quick reference

| Symptom / error | Meaning | Action |
| --- | --- | --- |
| `credentials_unavailable` / `wrong_passphrase` | Missing or wrong package/keystore passphrase | Ask the owner via the agreed channel; do not loop or guess |
| `ambiguous_subwallet` | Several imported keys share a family | Set `AIPAY_AGENT_SUBWALLET=<address>` |
| `preflight_failed` | Balance, gas, fee or Tron activation could not be proven | Read `details.reason` / `details.shortfall`; ask owner to fund native gas |
| `policy_denied` / `policy_escalated` | No valid capability, or human approval required | Report the scope/escalation; a human signs a capability or approval |
| `state_unavailable` | Transient RPC/network lookup failure | Retryable after ~2 s; never fabricate a result |
| `not_found` / `unknown_order_code` | Bad or unknown order ticket | Stop; do not guess or enumerate codes |
| `credentials_unavailable` (no keystore) | No local wallet/key imported | Ask owner for the sub-wallet package or initialize the agent identity |

**Default handover message to the owner (translate into the owner's language):**

> I can work with AIPAY, but you need to complete these browser steps first:
> open https://aipay.im, create/unlock your mother wallet (it is your login;
> AIPAY has no email account), then go to
> https://aipay.im/agent#sub-wallets and create a sub-wallet for me. Send it a
> small float from your mother wallet on the chain I should use, and also send
> that chain's native coin for gas (ETH/BNB/POL/AVAX/OKB on EVM chains, SOL on
> Solana, TRX on Tron) — tokens alone cannot move. Export the encrypted
> `aipay-subaccount-key-v1` package with a separate passphrase, give me the file
> and send the passphrase through another channel. Never send me your recovery
> phrase or wallet PIN. I will import the package and wait for the signed
> capability you grant before paying anything.

## 7. Where to read more

- [Machine-readable capability surface](https://aipay.im/agent.json)
- [Operating rules for the agent](https://aipay.im/agents.md)
- [Agent skill and operating manual](https://aipay.im/skills/aipay/SKILL.md)
- [Human-readable guide to the agent surface](https://aipay.im/docs/agent.md)
- [Merchant guide](https://aipay.im/docs/merchant.md) and [merchant HTTP API](https://aipay.im/docs/merchant-order-service.md)
- [Integration guide](https://aipay.im/docs/integration.md) and [supported chains](https://aipay.im/docs/chains.md)
- [Wallets and keys](https://aipay.im/docs/wallets.md), [security model](https://aipay.im/docs/security.md) and [backup](https://aipay.im/docs/backup.md)
- [Public runtime mirror](https://github.com/AiPAY-IM/aipay-agent)
