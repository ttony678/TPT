// Icons and small controls (Epic 6.1, moved out of App.tsx
// unchanged): labels, pickers, glyphs, and the OHLC line. No chart
// state here. OhlcReadout takes its two candle colors and the price
// formatter as props, because hex()/fmtPrice() stay in App.tsx where
// paint uses them and importing App.tsx would be circular.
import { useEffect, useRef, useState, type ReactNode } from "react";

// Pane label + info icon (Dec 20 2026, Tony): caption text
// dropped from the setup pane; a small info icon beside the
// label toggles a small description pane under it. Tapping
// away from an open pane dismisses it (capture-phase click
// outside this label+pane, so the tap still lands on whatever
// was tapped and opening another info pane closes this one);
// Escape dismisses too. On desktop (hover-capable fine
// pointer) the icon only shows while hovering the label/field
// (group-hover; SegGroup/RadioGroup/TP/Entry containers carry
// the group) or when open/keyboard-focused; touch keeps it
// always visible. Icon keeps its slot while hidden (opacity,
// not display) so labels never shift.
export function LabelWithInfo({
  label,
  info,
  infoLabel,
}: {
  label: ReactNode;
  info?: string;
  infoLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const onClickAway = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("click", onClickAway, true);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClickAway, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [open ]);
  return (
    <div ref={rootRef}>
      <div className="group flex min-h-7 w-fit max-w-full items-center gap-1">
        <div className="text-sm">{label}</div>
        {info && (
          <button
            type="button"
            aria-label={`About ${infoLabel ?? "this option"}`}
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className={`flex h-7 w-7 min-h-0 shrink-0 items-center justify-center rounded-full transition-opacity duration-150 motion-reduce:transition-none group-hover:opacity-100 focus-visible:opacity-100 ${
              open
                ? "text-white"
                : "text-[#787b86] [@media(hover:hover)_and_(pointer:fine)]:opacity-0"
            }`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
              <path d="M12 11v5" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
              <circle cx="12" cy="7.6" r="1.5" fill="currentColor" />
            </svg>
          </button>
        )}
      </div>
      {info && open && (
        <div className="mt-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-[12px] leading-snug text-[#d1d4dc]">
          {info}
        </div>
      )}
    </div>
  );
}

// Core segmented one-tap picker (paintSegs): side-by-side
// buttons, picked one paints its on-color (Long green, Short
// red, default blue), aria-pressed carries the state.
export function SegGroup({
  label,
  value,
  onChange,
  options,
  info,
  wrap = false,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string; on?: string; onColor?: string }[];
  info?: string;
  wrap?: boolean;
}) {
  return (
    <div className="group my-2">
      <LabelWithInfo label={label} info={info} infoLabel={label.toLowerCase()} />
      <div
        role="group"
        aria-label={label}
        className={`mt-1 flex gap-1.5 ${wrap ? "flex-wrap" : ""}`}
      >
        {options.map((o) => {
          const active = value === o.value;
          return (
            <button
              key={o.value}
              type="button"
              aria-pressed={active}
              onClick={() => onChange(o.value)}
              className={`min-h-[40px] rounded-lg border px-2 py-2 text-[15px] ${
                wrap ? "flex-[1_1_30%]" : "flex-1"
              } ${active ? "font-bold" : ""}`}
              style={{
                background: active ? (o.on ?? "#2962ff") : "#1e222d",
                color: active ? (o.onColor ?? "#ffffff") : "#d1d4dc",
                borderColor: active ? (o.on ?? "#2962ff") : "#2a2e39",
              }}
            >
              {o.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

// Exit trigger radios (Tony Dec 18 2026): clean radio list
// instead of wrapping segmented buttons (core first, same five
// values); existing-line/price subfields render below it.
// Compact pane Dec 20 2026: two columns so the list takes
// three short rows instead of five.
export function RadioGroup({
  label,
  name,
  value,
  onChange,
  onReselect,
  options,
  info,
}: {
  label: string;
  name: string;
  value: string;
  onChange: (v: string) => void;
  // Tapping the already-picked option (no change event fires):
  // exit options re-enter pick-on-chart to change the ray.
  onReselect?: (v: string) => void;
  options: { value: string; label: string }[];
  info?: string;
}) {
  return (
    <div className="group my-2">
      <LabelWithInfo label={label} info={info} infoLabel={label.toLowerCase()} />
      <div
        role="radiogroup"
        aria-label={label}
        className="mt-0.5 grid grid-cols-2 gap-x-3"
      >
        {options.map((o) => (
          <label
            key={o.value}
            className="flex min-h-[36px] cursor-pointer items-center gap-2 py-0.5 text-[15px] leading-tight"
          >
            <input
              type="radio"
              name={name}
              value={o.value}
              checked={value === o.value}
              onClick={() => {
                if (value === o.value) onReselect?.(o.value);
              }}
              onChange={() => onChange(o.value)}
              className="h-5 w-5 min-h-0 flex-none accent-[#2962ff]"
            />
            {o.label}
          </label>
        ))}
      </div>
    </div>
  );
}

// Core ctxMakeSetup glyph: crosshair/target, white like trash.
export function MakeSetupIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="7" fill="none" stroke="#ffffff" strokeWidth="2" />
      <path d="M12 2v4M12 18v4M2 12h4M18 12h4" stroke="#ffffff" strokeWidth="2" />
      <circle cx="12" cy="12" r="1.8" fill="#ffffff" />
    </svg>
  );
}

// White 4-square grid (Tony Dec 20 2026 screenshot, TV
// "Indicator templates" glyph) denoting Indicators; icon-only
// button (text removed Dec 20 2026), aria-label retained.
export function IndicatorsIcon() {
  return (
    <svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="4" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="13" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="4" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="13" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

// Two overlapping sheets: copy trend anchors from the
// selected-drawing menu (Tony Dec 25 2026).
export function CopyIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="9" y="9" width="11" height="11" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <path
        d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function TrashIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function OhlcReadout({
  candle,
  bull,
  bear,
  precision,
  fmtPrice,
  compact = false,
}: {
  candle: { open: number; high: number; low: number; close: number } | null;
  bull: string;
  bear: string;
  precision: number;
  fmtPrice: (price: number, precision: number) => string;
  compact?: boolean;
}) {
  // Mobile compact = core body.m #ohlc: 11px, one line, ellipsis.
  const cls = compact
    ? "flex h-[22px] items-center overflow-hidden whitespace-nowrap text-[11px] leading-none tabular-nums"
    : "mt-0.5 min-h-[18px] text-[13px] leading-tight tabular-nums";
  if (!candle) {
    return <div className={`${cls} opacity-60`}>O H L C</div>;
  }
  const ch = candle.close - candle.open;
  const pct = ((ch / candle.open) * 100).toFixed(2);
  const sign = ch >= 0 ? "+" : "";
  const col =
    candle.close >= candle.open ? bull : bear;
  const v = (x: string | number) => <span style={{ color: col }}>{x}</span>;
  return (
    <div className={cls}>
      <span className={compact ? "min-w-0 overflow-hidden text-ellipsis" : undefined}>
        O{v(fmtPrice(candle.open, precision))} H
        {v(fmtPrice(candle.high, precision))} L
        {v(fmtPrice(candle.low, precision))} C
        {v(fmtPrice(candle.close, precision))}{" "}
        {v(`${sign}${fmtPrice(ch, precision)} (${sign}${pct}%)`)}
      </span>
    </div>
  );
}
