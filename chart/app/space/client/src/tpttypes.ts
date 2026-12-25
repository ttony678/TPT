// What App.tsx knows about the trading link. The Space's
// tptlink.tsx and the hosted chart's empty one both satisfy it.
import type { ReactNode } from "react";
import type { TptSetupRow } from "./manage";

export interface TptSetup extends TptSetupRow {
  venue: string;
  direction: string;
  timeframe: string | null;
  triggerText: string;
  entryPriceText: string | null;
  tpText: string | null;
  tpPct: number | null;
  slText: string | null;
  exitText: string | null;
  sizeText: string | null;
  leverageText: string | null;
  category: string | null;
  origin: string | null;
  expiresAt: string | null;
  note: string | null;
}

export interface TptPanelInput {
  symbol: string;
  viewReady: boolean;
  manageOpen: boolean;
  // Positions / P&L-qty toggles (App owns toggle state); the
  // Setups pane renders them at its top. Hosted ignores it:
  // no Setups pane there, so they never render.
  overlayToggles: ReactNode;
}

export interface TptPanel {
  // Rows the chart paints; null until first loaded.
  setups: TptSetup[] | null;
  stale: boolean;
  fetching: boolean;
  refetch: () => void;
  // Manage hub pieces (Option A, Tony Dec 25 2026), all null
  // when there is no trading link: the hub then omits the
  // Setups and Chart data rows entirely.
  // Hub row summary: live/watching counts + STALE badge.
  setupsSummary: ReactNode;
  // Setups sub-pane: freshness subtitle, overlay toggles,
  // this-ticker + all-setups rows, sync button.
  setupsPane: ReactNode;
  // Hub row summary for Chart data & sync (counts/unreachable).
  dataSummary: ReactNode;
  // Chart data & sync sub-pane (the former chart-data card).
  chartDataPane: ReactNode;
}
