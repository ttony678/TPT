# Incident procedure

One page for suspected credential exposure, unauthorized
order, agent-machine compromise, or entitlement leak.
Threat model: [SECURITY.md](SECURITY.md). A suspect
machine is never the tool used to fix itself: work from a
trusted device, and escalate to the owner before cleanup
when the owner is not the one acting.

## 1. Revoke the trading key first

From a trusted device, using the exchange's own login
(not the API key): revoke/delete the API key. A copied
key plus signer-host access keeps trading against any
close until it is dead, and cleanup cannot un-copy it.
Note the time. Do not create a replacement key yet.

## 2. Stop automation, in this order

Disable these scheduled jobs (disable, do not delete, so
the schedule can be restored and audited):

1. `trading-monitor-feed-retry` (every 5 minutes; can run
   the full monitor during a feed-down window)
2. `trading-monitor` (every 30 minutes; places and
   manages orders)
3. `outbox-worker`, `outbox-sync`, `outbox-watcher`,
   `outbox-digest` (publishing; stops a compromised run
   from speaking as the system)
4. `ssh-config-guard` and `trading-decorate-reminder`
   (housekeeping; stop last, they cannot trade)

Also stop any in-flight run of the jobs above, and do
not start new agent tasks from the Chart Space until
step 5 clears it. If a monitor run is mid-flight when
the key is revoked, its signed calls fail closed; let it
report, do not re-run it to "fix" the failure.

## 3. Secure positions via the exchange login

Still on the trusted device, in the exchange UI:

- [ ] List open positions and resting orders; screenshot
      or write down symbol, side, size, entry, TP/SL.
- [ ] Cancel resting entry orders first, so nothing new
      fills while you work.
- [ ] Decide per position with the owner: close at
      market, or leave with its exchange-side TP/SL
      verified in the UI. There is no close-all kill
      switch and single-setup close needs the API key
      just revoked, so the exchange UI is the close path
      during an incident.
- [ ] Confirm no position or order remains that the
      owner does not recognize; an unrecognized one is
      evidence, record it before closing it.

## 4. Preserve evidence

- Times: when suspected, when key revoked, when each
  job was disabled, when positions were secured.
- Exchange UI screenshots/exports of orders and fills.
- Do not delete setup files, outbox rows, logs, or job
  definitions; do not rotate other credentials until
  the owner decides what else the suspect machine held
  (publishing credentials are reachable from it too).
- Fixes land through the normal PR path, with an
  incident eval when production behavior was wrong
  ([ADR-0021](adr/0021-incident-revert-eval.md)).

## 5. Recover, only on the owner's word

- [ ] Root cause named, or explicitly accepted as
      unknown with the machine treated as untrusted.
- [ ] New API key created trade-only, withdrawals off,
      IP allowlist set to the signer host before first
      use; installed root-only on the signer host.
- [ ] Signed read verified from the signer; no test
      order without the owner's word.
- [ ] Jobs re-enabled in reverse order (housekeeping,
      outbox, monitor, feed-retry last); first monitor
      run watched, reconciliation checked before any
      new setup is accepted.
- [ ] Setup files reconciled against exchange history;
      anything closed during the incident recorded, not
      silently archived.

## Tabletop dry-run checklist (with the owner)

Walk this page without touching anything real:

- [ ] Owner can revoke the key from a phone, unaided,
      and knows where that setting lives.
- [ ] Owner can name where jobs are disabled and find
      `trading-monitor-feed-retry` first.
- [ ] Owner can find positions and resting orders in
      the exchange UI and cancel a resting entry.
- [ ] Everyone agrees: no close-all exists, UI close is
      the incident path, suspect machine fixes nothing.
- [ ] Gaps found are written into this page the same day.
