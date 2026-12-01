// Tron half of the watcher: TronGrid's **index**, not JSON-RPC.
//
// Tron exposes an account-indexed transfer list (`GET /v1/accounts/:address/…`)
// next to the `/wallet/*` RPC calls. That index is what makes Tron different
// from EVM here: a native TRX transfer is discoverable too, because the index
// reports `TransferContract` rows, not only contract logs.
//
// The endpoints and field names below are the ones the server already trusts
// (see src/lib/tron/api.ts and src/lib/tron/verify.ts): `data[].transaction_id`,
// `token_info.address`, `value`, `from`, `to`, `block_timestamp` for TRC20, and
// `raw_data.contract[0].parameter.value.{to_address,amount}` + `ret[0].contractRet`
// for TRX. Nothing here is invented; nothing here decides a payment.

export const DEFAULT_TRON_INDEX_BASE = 'https://api.trongrid.io';

/** The index is ms-based: `min_timestamp` prunes old rows before we see them. */
export const DEFAULT_TRON_LIMIT = 20;

const BASE58_ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';

/**
 * Accept `https://api.trongrid.io`, with or without a trailing slash. A
 * non-http base is refused early: this is an index URL, not a JSON-RPC one, and
 * `tron=https://…` copy/pasted from an EVM example should fail loudly.
 */
export function normalizeBaseUrl(baseUrl) {
  const base = String(baseUrl ?? '').trim().replace(/\/+$/, '');
  if (base === '') return DEFAULT_TRON_INDEX_BASE;
  if (!/^https?:\/\//i.test(base)) {
    throw new Error(`Tron index base must be an http(s) URL, got "${base}"`);
  }
  return base;
}

function decodeBase58(text) {
  let value = BigInt(0);
  for (const char of text) {
    const index = BASE58_ALPHABET.indexOf(char);
    if (index < 0) return null;
    value = value * BigInt(58) + BigInt(index);
  }
  const bytes = [];
  while (value > BigInt(0)) {
    bytes.unshift(Number(value & BigInt(0xff)));
    value >>= BigInt(8);
  }
  // A leading '1' is a leading zero byte, which the loop above cannot produce.
  for (const char of text) {
    if (char !== '1') break;
    bytes.unshift(0);
  }
  return bytes;
}

/**
 * The 20-byte account body in lowercase hex, from either the base58 form (what
 * an order carries) or the `41…` hex form (what TronGrid's non-`visible`
 * responses carry). Null when the string is neither.
 */
export function tronAddressBody(address) {
  const trimmed = String(address ?? '').trim();
  const hex = trimmed.replace(/^0x/, '').toLowerCase();
  if (/^41[0-9a-f]{40}$/.test(hex)) return hex.slice(2);
  if (!/^T[1-9A-HJ-NP-Za-km-z]{33}$/.test(trimmed)) return null;
  const decoded = decodeBase58(trimmed);
  if (!decoded || decoded.length !== 25 || decoded[0] !== 0x41) return null;
  return decoded.slice(1, 21).map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

/**
 * Address equality across the two encodings. Bodies are compared when both
 * sides parse (so `T…` and `41…` are the same account), otherwise the strings
 * are compared case-insensitively — which is what makes a hex contract match
 * forgiving of checksum casing.
 */
function sameTronAddress(left, right) {
  const a = tronAddressBody(left);
  const b = tronAddressBody(right);
  if (a && b) return a === b;
  return String(left ?? '').trim().toLowerCase() === String(right ?? '').trim().toLowerCase();
}

/**
 * `SUCCESS` unless the row says otherwise. Rows without a verdict (the index
 * often has none yet) are not treated as failed — the server re-reads the
 * receipt, so a half-seen transaction becomes a 202, never a confirmation.
 */
function rowVerdict(row) {
  if (row?.result === false) return 'FAILED';
  const verdicts = [row?.ret?.[0]?.contractRet, row?.contractRet, row?.receipt?.result].filter(
    (value) => typeof value === 'string' && value !== '',
  );
  return verdicts.some((value) => value !== 'SUCCESS') ? 'FAILED' : 'SUCCESS';
}

function transferQuery({ minTimestampMs, limit, onlyTo }) {
  const params = new URLSearchParams({ limit: String(limit ?? DEFAULT_TRON_LIMIT) });
  if (onlyTo) params.set('only_to', 'true');
  if (minTimestampMs !== undefined && minTimestampMs !== null && Number.isFinite(Number(minTimestampMs))) {
    params.set('min_timestamp', String(Math.max(0, Math.floor(Number(minTimestampMs)))));
  }
  return params.toString();
}

/** GET against the index. Errors are thrown; the caller decides how to back off. */
async function indexGet(baseUrl, path, { fetchImpl = fetch, apiKey, timeoutMs = 10_000 } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetchImpl(`${normalizeBaseUrl(baseUrl)}${path}`, {
      headers: {
        accept: 'application/json',
        // Keyless TronGrid is rate limited (429/451 under load); a pro key only
        // raises the ceiling, it is never required to read.
        ...(apiKey ? { 'TRON-PRO-API-KEY': String(apiKey) } : {}),
      },
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`TronGrid ${path}: HTTP ${response.status}`);
    const body = await response.json();
    // TronGrid can answer 200 with `{success:false}`. Treating that as "no
    // transfers" would silently hide a payment, so it is an error.
    if (body && body.success === false) {
      throw new Error(`TronGrid ${path}: ${body.error ?? 'request failed'}`);
    }
    return Array.isArray(body?.data) ? body.data : [];
  } finally {
    clearTimeout(timer);
  }
}

/** Indexed TRC20 transfers to (or touching) an address, newest first. */
export async function listTrc20Transfers(
  baseUrl,
  address,
  { minTimestampMs, limit = DEFAULT_TRON_LIMIT, onlyTo = false, fetchImpl = fetch, apiKey } = {},
) {
  const query = transferQuery({ minTimestampMs, limit, onlyTo });
  const rows = await indexGet(
    baseUrl,
    `/v1/accounts/${encodeURIComponent(address)}/transactions/trc20?${query}`,
    { fetchImpl, apiKey },
  );
  return rows.map((row) => trc20Row(row)).filter((row) => row !== null);
}

/** Indexed native TRX transfers to (or touching) an address, newest first. */
export async function listTrxTransfers(
  baseUrl,
  address,
  { minTimestampMs, limit = DEFAULT_TRON_LIMIT, onlyTo = false, fetchImpl = fetch, apiKey } = {},
) {
  const query = transferQuery({ minTimestampMs, limit, onlyTo });
  const rows = await indexGet(
    baseUrl,
    `/v1/accounts/${encodeURIComponent(address)}/transactions?${query}`,
    { fetchImpl, apiKey },
  );
  const out = [];
  for (const row of rows) {
    const contract = row?.raw_data?.contract?.[0];
    // The account history mixes every contract type; only a TRX transfer is a
    // native payment, and only it carries `parameter.value.amount`.
    if (contract?.type !== 'TransferContract') continue;
    const value = contract.parameter?.value ?? {};
    const txId = typeof row?.txID === 'string' ? row.txID : '';
    if (!txId) continue;
    out.push({
      txId,
      from: typeof value.owner_address === 'string' ? value.owner_address : '',
      to: typeof value.to_address === 'string' ? value.to_address : '',
      amountSun: String(typeof value.amount === 'number' ? value.amount : 0),
      contractRet: typeof row?.ret?.[0]?.contractRet === 'string' ? row.ret[0].contractRet : '',
      blockTimestamp: typeof row?.block_timestamp === 'number' ? row.block_timestamp : 0,
    });
  }
  return out;
}

/** Normalize a raw index row (or an already-normalized one) for matching. */
function trc20Row(row) {
  if (!row || typeof row !== 'object') return null;
  const token = row.token_info ?? {};
  const txId =
    typeof row.txId === 'string' ? row.txId : typeof row.transaction_id === 'string' ? row.transaction_id : '';
  if (!txId) return null;
  // `token_info.address` is the contract in raw rows; a normalized row already
  // carries it as `contract`.
  const contract =
    typeof row.contract === 'string' && row.contract !== ''
      ? row.contract
      : typeof token.address === 'string'
        ? token.address
        : '';
  return {
    txId,
    from: typeof row.from === 'string' ? row.from : '',
    to: typeof row.to === 'string' ? row.to : '',
    value: String(row.value ?? '0'),
    contract,
    type: typeof row.type === 'string' ? row.type : '',
    blockTimestamp: Number(row.blockTimestamp ?? row.block_timestamp ?? 0),
  };
}

/** Normalize a raw native row (or an already-normalized one) for matching. */
function trxRow(row) {
  if (!row || typeof row !== 'object') return null;
  if (typeof row.txId === 'string' && row.amountSun !== undefined) {
    return {
      txId: row.txId,
      type: typeof row.type === 'string' ? row.type : 'TransferContract',
      to: typeof row.to === 'string' ? row.to : '',
      amountSun: String(row.amountSun),
    };
  }
  const contract = row.raw_data?.contract?.[0];
  const value = contract?.parameter?.value ?? {};
  const txId = typeof row.txID === 'string' ? row.txID : '';
  if (!txId) return null;
  return {
    txId,
    type: typeof contract?.type === 'string' ? contract.type : '',
    to: typeof value.to_address === 'string' ? value.to_address : '',
    amountSun: String(typeof value.amount === 'number' ? value.amount : 0),
  };
}

/**
 * Is this TRC20 row a transfer of `contract` to `recipient` worth at least
 * `expectedBaseUnits`? Same rules the server applies after re-reading the
 * receipt: right contract, right recipient, not a `TransferFrom`/`Approval`, not
 * a reverted row, and at least the amount (a short amount is never a partial
 * credit).
 */
export function matchTrc20Transfer(row, { recipient, contract, expectedBaseUnits }) {
  const fail = (reason) => ({ ok: false, txHash: '', amountBaseUnits: '0', reason });
  const entry = trc20Row(row);
  if (!entry) return fail('not a TRC20 transfer row');
  if (rowVerdict(row) !== 'SUCCESS') return fail('transaction did not succeed');
  if (entry.type !== '' && entry.type !== 'Transfer') return fail('not a plain Transfer row');
  if (!sameTronAddress(entry.contract, contract)) return fail('different TRC20 contract');
  if (!sameTronAddress(entry.to, recipient)) return fail('not the order recipient');
  let value;
  try {
    value = BigInt(entry.value);
  } catch {
    return fail('unreadable TRC20 amount');
  }
  if (value < BigInt(expectedBaseUnits)) return fail('underpays the order');
  return { ok: true, txHash: entry.txId, amountBaseUnits: value.toString() };
}

/**
 * Is this native row a TRX transfer to `recipient` worth at least
 * `expectedBaseUnits`? Amounts are sun (1 TRX = 1e6).
 */
export function matchTrxTransfer(row, { recipient, expectedBaseUnits }) {
  const fail = (reason) => ({ ok: false, txHash: '', amountBaseUnits: '0', reason });
  const entry = trxRow(row);
  if (!entry) return fail('not a native TRX transfer row');
  if (rowVerdict(row) !== 'SUCCESS') return fail('transaction did not succeed');
  if (entry.type !== '' && entry.type !== 'TransferContract') return fail('not a TRX transfer');
  if (!sameTronAddress(entry.to, recipient)) return fail('not the order recipient');
  let amount;
  try {
    amount = BigInt(entry.amountSun);
  } catch {
    return fail('unreadable TRX amount');
  }
  if (amount <= BigInt(0)) return fail('transfer has no amount');
  if (amount < BigInt(expectedBaseUnits)) return fail('underpays the order');
  return { ok: true, txHash: entry.txId, amountBaseUnits: amount.toString() };
}
