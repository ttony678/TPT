#!/usr/bin/env python3
"""IBKR gateway keep-alive: POST /tickle every 60s, with ssodh/init recovery.

Keeps the Client Portal Gateway brokerage session alive. IBKR sessions time
out after ~5-6 min of inactivity; tickle every 60s resets the timer.
If the session soft-expires (connected:true, authenticated:false), tries one
ssodh/init to initialize a new brokerage session. If fully disconnected
(connected:false), only a manual browser re-login works; the loop keeps
tickling and logging until the user re-auths.
"""
import json
import subprocess
import time

BASE = "https://localhost:5000"
TICKLE_URL = BASE + "/v1/api/tickle"
STATUS_URL = BASE + "/v1/portal/iserver/auth/status"
SSODH_URL = BASE + "/v1/portal/iserver/auth/ssodh/init"
INTERVAL = 60


def curl_post(url, data):
    cmd = ["curl", "-sk", "-X", "POST", url,
           "-H", "Content-Type: application/json",
           "-d", json.dumps(data)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if out.returncode != 0:
            return None
        return json.loads(out.stdout)
    except Exception:
        return None


def curl_get(url):
    cmd = ["curl", "-sk", url]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if out.returncode != 0:
            return None
        return json.loads(out.stdout)
    except Exception:
        return None


def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime())
    print(f"[{ts}] {msg}", flush=True)


def main():
    log("tickle loop started (60s interval)")
    while True:
        try:
            resp = curl_post(TICKLE_URL, {})
            if resp is None:
                log("tickle FAILED (no response)")
                time.sleep(INTERVAL)
                continue
            auth = resp.get("iserver", {}).get("authStatus", {})
            authenticated = auth.get("authenticated")
            connected = auth.get("connected")
            sso = resp.get("ssoExpires")
            log(f"tickle auth={authenticated} connected={connected} ssoExpires={sso}ms")
            if authenticated is False and connected is True:
                log("soft expiry, trying ssodh/init")
                r = curl_post(SSODH_URL, {"publish": True, "compete": True})
                if r is not None:
                    log("ssodh/init response: " + json.dumps(r)[:300])
                else:
                    log("ssodh/init FAILED (no response)")
                st = curl_get(STATUS_URL)
                if st is not None:
                    log("after ssodh/init: auth=" + str(st.get("authenticated")) +
                        " connected=" + str(st.get("connected")))
                else:
                    log("status re-check FAILED")
            elif authenticated is False and connected is False:
                log("session dead (connected=false), manual browser re-login needed")
        except Exception as e:
            log("loop error: " + str(e))
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
