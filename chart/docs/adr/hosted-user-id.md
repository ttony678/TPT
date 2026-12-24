# Hosted chart: user_id and one client

Tony Dec 23 2026: host the chart at chart.nomsops.com, separate
drawings per user, `user_id` column on all user data; the Space
and the hosted app both survive.

Decision: every user-data row carries `user_id`. The Space is
Tony's alone and hardcodes it (`server/src/user.ts`). The hosted
app (NomsOps `apps/chart`) reads the Authelia `Remote-User`
header per request. `chart_cache` has no `user_id`: candles are
public and shared.

```text
Space   : user = "tony"               store = Space DB + $TPT_HOME files
hosted  : user = Remote-User header   store = its own SQLite, no TPT
both    : same client, same core, same shapes.ts / chartload.ts
```

One client, two servers. NomsOps syncs the client, the shared
server modules, and core verbatim from a pinned commit and swaps
two client files: `config.ts` and `tptlink.tsx`. `tptlink.tsx` is
the only place the client reaches TPT, so a new TPT call goes
there, never straight on `api` in App.tsx. With `TPT_LINKED`
false the overlay, Manage list, and sync tools are gone and Make
setup stays visible but saves nothing.

Changing the client, `shapes.ts`, `chartload.ts`, `startup.ts`,
`chartcache.ts`, `upstream-error.ts`, or core changes the hosted
app too, at its next sync.
