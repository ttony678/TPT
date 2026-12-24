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
}

export interface TptPanel {
  // Rows the chart paints; null until first loaded.
  setups: TptSetup[] | null;
  stale: boolean;
  fetching: boolean;
  refetch: () => void;
  // Manage pane pieces, null when there is no trading link.
  subtitle: ReactNode;
  setupsSection: ReactNode;
  chartDataCard: ReactNode;
}
