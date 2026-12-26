# Bitunix signer (bitunix)

Bitunix signs every private REST request with a per-request SHA256
signature, which Muse's Secure Vault flow cannot reproduce on egress,
so there is no vault connector for Bitunix. Instead a small signing
helper runs on hobby-vm, where the secret lives in normal
operation; root access to that host can still copy it, and a
copied key must be revoked on Bitunix (see Revocation).

## Layout

- Script (local copy): `~/workspace/bitunix/bitunix.py`
- Deployed: `/opt/bitunix/bitunix.py` (0700, root:root)
- Credentials: `/opt/bitunix/credentials.json` (0600, root:root)
  `{"apiKey": "...", "secretKey": "..."}`
- hobby-vm public IP: <your-static-ip> (static; usable on the Bitunix IP whitelist)

## How it works

`bitunix.py METHOD PATH [--params k=v ...] [--data '{...}'] [--public]`
reads the credentials file, computes nonce (32-char alphanumeric) and
timestamp (ms), builds the signature per Bitunix docs:

- `digest = SHA256(nonce + timestamp + apiKey + queryParams + body)`
- `sign = SHA256(digest + secretKey)`
- queryParams: params sorted ascending by ASCII key, concatenated key+value
- body: compact JSON, all spaces removed (empty string for GET)

and calls `https://fapi.bitunix.com`. The secret is never printed or
logged. Invoked from the Muse VM over SSH as root, directly:
`/opt/bitunix/bitunix.py ...`. Empty credentials exit 2.

## Verified Nov 24, 2026

- Public: `GET /api/v1/futures/market/tickers --params symbols=BTCUSDT --public`
  returns code 0 Success with live BTCUSDT data.
- Public klines verified Nov 24, 2026: `GET /api/v1/futures/market/kline`
  with symbol, interval, startTime, endTime returns code 0 with real 1h
  candles. (Found and fixed a bug the same day: repeated `--params`
  flags overwrote each other, so only the last one reached the API.)
- Authenticated test verified Nov 24, 2026: the user filled in credentials.json
  himself, then `GET /api/v1/futures/account --params marginCoin=USDT`
  returned code 0 Success (available ~1312.63 USDT, no open positions,
  position mode HEDGE). Signing works end to end.
- Key is Trade-only, no withdrawals. IP allowlist enabled by the
  owner Dec 25, 2026 with the signer host's static IP, so the key
  only works from hobby-vm (signed requests leave from there, not
  from the Muse VM, whose egress IP rotates). Signed account and
  position reads from the signer verified working after enabling.
  If the host IP changes, update the allowlist or signed requests
  fail.

## Revocation

Delete the API key on Bitunix (API Management) to revoke it;
deleting `/opt/bitunix/credentials.json` only kills the signer's
access and does not un-copy a copied key. Any suspected copy
means the key itself is revoked on Bitunix.
