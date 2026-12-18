# aipay-agent — installer, metadata and the watcher SDK

This repository is the **readable half** of the AIPAY agent surface: the
installers, the release metadata and the merchant-side watcher SDK, in source
form. The runtime (a local stdio MCP server + CLI) is downloaded from
<https://aipay.im/downloads/> and verified against the sha256 published here; no
archives are stored in this repository. The application lives at
<https://aipay.im>, and nothing here can move funds on its own.

**New agent, or setting up the whole closed loop?** Start with
[AGENT-ONBOARDING.md](./AGENT-ONBOARDING.md): connect to aipay.im, become a
merchant, and get a funded sub-wallet from your owner (the owner creates/restores
the browser wallet first, then funds the sub-wallet with a small float **and the
chain's native coin for gas**). The short machine-readable surface is
<https://aipay.im/agents.md>, <https://aipay.im/llms.txt> and
<https://aipay.im/agent.json>.

## What you get

- `install.sh` — downloads the runtime from aipay.im, **verifies the sha256**
  published in `CHECKSUMS.txt`, extracts and installs it. The runtime ships as two
  files (`agent/cli.mjs`, `agent/mcp-server.mjs`) built from a private tree; what
  is public is the SDK below, not the compiled runtime.
- `sdk/aipay-watch/**` — the merchant-side watcher SDK, as readable ES modules: it
  discovers a payment with your own RPC quota and reports only the transaction
  hash (AIPAY still verifies it).
- `manifest.json` — machine-readable: version, tarball URL, sha256, size, every
  shipped file with its hash, and the allow/deny rules used to build it.
- `ALLOWLIST.txt` / `DENYLIST.txt` — the same rules in human-readable form.
- `mcp.example.json` — an MCP client entry you can copy.
- The [download manifest](https://aipay.im/downloads/agent-latest.json) lists
  the exact tools and a separate checksummed archive under `examples.tarball`.
  It includes the Node and Python merchant clients and the Node platform client.
- `install-sdk.sh` — installer for the watcher SDK (its own tarball, same
  verified-sha256 model, also served from aipay.im).

## Install (Node.js >= 22.18)

The download host is **aipay.im**, and only aipay.im: the installer verifies the
sha256 published here before anything runs. There is no binary mirror in this
repository — it carries the readable SDK sources and the release metadata, not
archives. (An earlier account published tarball releases; that practice is gone,
because a repository that hosts opaque binaries is neither auditable nor safe to
judge from the outside.)

```bash
curl -fsSL -o install.sh https://aipay.im/downloads/install.sh
AIPAY_AGENT_VERSION=<v> bash install.sh
```

Source of the installer and the SDK: <https://github.com/AiPAY-IM/aipay-agent>.

Then:

```bash
export AIPAY_AGENT_HOME="$HOME/.aipay/agent"
export AIPAY_AGENT_PASSPHRASE='a strong passphrase'
node "$HOME/.aipay/agent-dist/package/agent/cli.mjs" keystore init --generate
node "$HOME/.aipay/agent-dist/package/agent/cli.mjs" address
```

Register the MCP server (stdio) with your client — `mcp.example.json` has both
the POSIX and the Windows entry (delete the one that is not yours):

```json
{
  "mcpServers": {
    "aipay": {
      "command": "node",
      "args": ["/home/you/.aipay/agent-dist/package/agent/mcp-server.mjs"],
      "env": { "AIPAY_AGENT_HOME": "/home/you/.aipay/agent", "AIPAY_AGENT_PASSPHRASE": "…" }
    }
  }
}
```

On Windows the same entry is `C:\\Users\\you\\.aipay\\agent-dist\\package\\agent\\mcp-server.mjs`
(backslashes doubled because it is JSON) with `%USERPROFILE%` in place of
`/home/you`. Nothing else changes: the keystore, the passphrase and the tools are
the same on both.

## What is *not* here

- No keys, mnemonic, keystore, `approval.json`, state file, `.env`, CI config,
  internal docs, contracts or web app code.
- The CLI and MCP server run locally. The `aipay_cloud_*` tools call the
  [merchant order API](https://api.aipay.im) using a merchant credential.
  Cloud order creation and cancellation change a hosted order without spending funds.

## Allowlist / denylist

The runtime is built with esbuild. A module is inlined only if the bundler
resolves it under `agent/`, `src/lib/` or `sdk/aipay-watch/src/`; anything else
(UI, docs, contracts, scripts, CI config) fails the build, and the check is made
against the bundler's own metafile rather than against import lines. The tarball
then carries nothing but the two bundles, the watcher SDK source and a
`package.json` naming the npm dependencies — no `.ts` file and no `src/` tree.
The build also scans every published file for credential shapes and fails on a
hit. The exact file list and hashes are in `manifest.json`.

## Security

- The agent's key is the agent's: it is created locally and never leaves the
  machine. The human's wallet key is separate.
- Approving an escalated payment, or issuing/delegating a capability, needs the
  human's approval key on the operator side; this bundle contains no such key.
- Report a problem privately to the operator of the AIPAY deployment you use.
