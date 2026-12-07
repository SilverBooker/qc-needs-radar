export interface CategoryOption {
  id: string;
  code: string;
  label: string;
}

export interface NeedItem {
  id: string;
  title: string;
  snippet: string;
  description?: string;
  category: number | null;
  category_label: string;
  support_count: number;
  supported_by_me: boolean;
  url: string;
  source?: string;
  in_window?: boolean;
  author_role?: 'xingbuxing' | 'bigbro' | 'moderator' | 'personal' | string;
  author_role_label?: string;
  author_name?: string;
  has_hulu?: boolean | null;
  has_result?: boolean | null;
  published_week?: string;
  updated_at?: string;
  similarity?: number;
  similarity_pct?: number;
  match_level?: 'high' | 'medium' | string;
  matched_terms?: string[];
  evidence_excerpt?: string;
  similarity_note?: string;
  difference_note?: string;
  matched_queries?: string[];
}

export interface ThreadRef {
  id: string;
  title: string;
  url: string;
  category_name?: string;
  author_name?: string;
  is_essence?: boolean;
  vote_count?: number;
  hulu_count?: number;
  post_count?: number;
  snippet?: string;
}

export interface OpportunityCard {
  id: number;
  topic: string;
  title: string;
  gap_score: number;
  demand_summary: string;
  supply_summary: string;
  related_needs: Array<{
    id: string;
    title: string;
    support_count?: number;
    category_label?: string;
    url?: string;
  }>;
  related_threads: ThreadRef[];
  suggested_outline: string[];
  metrics?: {
    demand_heat?: number;
    supply_scarcity?: number;
    needs_count?: number;
    needs_has_more?: boolean;
    needs_count_label?: string;
    essence_count?: number;
    essence_has_more?: boolean;
    essence_count_label?: string;
    total_supports?: number;
  };
  origin: 'auto' | 'ai' | string;
  created_at: string;
}

export interface TriageSession {
  id: number;
  user_idea: string;
  verdict: 'support_existing' | 'create_new' | 'needs_review' | string;
  comparison_notes: string;
  similar_needs: NeedItem[];
  draft_title: string;
  draft_category: number | null;
  draft_category_label?: string;
  draft_description: string;
  created_at: string;
}

export interface DashboardState {
  app: 'qc-needs-radar';
  activeTab: 'radar' | 'opportunities' | 'advisor';
  qcStatus: {
    installed: boolean;
    path: string;
    warning?: string | null;
  };
  windowMeta: {
    sampledCount: number;
    totalCachedCount?: number;
    filteredCount: number;
    needsTruncated?: boolean;
    windowPages: number;
    hasMore: boolean;
    lastSyncedAt?: string | null;
    supportedByMeCount: number;
    categoryCounts: Record<string, number>;
    roleCounts?: Record<string, number>;
    fieldCapabilities?: {
      authorRole: boolean;
      hulu: boolean;
      result: boolean;
      week: boolean;
    };
    scopeNote: string;
  };
  categories: CategoryOption[];
  needs: NeedItem[];
  opportunities: OpportunityCard[];
  latestTriage: TriageSession | null;
  triageHistory: Array<{
    id: number;
    user_idea: string;
    verdict: string;
    draft_title: string;
    created_at: string;
  }>;
}
