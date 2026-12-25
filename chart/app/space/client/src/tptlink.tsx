// The one seam between the chart and trading (Dec 23 2026). The
// Space links TPT: setup overlay data, the Manage hub's Setups
// and Chart data panes + row summaries, and the mirror/sync
// tools, moved here from App.tsx
// unchanged. The hosted chart replaces this file with an empty
// one (TPT_LINKED false) and shares the rest of the client, so
// none of this ships there. Every TPT call goes through here.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import {
  fmtSetupDate,
  fmtTpPct,
  groupSetups,
  mirrorFreshness,
  mirrorFreshnessLabel,
  setupsForTicker,
  setupsSummary,
  statusLabel,
} from "./manage";
import type { TptPanel, TptPanelInput, TptSetup } from "./tpttypes";

export const TPT_LINKED: boolean = true;

// The copyable setup spec's last line names the create command.
export const SETUP_SPEC_FOOTER =
  "Create via execution/create_setup.py with TPT_HOME set; setup file lands in $TPT_HOME/setups/<venue>/";
export const SETUP_COPIED =
  "Copied. Paste to Trade Assistant to confirm; nothing created yet.";
export const SETUP_SPEC_READY =
  "Spec ready below. Paste to Trade Assistant to confirm; nothing created yet.";

// One read-only TPT setup row (ellipsis pane). Direction and
// TP/SL keep chart colors; status chip Live green, Watching
// amber, Retry red.
const tptSetupRow = (setup: TptSetup, showTicker: boolean) => {
  const tpPct = fmtTpPct(setup.tpPct);
  const expires = fmtSetupDate(setup.expiresAt);
  const expired =
    setup.expiresAt !== null && new Date(setup.expiresAt).getTime() < Date.now();
  const meta = [
    setup.timeframe,
    setup.sizeText,
    setup.leverageText,
    setup.category,
    setup.origin === "ai" ? "From: AI" : null,
    fmtSetupDate(setup.createdAt)
      ? `created ${fmtSetupDate(setup.createdAt)}`
      : null,
    expires ? `${expired ? "expired" : "expires"} ${expires}` : null,
  ].filter(Boolean);
  return (
    <div
      key={`${setup.venue}:${setup.id}`}
      className="rounded-xl bg-[#1e222d] px-3 py-2.5"
    >
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-bold text-white">
          {showTicker ? `${setup.chartSymbol ?? setup.symbol} ` : ""}
          <span
            className={
              setup.direction === "long"
                ? "text-[#00e676]"
                : setup.direction === "short"
                  ? "text-[#ff5252]"
                  : "text-[#d1d4dc]"
            }
          >
            {setup.direction}
          </span>
        </span>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-bold leading-tight ${
            setup.status === "in_trade"
              ? "bg-[#00e676]/15 text-[#00e676]"
              : setup.status === "trigger_retry"
                ? "bg-[#ff5252]/15 text-[#ff8a80]"
                : "bg-[#ffb74d]/15 text-[#ffb74d]"
          }`}
        >
          {statusLabel(setup.status)}
        </span>
      </div>
      <div className="mt-1 text-[13px] leading-snug text-[#d1d4dc]">
        {setup.triggerText}
        {setup.entryPriceText ? ` · ${setup.entryPriceText}` : ""}
      </div>
      <div className="mt-0.5 flex flex-wrap gap-x-2 text-[13px] leading-snug">
        {setup.tpText ? (
          <span className="text-[#00e676]">
            TP {setup.tpText}
            {tpPct ? ` (${tpPct})` : ""}
          </span>
        ) : (
          <span className="text-[#787b86]">No TP</span>
        )}
        {setup.slText ? (
          <span className="text-[#ff8a80]">SL {setup.slText}</span>
        ) : (
          <span className="text-[#787b86]">No SL</span>
        )}
        {setup.exitText && (
          <span className="text-[#b2b5be]">Exit {setup.exitText}</span>
        )}
      </div>
      {meta.length > 0 && (
        <div
          className={`mt-0.5 text-[12px] leading-snug ${
            expired ? "text-[#ff8a80]" : "text-[#787b86]"
          }`}
        >
          {meta.join(" · ")}
        </div>
      )}
      {setup.note && (
        <div className="mt-1 line-clamp-2 text-[12px] leading-snug text-[#787b86]">
          {setup.note}
        </div>
      )}
    </div>
  );
};

export function useTptLink({
  symbol,
  viewReady,
  manageOpen,
  overlayToggles,
}: TptPanelInput): TptPanel {
  const queryClient = useQueryClient();
  // Explicit migration trigger error (Dec 20 2026): the automatic
  // post-submit export left $TPT_HOME/chart empty with no visible
  // failure, so the Manage pane Chart data card carries a Migrate
  // button whose result/error shows inline instead of silently
  // falling back to the Space DB.
  const [migrateError, setMigrateError] = useState("");
  // Host/VM mirror sync (Dec 20 2026): host fs is not the VM fs,
  // so the Chart data card states provenance plainly and carries
  // a Sync button that asks the agent to export + hash-verify
  // the mirror in {{TPT_HOME}}/chart. Result text
  // shows inline; conflicts surface via the agent, never a
  // silent overwrite either way.
  const [mirrorSyncMsg, setMirrorSyncMsg] = useState("");
  // TPT setups bridge (Dec 20 2026): host cannot see
  // $TPT_HOME/setups, so the pane list is mirrored setup files.
  // Freshness (ADR-0028): the mirror carries generatedAt +
  // sourceHash; stale (>35m, or unknown from a pre-contract
  // import) is labeled STALE in the header and banner, and
  // opening Manage auto-requests one sync per stale snapshot
  // (server dedupe keeps one agent task in flight). The Sync
  // button remains the manual path.
  const [setupsSyncMsg, setSetupsSyncMsg] = useState("");
  const setupsAutoSyncRef = useRef<string | null>(null);
  // TPT setups for the ellipsis pane and the automatic chart
  // overlay (ADR-0029): fetched on chart load and polled
  // every 15s (30s until Dec 22 2026, aligned with the
  // drawings/setups external-sync poll), so an imported
  // setup paints without opening Manage and a mirror going
  // stale labels itself on-chart. Read-only.
  const tptSetupsQuery = useQuery({
    queryKey: ["tptSetups"],
    queryFn: () => api.listTptSetups({}),
    enabled: viewReady,
    staleTime: 15_000,
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  });
  // Chart data store status for the Chart data pane + hub row: where the
  // chart user files live ($TPT_HOME/chart) and their counts, so
  // the Space DB cutover is verifiable at a glance.
  const storeStatusQuery = useQuery({
    queryKey: ["chartStoreStatus"],
    queryFn: () => api.getChartStoreStatus({}),
    enabled: manageOpen,
    staleTime: 15_000,
  });

  // Run the Space DB -> $TPT_HOME/chart export on demand (same
  // idempotent seed the post-submit action runs; per absent file
  // only, so a second tap after cutover changes nothing). Success
  // swaps in the returned status so the card flips to the migrated
  // counts; failure stays inline on the card, never a silent
  // DB-fallback.
  const migrateMut = useMutation({
    mutationFn: () => api.migrateChartStore({}),
    onSuccess: ({ status }) => {
      setMigrateError("");
      queryClient.setQueryData(["chartStoreStatus"], {
        status,
        error: null,
      });
      queryClient.invalidateQueries({ queryKey: ["drawings", symbol] });
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
    },
    onError: (e) => {
      setMigrateError(
        `Migration failed. ${e instanceof Error ? e.message : ""}`.trim(),
      );
    },
  });

  const setupsSyncMut = useMutation({
    mutationFn: () => api.requestTptSetupsSync({}),
    onSuccess: ({ requested, error }) => {
      setSetupsSyncMsg(
        requested
          ? "Sync requested. The agent mirrors the current setup files from the VM; reopen Setups to see them."
          : `Sync not started. ${error ?? ""}`.trim(),
      );
    },
    onError: (e) => {
      setSetupsSyncMsg(
        `Sync failed. ${e instanceof Error ? e.message : ""}`.trim(),
      );
    },
  });

  // Auto-refresh a stale mirror once per stale snapshot
  // (ADR-0029: on chart load too, not only Manage open): the
  // key is the snapshot identity (hash, else generatedAt/asOf),
  // so a failed sync does not loop and a fresh import (new
  // hash/time) re-arms. Manual Sync stays available either way.
  const tptMirrorStale = tptSetupsQuery.data
    ? mirrorFreshness(tptSetupsQuery.data).stale
    : false;
  useEffect(() => {
    const data = tptSetupsQuery.data;
    if (!data || !tptMirrorStale) return;
    if (data.source === "files") return;
    const key = `${data.source}:${data.sourceHash ?? data.generatedAt ?? data.asOf}`;
    if (setupsAutoSyncRef.current === key) return;
    setupsAutoSyncRef.current = key;
    setSetupsSyncMsg(
      "Mirror is stale; sync requested automatically. The agent re-mirrors the current setup files from the VM; the chart overlay and Manage list update when it lands.",
    );
    setupsSyncMut.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tptSetupsQuery.data, tptMirrorStale]);

  const mirrorSyncMut = useMutation({
    mutationFn: () => api.requestChartMirrorSync({}),
    onSuccess: ({ requested, error }) => {
      setMirrorSyncMsg(
        requested
          ? "Sync requested. The agent exports the host files, verifies hashes, and writes the tpt_user_files mirror; a conflict stops it and gets reported."
          : `Sync not started. ${error ?? ""}`.trim(),
      );
    },
    onError: (e) => {
      setMirrorSyncMsg(
        `Sync failed. ${e instanceof Error ? e.message : ""}`.trim(),
      );
    },
  });

  return {
    setups: tptSetupsQuery.data?.setups ?? null,
    stale: tptMirrorStale,
    fetching: tptSetupsQuery.isFetching,
    refetch: () => {
      void tptSetupsQuery.refetch();
      void storeStatusQuery.refetch();
    },
    // Hub row: counts answer the glance; STALE rides the row
    // so staleness never hides behind the tap into the pane.
    setupsSummary: (
      <span className="flex shrink-0 items-center gap-1.5">
        {tptMirrorStale && (
          <span className="rounded-full bg-[#ffb74d]/15 px-2 py-0.5 text-[11px] font-bold leading-tight text-[#ffb74d]">
            STALE
          </span>
        )}
        <span className="text-[12px] text-[#787b86]">
          {tptSetupsQuery.data && !tptSetupsQuery.data.error
            ? setupsSummary(tptSetupsQuery.data.setups).label
            : tptSetupsQuery.data?.error
              ? "unreachable"
              : "…"}
        </span>
      </span>
    ),
    setupsPane: (
      <>
        <div className="text-[12px] leading-tight text-[#787b86]">
          TPT setups, read-only
          {tptSetupsQuery.data && !tptSetupsQuery.data.error ? (
            <>
              {" · "}
              <span
                className={
                  mirrorFreshness(tptSetupsQuery.data).stale
                    ? "font-semibold text-[#ffb74d]"
                    : undefined
                }
              >
                {mirrorFreshnessLabel(tptSetupsQuery.data)}
              </span>
            </>
          ) : (
            ""
          )}
        </div>
        {overlayToggles}
    {tptSetupsQuery.isFetching && !tptSetupsQuery.data ? (
      <p className="py-2 text-sm text-[#b2b5be]">Loading setups…</p>
    ) : tptSetupsQuery.data?.error ? (
      <p role="alert" className="rounded-xl bg-[#ff5252]/10 px-3 py-2.5 text-sm leading-snug text-[#ff8a80]">
        {tptSetupsQuery.data.error}
      </p>
    ) : (
      <>
        {tptSetupsQuery.data?.source === "mirror" &&
          tptMirrorStale && (
            <p
              role="alert"
              className="mb-2 rounded-xl bg-[#ffb74d]/10 px-3 py-2.5 text-sm font-semibold leading-snug text-[#ffb74d]"
            >
              STALE mirror:{" "}
              {mirrorFreshnessLabel(tptSetupsQuery.data)}.
              Sync requested automatically; this list may
              not match the current setup files until the
              agent re-mirrors them.
            </p>
          )}
        <h2 className="mt-3 text-[13px] font-semibold text-[#787b86]">
          This ticker · {symbol}
        </h2>
        <div className="mt-1.5 flex flex-col gap-1.5">
          {setupsForTicker(tptSetupsQuery.data?.setups ?? [], symbol).map(
            (setup) => tptSetupRow(setup, false),
          )}
          {setupsForTicker(tptSetupsQuery.data?.setups ?? [], symbol)
            .length === 0 && (
            <p className="py-1 text-sm text-[#787b86]">
              No active TPT setups for {symbol}.
            </p>
          )}
        </div>
        <h2 className="mt-4 text-[13px] font-semibold text-[#787b86]">
          All setups
          {tptSetupsQuery.data
            ? ` · ${tptSetupsQuery.data.setups.length} active`
            : ""}
        </h2>
        {(tptSetupsQuery.data?.setups.length ?? 0) === 0 ? (
          <p className="py-1 text-sm text-[#787b86]">
            No active TPT setups.
          </p>
        ) : (
          groupSetups(tptSetupsQuery.data?.setups ?? [], symbol).map(
            (group) => (
              <div key={group.ticker} className="mt-2">
                <div className="px-0.5 text-[12px] font-bold leading-tight text-[#b2b5be]">
                  {group.ticker}
                  <span className="font-normal text-[#787b86]">
                    {" "}
                    · {group.setups.length}
                  </span>
                </div>
                <div className="mt-1 flex flex-col gap-1.5">
                  {group.setups.map((setup) =>
                    tptSetupRow(setup, false),
                  )}
                </div>
              </div>
            ),
          )
        )}
        {(tptSetupsQuery.data?.unreadable ?? 0) > 0 && (
          <p role="alert" className="mt-2 text-[12px] leading-snug text-[#ffb74d]">
            {tptSetupsQuery.data?.unreadable} setup file
            {tptSetupsQuery.data?.unreadable === 1 ? "" : "s"}{" "}
            could not be read and{" "}
            {tptSetupsQuery.data?.unreadable === 1 ? "is" : "are"}{" "}
            not shown.
          </p>
        )}
      </>
    )}

    {(tptSetupsQuery.data?.source === "mirror" ||
      tptSetupsQuery.data?.error) && (
      <>
        <button
          type="button"
          aria-label="Sync TPT setups from the VM"
          disabled={setupsSyncMut.isPending}
          onClick={() => setupsSyncMut.mutate()}
          className="mt-3 flex min-h-11 w-full items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-left text-sm text-[#00e676] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] disabled:opacity-60"
        >
          {setupsSyncMut.isPending
            ? "Requesting sync…"
            : "Sync TPT setups from the VM"}
        </button>
        {setupsSyncMsg && (
          <p className="mt-1 text-[12px] leading-snug text-[#787b86]">
            {setupsSyncMsg}
          </p>
        )}
      </>
    )}
      </>
    ),
    dataSummary: (
      <span className="shrink-0 text-[12px] text-[#787b86]">
        {storeStatusQuery.data?.status
          ? `${storeStatusQuery.data.status.drawings} drawings · ${storeStatusQuery.data.status.setups} setups`
          : storeStatusQuery.data?.error
            ? "unreachable"
            : "…"}
      </span>
    ),
    chartDataPane: (
      <div className="rounded-xl bg-[#1e222d] px-3 py-2.5">
        <div className="flex items-center gap-2">
          <span className="flex-1 text-sm text-[#d1d4dc]">
            Chart data
          </span>
          <span className="text-[12px] text-[#787b86]">
            {storeStatusQuery.data?.status
              ? `${storeStatusQuery.data.status.drawings} drawings · ${storeStatusQuery.data.status.setups} setups`
              : storeStatusQuery.data?.error
                ? "unreachable"
                : "…"}
          </span>
        </div>
        {storeStatusQuery.data?.status ? (
          <p className="mt-1 break-all text-[12px] leading-snug text-[#787b86]">
            Space DB is the truth; files are an export
            mirrored to {"{{TPT_HOME}}"}/chart by sync (host
            and VM filesystems are separate)
            {storeStatusQuery.data.status.migratedFromSpaceDb
              ? ` · ${storeStatusQuery.data.status.migratedFromSpaceDb.drawings} drawings, ${storeStatusQuery.data.status.migratedFromSpaceDb.setups} setups in Space DB`
              : ""}
            {` · drawings ${storeStatusQuery.data.status.hashes["drawings.json"]?.slice(0, 8) ?? "none"} · setups ${storeStatusQuery.data.status.hashes["setups.json"]?.slice(0, 8) ?? "none"} · prefs ${storeStatusQuery.data.status.hashes["prefs.json"]?.slice(0, 8) ?? "none"}`}
          </p>
        ) : storeStatusQuery.data?.error ? (
          <p role="alert" className="mt-1 text-[12px] leading-snug text-[#ff8a80]">
            {storeStatusQuery.data.error}
          </p>
        ) : null}
        {storeStatusQuery.data &&
          !storeStatusQuery.data.status?.migratedFromSpaceDb && (
            <>
              <p className="mt-1 text-[12px] leading-snug text-[#787b86]">
                Not seeded yet. Copies drawings, setups, and
                prefs from the Space DB into the host chart
                store, then sync mirrors them to
                tpt_user_files.
              </p>
              <button
                type="button"
                aria-label="Migrate chart data now"
                disabled={migrateMut.isPending}
                onClick={() => migrateMut.mutate()}
                className="mt-2 flex min-h-11 w-full items-center gap-2.5 rounded-lg bg-[#131722] px-3 text-left text-sm text-[#00e676] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] disabled:opacity-60"
              >
                {migrateMut.isPending
                  ? "Migrating…"
                  : "Migrate chart data now"}
              </button>
            </>
          )}
        {migrateError && (
          <p role="alert" className="mt-1 text-[12px] leading-snug text-[#ff8a80]">
            {migrateError}
          </p>
        )}
        {storeStatusQuery.data?.status && (
          <button
            type="button"
            aria-label="Sync mirror to tpt_user_files"
            disabled={mirrorSyncMut.isPending}
            onClick={() => mirrorSyncMut.mutate()}
            className="mt-2 flex min-h-11 w-full items-center gap-2.5 rounded-lg bg-[#131722] px-3 text-left text-sm text-[#00e676] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] disabled:opacity-60"
          >
            {mirrorSyncMut.isPending
              ? "Requesting sync…"
              : "Sync mirror to tpt_user_files"}
          </button>
        )}
        {mirrorSyncMsg && (
          <p className="mt-1 text-[12px] leading-snug text-[#787b86]">
            {mirrorSyncMsg}
          </p>
        )}
      </div>
    ),
  };
}
