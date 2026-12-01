export interface ConceptTag {
  name: string;
  heat: number;
}

export interface LimitUpStock {
  code: string;
  name: string;
  board: number;
  industry: string | null;
  change: number;
  concepts: ConceptTag[];
  assigned: string[];
  assigned_weak?: string[];
  assigned_ths?: string[];
  manual: string[];
  exclude: string[];
}

export interface LimitUpData {
  date: string;
  config_version: string;
  editable: boolean;
  editable_date: string;
  root_differs: boolean;
  stock_count: number;
  themes: string[];
  stocks: LimitUpStock[];
  propagation?: {
    create_snapshot?: boolean;
    snapshots?: string[];
  };
}

export interface WriteResult {
  theme?: string;
  parent?: string | null;
  previous_parent?: string | null;
  aliases?: string[];
  auto_aliases?: string[];
  warnings?: string[];
  created_snapshot?: string | null;
  updated_snapshots?: string[];
  root_updated?: boolean;
  recompute_dates?: string[];
  date?: string;
}

export interface ConfigCounts {
  themes: number;
  disabled?: number;
  manual: number;
  exclude: number;
}

export interface ConfigSnapshot {
  date: string;
  themes: number;
  manual: number;
  exclude: number;
  disabled?: number;
}

export interface ThemeConfigData {
  date: string;
  config_version: string;
  counts: ConfigCounts;
  root_counts: ConfigCounts;
  root_differs: boolean;
  editable: boolean;
  editable_date: string;
  aliases: Record<string, string[]>;
  enabled: Record<string, boolean>;
  parent_map: Record<string, string>;
  manual: Record<string, string[]>;
  exclude: Record<string, string[]>;
  snapshots: ConfigSnapshot[];
  latest_version?: string;
}

export interface AliasCandidatesResult {
  theme?: string;
  candidates?: string[];
  warnings?: string[];
}
