// The Make setup form screen (Epic 6.4, moved out of App.tsx
// unchanged): field state and the pane's JSX. App.tsx keeps
// setupFor (which drawing the form is open on), prefill on open,
// the on-chart TP/SL and exit-ray picks, and save/copy, because
// those read the chart store. Checks and spec text are in
// setupform.ts.
//
// Same stem as setupform.ts, and a bare "./setupform" means this
// file to Bun but setupform.ts to tsc. Always import with the
// extension: "./setupform.js" (the .ts) or "./setupform.tsx".
import { useState } from "react";
import type { api, ApiResponse } from "./api";
import { LabelWithInfo, RadioGroup, SegGroup } from "./controls";
import {
  anchorLabel,
  expiryMs,
  fmtAnchor,
  fmtExpiry,
  fmtMaxWait,
  maxWaitDays,
  type SetupDrawing,
} from "./setupform.js";

type ChartPayload = ApiResponse<typeof api, "getChart">;
type Candle = ChartPayload["dataset"]["data"][number];
type Timeframe = ChartPayload["tf"];

function fmtMaxWaitMs(ms: number): string {
  const mins = Math.max(1, Math.round(ms / 60000));
  if (mins % 1440 === 0) return fmtMaxWait(mins / 1440);
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  const mi = mins % 60;
  const parts: string[] = [];
  if (d) parts.push(`${d}${d === 1 ? " day" : " days"}`);
  if (h) parts.push(`${h}${h === 1 ? " hour" : " hours"}`);
  if (mi) parts.push(`${mi}${mi === 1 ? " minute" : " minutes"}`);
  return parts.join(" ");
}
export function toLocalInput(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function useSetupForm() {
  const [suDirection, setSuDirection] = useState("");
  const [suTrigger, setSuTrigger] = useState("");
  const [suTf, setSuTf] = useState<Timeframe>("1d");
  const [suTp, setSuTp] = useState("");
  const [suSize, setSuSize] = useState("");
  const [suInstrument, setSuInstrument] = useState("");
  const [suMargin, setSuMargin] = useState("");
  const [suLeverage, setSuLeverage] = useState("");
  const [suCategory, setSuCategory] = useState("");
  const [suSl, setSuSl] = useState("");
  const [suEntry, setSuEntry] = useState("");
  // Exact fill time (live trade v1): datetime-local value,
  // defaults to now on open, editable for a trade made
  // earlier; saved as epoch seconds, never a candle start.
  const [suEntryTime, setSuEntryTime] = useState("");
  const [suExit, setSuExit] = useState("none");
  const [suExitLine, setSuExitLine] = useState("");
  const [suExitPrice, setSuExitPrice] = useState("");
  const [suMaxWait, setSuMaxWait] = useState("");
  const [suExpiry, setSuExpiry] = useState("");
  const [setupCreatedBase, setSetupCreatedBase] = useState(0);
  const [suError, setSuError] = useState("");
  const [suSpec, setSuSpec] = useState("");
  const [suDone, setSuDone] = useState("");
  return {
    // Set or read by App only (prefill, exit pick, checks).
    suExitLine,
    setSuExitLine,
    setSetupCreatedBase,
    setSuError,
    // Everything <SetupFormPane> reads and changes.
    view: {
      suDirection,
      setSuDirection,
      suTrigger,
      setSuTrigger,
      suTf,
      setSuTf,
      suTp,
      setSuTp,
      suSize,
      setSuSize,
      suInstrument,
      setSuInstrument,
      suMargin,
      setSuMargin,
      suLeverage,
      setSuLeverage,
      suCategory,
      setSuCategory,
      suSl,
      setSuSl,
      suEntry,
      setSuEntry,
      suEntryTime,
      setSuEntryTime,
      suExit,
      setSuExit,
      suExitPrice,
      setSuExitPrice,
      suMaxWait,
      setSuMaxWait,
      suExpiry,
      setSuExpiry,
      setupCreatedBase,
      suError,
      suSpec,
      setSuSpec,
      suDone,
      setSuDone,
    },
  };
}

type SetupFormState = ReturnType<typeof useSetupForm>;

// Make setup pane (core setupPane): form -> copyable spec for
// Trade Assistant confirmation; never creates a trade.
// Compact pane (Dec 20 2026, Tony): captions dropped behind
// info icons (tap = small description pane), options paired
// side by side so most fit with minimal scrolling. Dialog is
// a flex column capped by the safe-area-padded overlay:
// form scrolls in the full remaining height, Save/Cancel/
// Copy footer pinned at the true bottom above the taskbar
// (was: sticky footer inside the scroller with a large
// safe-offset padding, leaving the bottom third blank).
export function SetupFormPane({
  suDirection,
  setSuDirection,
  suTrigger,
  setSuTrigger,
  suTf,
  setSuTf,
  suTp,
  setSuTp,
  suSize,
  setSuSize,
  suInstrument,
  setSuInstrument,
  suMargin,
  setSuMargin,
  suLeverage,
  setSuLeverage,
  suCategory,
  setSuCategory,
  suSl,
  setSuSl,
  suEntry,
  setSuEntry,
  suEntryTime,
  setSuEntryTime,
  suExit,
  setSuExit,
  suExitPrice,
  setSuExitPrice,
  suMaxWait,
  setSuMaxWait,
  suExpiry,
  setSuExpiry,
  setupCreatedBase,
  suError,
  suSpec,
  setSuSpec,
  suDone,
  setSuDone,
  setupFor,
  picking,
  symbol,
  data,
  timeframes,
  exitRayDrawing,
  tpColor,
  slColor,
  onPickPrice,
  onPickExit,
  onSave,
  onCopy,
  onClose,
}: SetupFormState["view"] & {
  // The drawing the form is open on, and its line timeframe.
  setupFor: { drawing: SetupDrawing; lineTf: Timeframe };
  // An on-chart pick is running: stay mounted but hidden.
  picking: boolean;
  symbol: string;
  data: Candle[]; // anchor O/H/L/C/M labels
  timeframes: Timeframe[];
  exitRayDrawing: SetupDrawing | undefined;
  tpColor: string;
  slColor: string;
  onPickPrice: (field: "tp" | "sl") => void;
  onPickExit: (kind: "existing" | "draw_t" | "draw_h") => void;
  onSave: () => void;
  onCopy: () => void;
  onClose: () => void;
}) {
  return (
    <div
      className={`fixed inset-0 z-[100] bg-black/60 px-2 pt-2 pb-safe-offset-2 sm:pt-6 ${
        picking ? "hidden" : "flex justify-center"
      }`}
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Make setup"
        className="flex max-h-full w-[min(520px,100%)] flex-col rounded-2xl border border-[#2a2e39] bg-[#131722] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="min-h-0 flex-1 overflow-y-auto px-3.5 pb-2 pt-3">
          <LabelWithInfo
            infoLabel="the setup line"
            info={`Line timeframe ${setupFor.lineTf}, log scale. ${
              setupFor.drawing.type === "h" || !setupFor.drawing.b
                ? fmtAnchor(setupFor.drawing.a, setupFor.lineTf)
                : `${fmtAnchor(setupFor.drawing.a, setupFor.lineTf)} -> ${fmtAnchor(setupFor.drawing.b, setupFor.lineTf)}`
            }`}
            label={
              <span className="text-[15px] font-bold">
                Make setup: {symbol}{" "}
                {setupFor.drawing.type === "h" ? "horizontal ray" : "trend ray"} (
                {anchorLabel(data, setupFor.drawing)})
              </span>
            }
          />
          <div className="grid grid-cols-[2fr_3fr] gap-3">
            <SegGroup
              label="Direction"
              value={suDirection}
              onChange={(v) => { setSuDirection(v); setSuSpec(""); setSuDone(""); }}
              options={[
                { value: "long", label: "Long", on: "#00e676", onColor: "#05070a" },
                { value: "short", label: "Short", on: "#ff5252" },
              ]}
            />
            <SegGroup
              label="Trigger"
              value={suTrigger}
              onChange={(v) => { setSuTrigger(v); setSuSpec(""); setSuDone(""); }}
              info="Close trigger waits for a candle close through the line (long close over, short close under). Limit rests inside the line and fills on touch. Market is already in position, entry price and time filled."
              options={[
                { value: "close", label: "Close" },
                { value: "line_limit", label: "Limit" },
                { value: "market", label: "Market" },
              ]}
            />
          </div>
          <SegGroup
            label="Trigger timeframe"
            value={suTf}
            onChange={(v) => { setSuTf(v as Timeframe); setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, suMaxWait || null, v as Timeframe))); setSuSpec(""); setSuDone(""); }}
            options={timeframes.map((t) => ({ value: t, label: t }))}
          />
          <SegGroup
            label="Expiry"
            value={suMaxWait}
            wrap
            onChange={(v) => { setSuMaxWait(v); setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, v || null, suTf))); setSuSpec(""); setSuDone(""); }}
            info={`Max wait from created: ${
              suMaxWait
                ? suMaxWait
                : `default for ${suTf}, ${fmtMaxWait(maxWaitDays(null, suTf))}`
            }, expires ${fmtExpiry(expiryMs(setupCreatedBase / 1000, suMaxWait || null, suTf))}. Watching only; live setups do not expire.`}
            options={[
              { value: "", label: "Default" },
              { value: "2 days", label: "2 Days" },
              { value: "1 week", label: "1 Week" },
              { value: "2 weeks", label: "2 Weeks" },
              { value: "1 month", label: "1 Month" },
              { value: "2 months", label: "2 Months" },
            ]}
          />
          <label className="mt-1.5 flex items-center gap-2">
            <span className="shrink-0 text-sm opacity-75">Or date</span>
            <input
              aria-label="Expiry date"
              type="datetime-local"
              value={suExpiry}
              onChange={(e) => {
                const picked = new Date(e.target.value).getTime();
                if (!picked) { setSuExpiry(e.target.value); return; }
                const waitMs = Math.max(60000, Math.round((picked - setupCreatedBase) / 60000) * 60000);
                const mw = fmtMaxWaitMs(waitMs);
                setSuMaxWait(mw);
                setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, mw, suTf)));
                setSuSpec(""); setSuDone("");
              }}
              className="min-w-0 flex-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white [color-scheme:dark]"
            />
          </label>
          <div className="mt-2.5 grid grid-cols-2 gap-3">
            <div className="group">
              <LabelWithInfo
                infoLabel="TP and SL"
                info="Optional, blank = none. Tap TP or SL to pick on chart, snaps to OHLC+M. Hold Shift for a free price, e.g. a buffer off the level."
                label={
                  <label htmlFor="su-tp" style={{ color: tpColor }}>
                    TP
                  </label>
                }
              />
              <div className="relative mt-1">
                <input
                  id="su-tp"
                  aria-label="TP, tap to pick on chart"
                  placeholder="Tap to pick"
                  readOnly
                  value={suTp}
                  onClick={(e) => { e.currentTarget.blur(); onPickPrice("tp"); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onPickPrice("tp");
                    }
                  }}
                  className="w-full cursor-pointer rounded-lg border border-[#2a2e39] bg-[#1e222d] py-2 pl-2.5 pr-10 text-base text-white placeholder:text-[#787b86]"
                />
                {suTp !== "" && (
                  <button
                    type="button"
                    aria-label="Clear TP"
                    title="Clear TP"
                    onClick={() => { setSuTp(""); setSuSpec(""); setSuDone(""); }}
                    className="absolute right-1 top-1/2 flex h-9 w-9 min-h-0 -translate-y-1/2 items-center justify-center rounded-full"
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#787b86" strokeWidth="2.6" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
            </div>
            <div>
              <div className="flex min-h-7 items-center text-sm">
                <label htmlFor="su-sl" style={{ color: slColor }}>
                  SL
                </label>
              </div>
              <div className="relative mt-1">
                <input
                  id="su-sl"
                  aria-label="SL, tap to pick on chart"
                  placeholder="Tap to pick"
                  readOnly
                  value={suSl}
                  onClick={(e) => { e.currentTarget.blur(); onPickPrice("sl"); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onPickPrice("sl");
                    }
                  }}
                  className="w-full cursor-pointer rounded-lg border border-[#2a2e39] bg-[#1e222d] py-2 pl-2.5 pr-10 text-base text-white placeholder:text-[#787b86]"
                />
                {suSl !== "" && (
                  <button
                    type="button"
                    aria-label="Clear SL"
                    title="Clear SL"
                    onClick={() => { setSuSl(""); setSuSpec(""); setSuDone(""); }}
                    className="absolute right-1 top-1/2 flex h-9 w-9 min-h-0 -translate-y-1/2 items-center justify-center rounded-full"
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#787b86" strokeWidth="2.6" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
            </div>
          </div>
          <div className="group mt-2.5">
            <LabelWithInfo
              infoLabel="entry price"
              info="Filled = live, in position. Blank = watching, not in position yet. Entry time is when the fill actually happened; the marker anchors inside that bar on every timeframe, closest on 30m."
              label="Entry price"
            />
            <input aria-label="Entry price" inputMode="decimal" placeholder="Blank = not in position" value={suEntry}
              onChange={(e) => { setSuEntry(e.target.value); setSuSpec(""); setSuDone(""); }}
              className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]" />
            {suEntry.trim() !== "" && (
              <label className="mt-2 flex items-center gap-2">
                <span className="shrink-0 text-sm opacity-75">Entry time</span>
                <input
                  aria-label="Entry time"
                  type="datetime-local"
                  value={suEntryTime}
                  onChange={(e) => { setSuEntryTime(e.target.value); setSuSpec(""); setSuDone(""); }}
                  className="min-w-0 flex-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white [color-scheme:dark]"
                />
              </label>
            )}
          </div>
          <RadioGroup
            label="Exit trigger"
            name="suExit"
            value={suExit}
            info="Exit defaults: long closes under the exit line, short closes over it. P&L and quantity stay hidden unless you turn them on in Indicators."
            onChange={(v) => {
              if (v === "existing" || v === "draw_t" || v === "draw_h") {
                onPickExit(v);
                return;
              }
              setSuExit(v);
              setSuSpec("");
              setSuDone("");
            }}
            onReselect={(v) => {
              if (v === "existing" || v === "draw_t" || v === "draw_h")
                onPickExit(v);
            }}
            options={[
              { value: "none", label: "No exit" },
              { value: "existing", label: "Existing ray" },
              { value: "draw_t", label: "Draw trend ray" },
              { value: "draw_h", label: "Draw horizontal ray" },
              { value: "price", label: "Type a price" },
            ]}
          />
          {(suExit === "existing" || suExit === "draw_t" || suExit === "draw_h") &&
            exitRayDrawing && (
              <div className="my-2 text-sm opacity-85">
                Exit ray: {exitRayDrawing.type === "h" ? "Horizontal ray" : "Trend ray"} (
                {anchorLabel(data, exitRayDrawing)}){" "}
                {exitRayDrawing.type === "h" || !exitRayDrawing.b
                  ? fmtAnchor(exitRayDrawing.a, setupFor.lineTf)
                  : `${fmtAnchor(exitRayDrawing.a, setupFor.lineTf)} -> ${fmtAnchor(exitRayDrawing.b, setupFor.lineTf)}`}
              </div>
            )}
          {suExit === "price" && (
            <label className="my-2 block text-sm">
              Exit price
              <input aria-label="Exit price" inputMode="decimal" placeholder="Exit price" value={suExitPrice}
                onChange={(e) => { setSuExitPrice(e.target.value); setSuSpec(""); setSuDone(""); }}
                className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]" />
            </label>
          )}
          <div className="grid grid-cols-2 gap-3">
            <SegGroup
              label="Instrument"
              value={suInstrument}
              onChange={(v) => { setSuInstrument(v); setSuSpec(""); setSuDone(""); }}
              options={[
                { value: "spot", label: "Spot" },
                { value: "futures", label: "Futures" },
              ]}
            />
            <SegGroup
              label="Category"
              value={suCategory}
              onChange={(v) => { setSuCategory(v); setSuSpec(""); setSuDone(""); }}
              options={[
                { value: "thesis", label: "Thesis" },
                { value: "reps", label: "Reps" },
              ]}
            />
          </div>
          {suInstrument === "spot" && (
            <label className="my-2 block text-sm">
              Quantity
              <input
                aria-label="Quantity"
                inputMode="decimal"
                placeholder="e.g. 0.5"
                value={suSize}
                onChange={(e) => { setSuSize(e.target.value); setSuSpec(""); setSuDone(""); }}
                className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
              />
            </label>
          )}
          {suInstrument === "futures" && (
            <div className="my-2 grid grid-cols-2 gap-3">
              <label className="block text-sm">
                Margin (USDT)
                <input
                  aria-label="Margin"
                  inputMode="decimal"
                  placeholder="e.g. 5"
                  value={suMargin}
                  onChange={(e) => { setSuMargin(e.target.value); setSuSpec(""); setSuDone(""); }}
                  className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
                />
              </label>
              <label className="block text-sm">
                Leverage (x)
                <input
                  aria-label="Leverage"
                  inputMode="decimal"
                  placeholder="e.g. 5"
                  value={suLeverage}
                  onChange={(e) => { setSuLeverage(e.target.value); setSuSpec(""); setSuDone(""); }}
                  className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
                />
              </label>
            </div>
          )}
          {suError && (
            <div className="my-1.5 text-[13px] text-[#ef5350]" role="alert">
              {suError}
            </div>
          )}
          {suSpec && (
            <textarea
              aria-label="Setup spec"
              readOnly
              rows={9}
              value={suSpec}
              onFocus={(e) => e.target.select()}
              className="w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] p-2.5 text-[13px] text-white"
            />
          )}
        </div>
        {/* Footer pinned at the dialog's true bottom (overlay
            padding clears the taskbar); form scrolls above it. */}
        <div className="shrink-0 border-t border-[#2a2e39] px-3.5 py-2.5">
          <div className="flex flex-nowrap gap-2 whitespace-nowrap">
            <button
              type="button"
              onClick={onSave}
              className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm font-bold hover:bg-[#363a45]"
            >
              Save
            </button>
            <button
              type="button"
              onClick={onClose}
              className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm hover:bg-[#363a45]"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onCopy}
              className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm hover:bg-[#363a45]"
            >
              Copy
            </button>
          </div>
          {suDone && <div className="mt-2 text-[13px] opacity-75">{suDone}</div>}
        </div>
      </div>
    </div>
  );
}
