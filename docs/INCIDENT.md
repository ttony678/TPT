# Incident procedure

One page for suspected credential exposure, unauthorized
order, or agent-machine compromise. Threat model:
[SECURITY.md](SECURITY.md). A suspect machine is never
the tool used to fix itself: work from a trusted device.
Only the owner can revoke keys and secure positions; a
non-owner's whole job is to reach the owner immediately
and take no other action.

Entitlement leak instead: revoke the grant or take the
hosted app offline through the hosting repo and auth
proxy, preserve access logs, then escalate. The steps
below are the trading incident.

## 1. Revoke the trading key, cancel resting entries

From a trusted device, using the exchange's own login
(not the API key): revoke/delete the API key, then
cancel resting entry orders so nothing new fills.
A copied key plus signer-host access keeps trading
against any close until it is dead, and cleanup cannot
un-copy it. Note the time. No replacement key yet.
While in the account: change the password, check 2FA
and active sessions, look for other API keys, and
review withdrawal addresses and history.

## 2. Cut access, stop automation, in this order

- Remove the agent machine's SSH access on the signer
  host, from the trusted device. Root SSH is the
  primary threat; a new key must never land within its
  reach.
- Revoke the other credentials the suspect machine
  held: the code-hosting token (it can push code the
  live clone later pulls) and the publishing
  credentials (disabling jobs does not silence them).
  Evidence preservation does not require keeping any
  credential valid.
- Disable these scheduled jobs in the scheduler UI
  from the trusted device (disable, do not delete, so
  the schedule can be restored and audited), and stop
  any in-flight run of each:
  1. `ssh-config-guard` (restores signer SSH config)
  2. `trading-monitor-feed-retry` (can run the full
     monitor during a feed-down window)
  3. `trading-monitor` (places and manages orders)
  4. `outbox-worker`, `outbox-sync`, `outbox-watcher`,
     `outbox-digest` (publishing)
  5. `trading-decorate-reminder`
- Check the scheduler for jobs nobody recognizes.
  If the scheduler cannot be trusted or reached, stop
  the agent VM (snapshot first if possible). Do not
  start new agent tasks from the Chart Space.

Every unattended job runs with the same standing
authority; the order above is about what re-arms
trading fastest, not about which jobs are safe.

## 3. Secure positions via the exchange login

Still on the trusted device, in the exchange UI:

- [ ] List open positions and resting orders; screenshot
      symbol, side, size, entry, TP/SL.
- [ ] Per position, with the owner: close at market, or
      leave only with an exchange-side stop verified in
      the UI. Close-based exits do not run with the key
      revoked and the monitor off; no exchange stop
      means close it or set a stop in the UI now.
- [ ] The close-all kill switch and single-setup close both
      need the revoked API key, so the exchange UI is the
      close path during an incident. Do not run the kill
      switch from the suspect machine or before the key is
      revoked: it races a copied key and trusts setup files
      the suspect machine could have written.
- [ ] An unrecognized position or order is evidence:
      record it before closing it.

## 4. Preserve evidence

- Times: suspected, key revoked, access cut, each job
  disabled, positions secured.
- Exchange screenshots/exports of orders and fills.
- Do not delete setup files, outbox rows, logs, or job
  definitions.
- Fixes land through the normal PR path, with an
  incident eval when production behavior was wrong
  ([ADR-0021](adr/0021-incident-revert-eval.md)).

## 5. Recover, only on the owner's word

- [ ] Root cause named, or explicitly unknown with the
      agent machine treated as untrusted: rebuilt, SSH
      key rotated, signer host checked (authorized keys,
      signer script, persistence) or rebuilt.
- [ ] Code-hosting `main` and the live clone verified
      clean before anything pulls again.
- [ ] Every active setup file and pending outbox row
      reviewed by the owner; setup files are the trade
      authorization and a compromised machine can write
      them. Reconcile setups against exchange history
      before the first live run, not after.
- [ ] New API key trade-only, withdrawals off, IP
      allowlist set to the signer host before first use;
      installed root-only. Signed read verified; no test
      order without the owner's word.
- [ ] Dry-run the monitor, then re-enable jobs in
      reverse order (decorate, outbox, monitor,
      feed-retry, ssh guard last); first live run
      watched before any new setup is accepted.

## Tabletop dry-run checklist (with the owner)

Walk this page without touching anything real:

- [ ] Owner can revoke the key and cancel a resting
      entry from a phone, unaided.
- [ ] Owner can cut signer SSH access and disable
      `ssh-config-guard` first in the scheduler.
- [ ] Owner can find positions in the exchange UI and
      set a stop there.
- [ ] Everyone agrees: the kill switch is for a reachable
      owner with a trusted machine, UI close is the incident
      path, suspect machine fixes nothing.
- [ ] Gaps found are written into this page the same day.
