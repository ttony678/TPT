#!/usr/bin/env python3
"""Bitunix API signer for hobby-vm.

Signs Bitunix private REST requests and performs them against
https://fapi.bitunix.com. The API key and secret live only in
/opt/bitunix/credentials.json (0600, owned by the apps user) and are
never printed, logged, or returned. This script only ever sends the
key in the api-key header to Bitunix and uses the secret to compute
the per-request signature.

Usage:
  bitunix.py METHOD PATH [--params k=v ...] [--data '{"json":...}'] [--public]
  bitunix.py GET /api/v1/futures/market/get_tickers --params symbol=BTCUSDT --public
  bitunix.py GET /api/v1/futures/account --params marginCoin=USDT
  bitunix.py POST /api/v1/futures/trade/place_order --data '{"symbol":"BTCUSDT",...}'

Signing (Bitunix docs):
  digest = SHA256(nonce + timestamp + apiKey + queryParams + body)
  sign   = SHA256(digest + secretKey)
  queryParams: params sorted ascending by ASCII key, concatenated key+value
  body: compact JSON string with all spaces removed (empty string for GET)
  nonce: random 32-char alphanumeric; timestamp: current time in ms.
"""

import argparse
import hashlib
import json
import secrets
import string
import sys
import time
import urllib.error
import urllib.request

BASE_URL = "https://fapi.bitunix.com"
CREDENTIALS_PATH = "/opt/bitunix/credentials.json"


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_credentials(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            creds = json.load(f)
    except FileNotFoundError:
        print("error: credentials file not found: %s" % path, file=sys.stderr)
        sys.exit(2)
    except (ValueError, OSError) as e:
        print("error: cannot read credentials file: %s" % e, file=sys.stderr)
        sys.exit(2)
    api_key = creds.get("apiKey", "")
    secret_key = creds.get("secretKey", "")
    if not api_key or not secret_key:
        print("error: credentials file has an empty apiKey or secretKey",
              file=sys.stderr)
        sys.exit(2)
    return api_key, secret_key


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def main():
    parser = argparse.ArgumentParser(description="Bitunix API signer")
    parser.add_argument("method", choices=["GET", "POST"])
    parser.add_argument("path", help="API path, e.g. /api/v1/futures/account")
    parser.add_argument("--params", nargs="*", action="append", default=[],
                        help="query params as k=v (repeatable)")
    parser.add_argument("--data", default="",
                        help="POST body as a JSON string")
    parser.add_argument("--public", action="store_true",
                        help="skip auth headers (public endpoints)")
    parser.add_argument("--credentials", default=CREDENTIALS_PATH)
    args = parser.parse_args()

    params = {}
    for item in [entry for group in args.params for entry in group]:
        if "=" not in item:
            print("error: --params entries must be k=v", file=sys.stderr)
            sys.exit(2)
        key, value = item.split("=", 1)
        params[key] = value

    body = ""
    data_bytes = None
    if args.method == "POST":
        try:
            body_obj = json.loads(args.data) if args.data else {}
        except ValueError as e:
            print("error: --data is not valid JSON: %s" % e, file=sys.stderr)
            sys.exit(2)
        body = json.dumps(body_obj, separators=(",", ":"))
        data_bytes = body.encode("utf-8")

    query_string = ""
    if params:
        query_string = "?" + "&".join(
            "%s=%s" % (k, params[k]) for k in sorted(params))
    url = BASE_URL + args.path + query_string

    headers = {"Content-Type": "application/json", "language": "en-US"}
    if not args.public:
        api_key, secret_key = load_credentials(args.credentials)
        nonce = "".join(secrets.choice(string.ascii_letters + string.digits)
                        for _ in range(32))
        timestamp = str(int(time.time() * 1000))
        query_params = "".join(k + params[k] for k in sorted(params))
        digest = sha256_hex(nonce + timestamp + api_key + query_params + body)
        sign = sha256_hex(digest + secret_key)
        headers["api-key"] = api_key
        headers["nonce"] = nonce
        headers["timestamp"] = timestamp
        headers["sign"] = sign

    request = urllib.request.Request(url, data=data_bytes, headers=headers,
                                     method=args.method)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            print(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(e.read().decode("utf-8"))
        sys.exit(1)
    except Exception as e:
        print("error: request failed: %s" % e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
