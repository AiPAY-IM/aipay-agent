# Security

This repository ships a runtime, not keys. It contains no wallet, mnemonic,
approval key, state file or deployment credential.

The runtime ships as two bundled `.mjs` files. The build refuses to inline a
module that the bundler did not resolve under `agent/`, `src/lib/` or the
watcher SDK sources, refuses to publish anything but the bundles, the SDK
source and `package.json`, and fails on a credential shape. `manifest.json`
lists every published file with its sha256 so a release can be diffed.

Report problems privately to the operator of the AIPAY deployment you use.
