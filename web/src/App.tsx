import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cloud,
  Compass,
  ExternalLink,
  FileText,
  Flame,
  History,
  Loader2,
  MonitorUp,
  Moon,
  Paperclip,
  PenTool,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Sun,
  ThumbsUp,
  Trash2,
  X,
} from 'lucide-react';
import { initTransport, type HostAdapter } from './transport';
import type { DashboardState, NeedItem, OpportunityCard } from './types';

const PRESET_TOPICS = ['反T', '选币', 'ETF', '实盘', '滑点', '资金费率', '因子', '仓位管理'];

const CATEGORY_OPTIONS = [
  { id: 1, short: 'A股 / 通用', label: 'A（A股 / 通用）' },
  { id: 2, short: 'B圈 / 合约现货', label: 'B（B圈 / 合约现货）' },
  { id: 3, short: '其他', label: '其他' },
];

const SOURCE_ROLE_OPTIONS = [
  { id: null, label: '全部来源', highlight: false },
  { id: 'xingbuxing', label: '👑 邢不行', highlight: true },
  { id: 'bigbro', label: '🔥 big bro', highlight: true },
  { id: 'moderator', label: '版主', highlight: false },
  { id: 'personal', label: '个人', highlight: false },
] as const;

const ROLE_PRIORITY: Record<string, number> = {
  xingbuxing: 4,
  bigbro: 3,
  moderator: 2,
  personal: 1,
};

type ConfirmModalState =
  | null
  | {
      kind: 'support';
      need: NeedItem;
      action: 'support' | 'unsupport';
    }
  | {
      kind: 'create';
      title: string;
      category: number;
      description: string;
    };

function verdictMeta(verdict?: string): { bg: string; color: string; label: string } {
  if (verdict === 'support_existing') {
    return { bg: 'var(--qc-warn-soft)', color: 'var(--qc-warn)', label: '有高度相近的，建议直接 +1' };
  }
  if (verdict === 'needs_review') {
    return { bg: 'var(--qc-accent-soft)', color: 'var(--qc-accent)', label: '有部分相关的，先核对下' };
  }
  return { bg: 'var(--qc-success-soft)', color: 'var(--qc-success)', label: '暂未发现重复' };
}

function scoreBadgeStyle(score: number): { bg: string; color: string; label: string } {
  if (score >= 70) {
    return { bg: 'var(--qc-success-soft)', color: 'var(--qc-success)', label: '很缺好帖' };
  }
  if (score >= 45) {
    return { bg: 'var(--qc-warn-soft)', color: 'var(--qc-warn)', label: '可以切入' };
  }
  return { bg: 'var(--qc-surface-muted)', color: 'var(--qc-text-muted)', label: '帖子较全' };
}

export default function App() {
  const [adapter, setAdapter] = useState<HostAdapter | null>(null);
  const [dashboard, setDashboard] = useState<DashboardState | null>(null);
  const [activeTab, setActiveTab] = useState<'radar' | 'opportunities' | 'advisor'>('radar');
  const [theme, setTheme] = useState<'light' | 'dark'>('light');
  const [busy, setBusy] = useState<string | null>(null);
  const [toast, setToast] = useState<{ type: 'ok' | 'err' | 'info'; text: string } | null>(null);

  // Tab 1: Radar filters & on-demand full-site cloud search
  const [searchText, setSearchText] = useState('');
  const [cloudSearch, setCloudSearch] = useState<{
    query: string;
    queriesUsed: string[];
    items: NeedItem[];
    hasMore: boolean;
    countLabel: string;
  } | null>(null);
  const [catFilter, setCatFilter] = useState<number | null>(null);
  const [roleFilter, setRoleFilter] = useState<string | null>(null);
  const [huluFilter, setHuluFilter] = useState<boolean | null>(null);
  const [resultFilter, setResultFilter] = useState<boolean | null>(null);
  const [onlyUnsupported, setOnlyUnsupported] = useState(false);
  const [sortBy, setSortBy] = useState<'support_desc' | 'vip_first' | 'newest'>('support_desc');
  const [expandedNeedId, setExpandedNeedId] = useState<string | null>(null);
  const [detailMap, setDetailMap] = useState<Record<string, string>>({});

  // Tab 2: Topic Gap Scanner
  const [topicInput, setTopicInput] = useState('选币');

  // Tab 3: Need Advisor
  const [ideaInput, setIdeaInput] = useState('');
  const [draftTitle, setDraftTitle] = useState('');
  const [draftCategory, setDraftCategory] = useState<number>(2);
  const [draftDescription, setDraftDescription] = useState('');
  const lastTriageIdRef = React.useRef<number | null>(null);

  // Write confirmation dialog & prompt copy fallback
  const [confirmModal, setConfirmModal] = useState<ConfirmModalState>(null);
  const [toolLoadingText, setToolLoadingText] = useState<string | null>(null);
  const [promptFallback, setPromptFallback] = useState<string | null>(null);
  const hydratedFullNeedsRef = React.useRef<boolean>(false);

  const showToast = useCallback((type: 'ok' | 'err' | 'info', text: string) => {
    setToast({ type, text });
    window.setTimeout(() => {
      setToast((prev) => (prev?.text === text ? null : prev));
    }, 4500);
  }, []);

  const syncFromDashboard = useCallback((data: DashboardState, switchTab = false) => {
    setDashboard(data);
    if (switchTab && data.activeTab) {
      setActiveTab(data.activeTab);
    }
    if (data.latestTriage && data.latestTriage.id !== lastTriageIdRef.current) {
      lastTriageIdRef.current = data.latestTriage.id;
      setDraftTitle(data.latestTriage.draft_title || '');
      if (data.latestTriage.draft_category && [1, 2, 3].includes(data.latestTriage.draft_category)) {
        setDraftCategory(data.latestTriage.draft_category);
      }
      setDraftDescription(data.latestTriage.draft_description || '');
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    initTransport({
      onDashboard: (data, fromToolResult) => {
        if (mounted) syncFromDashboard(data, Boolean(fromToolResult));
      },
      onTheme: (t) => {
        if (mounted) setTheme(t);
      },
      onToolLoading: (loading, label) => {
        if (mounted) setToolLoadingText(loading ? label || '正在同步最新数据...' : null);
      },
    })
      .then((a) => {
        if (mounted) setAdapter(a);
      })
      .catch((err) => {
        if (mounted) showToast('err', `初始化连接失败：${String(err)}`);
      });
    return () => {
      mounted = false;
    };
  }, [showToast, syncFromDashboard]);

  // Auto-hydrate full 90-item window when initial model snapshot was trimmed (<64KB for ZCode compatibility)
  useEffect(() => {
    if (!adapter || !dashboard?.windowMeta?.needsTruncated || hydratedFullNeedsRef.current) return;
    hydratedFullNeedsRef.current = true;
    adapter
      .callTool('app_get_dashboard', { active_tab: activeTab, auto_seed: false })
      .then((full) => {
        if (full.app === 'qc-needs-radar') {
          syncFromDashboard(full as unknown as DashboardState, false);
        }
      })
      .catch(() => {
        hydratedFullNeedsRef.current = false;
      });
  }, [adapter, dashboard, activeTab, syncFromDashboard]);

  const toggleThemeWeb = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    setTheme(next);
    document.documentElement.setAttribute('data-theme', next);
    try {
      window.localStorage.setItem('qc_needs_radar_theme', next);
    } catch {
      // Ignore storage errors
    }
  };

  const handleOpenWeb = async () => {
    if (!adapter) return;
    setBusy('open-web');
    try {
      const res = await adapter.openWebWorkbench();
      if (res.ok && res.url) {
        showToast('ok', res.browserOpened ? '已在浏览器打开同款网页版' : `网页版已启动：${res.url}`);
      } else {
        showToast('err', '启动网页版失败');
      }
    } finally {
      setBusy(null);
    }
  };

  const isShowingCloudResults = Boolean(cloudSearch && searchText.trim() === cloudSearch.query);

  const fieldCaps = dashboard?.windowMeta?.fieldCapabilities;

  const filteredNeeds = useMemo(() => {
    const list = isShowingCloudResults && cloudSearch ? cloudSearch.items : (dashboard?.needs || []);
    const q = searchText.trim().toLowerCase();
    return list
      .filter((item) => {
        if (catFilter !== null && item.category !== catFilter) return false;
        if (roleFilter !== null && (item.author_role || '') !== roleFilter) return false;
        if (huluFilter !== null && item.has_hulu !== huluFilter) return false;
        if (resultFilter !== null && item.has_result !== resultFilter) return false;
        if (onlyUnsupported && item.supported_by_me) return false;
        // When showing server-returned cloud results (which may include synonym matches like 比特币->大饼),
        // do not re-hide them by literal client-side substring check!
        if (isShowingCloudResults || !q) return true;
        return (
          item.title.toLowerCase().includes(q) ||
          (item.snippet || '').toLowerCase().includes(q) ||
          (item.description || '').toLowerCase().includes(q) ||
          item.id.includes(q.replace(/^#/, ''))
        );
      })
      .sort((a, b) => {
        if (sortBy === 'vip_first') {
          const pa = ROLE_PRIORITY[a.author_role || ''] || 0;
          const pb = ROLE_PRIORITY[b.author_role || ''] || 0;
          if (pb !== pa) return pb - pa;
        }
        if (sortBy === 'newest') return Number(b.id) - Number(a.id);
        if (isShowingCloudResults) return 0; // preserve cloud relevance + support ranking by default
        return b.support_count - a.support_count || Number(b.id) - Number(a.id);
      });
  }, [dashboard, cloudSearch, isShowingCloudResults, searchText, catFilter, onlyUnsupported, sortBy]);

  const handleCloudSearchNeeds = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? searchText).trim();
    if (!q || !adapter) return;
    setSearchText(q);
    setBusy('cloud-search');
    try {
      const res = await adapter.callTool('app_search_needs', { query: q, limit: 30 });
      if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
      if (res.ok && Array.isArray(res.items)) {
        const items = res.items as NeedItem[];
        const hasMore = Boolean(res.has_more);
        const countLabel = typeof res.count_label === 'string' ? res.count_label : (hasMore ? `${items.length}+` : String(items.length));
        const queriesUsed = Array.isArray(res.queries_used) ? (res.queries_used as string[]) : [q];
        setCloudSearch({ query: q, queriesUsed, items, hasMore, countLabel });
        showToast('ok', items.length > 0 ? `云端全站搜到 ${countLabel} 条需求` : `云端全站未搜到「${q}」相关需求`);
      } else {
        showToast('err', String(res.error || '云端搜索失败'));
      }
    } catch (e) {
      showToast('err', `云端搜索异常：${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleRefreshWindow = async (pages: number) => {
    if (!adapter) return;
    setBusy(`refresh-${pages}`);
    try {
      const res = await adapter.callTool('app_refresh_window', { pages });
      if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
      if (res.ok) {
        showToast('ok', `已刷新，当前共 ${res.sampled_count} 条需求`);
      } else {
        showToast('err', String(res.error || '刷新失败'));
      }
    } catch (e) {
      showToast('err', `刷新异常：${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleExpandNeed = async (need: NeedItem) => {
    if (expandedNeedId === need.id) {
      setExpandedNeedId(null);
      return;
    }
    setExpandedNeedId(need.id);
    if (need.description || detailMap[need.id] || !adapter) return;
    try {
      const res = await adapter.callTool('app_need_detail', { need_id: need.id });
      const fetched = res.need as NeedItem | undefined;
      if (res.ok && fetched?.description) {
        setDetailMap((prev) => ({ ...prev, [need.id]: fetched.description || '' }));
      }
    } catch {
      // Fall back silently to snippet
    }
  };

  const handleQuickTopicScan = async (topicOverride?: string) => {
    const topic = (topicOverride ?? topicInput).trim();
    if (!topic || !adapter) return;
    setTopicInput(topic);
    setActiveTab('opportunities');
    setBusy('topic-scan');
    try {
      const res = await adapter.callTool('app_quick_topic_scan', { topic });
      if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
      if (res.ok) {
        const matched = Array.isArray(res.matched_needs) ? res.matched_needs.length : 0;
        const countLabel = typeof res.needs_count_label === 'string' ? res.needs_count_label : String(matched);
        const resolvedTopic = typeof res.topic === 'string' && res.topic ? res.topic : topic;
        setTopicInput(resolvedTopic);
        if (matched === 0) {
          showToast('info', `云端没搜到带「${resolvedTopic}」的需求，换个词试试`);
        } else {
          showToast('ok', `「${resolvedTopic}」查好了：${countLabel} 条相关需求，缺口分 ${res.gap_score}`);
        }
      } else {
        showToast('err', String(res.error || '查询失败'));
      }
    } catch (e) {
      showToast('err', `扫描异常：${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleDeleteOpportunity = async (cardId: number) => {
    if (!adapter) return;
    try {
      const res = await adapter.callTool('app_delete_opportunity', { card_id: cardId });
      if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
      showToast('info', '已删掉这条记录');
    } catch (e) {
      showToast('err', `移除失败：${String(e)}`);
    }
  };

  const handleQuickTriage = async () => {
    const idea = ideaInput.trim();
    if (!idea || !adapter) return;
    setBusy('triage');
    try {
      const res = await adapter.callTool('app_quick_triage', { user_idea: idea });
      if (res.dashboard) {
        const d = res.dashboard as DashboardState;
        setDashboard(d);
        if (d.latestTriage) {
          setDraftTitle(d.latestTriage.draft_title || '');
          if (d.latestTriage.draft_category && [1, 2, 3].includes(d.latestTriage.draft_category)) {
            setDraftCategory(d.latestTriage.draft_category);
          }
          setDraftDescription(d.latestTriage.draft_description || '');
        }
      }
      if (res.ok) {
        const cnt = Number(res.candidates_count || 0);
        const noise = Number(res.filtered_noise_count || 0);
        showToast(
          'ok',
          cnt > 0
            ? `查重完成：找到 ${cnt} 条相关需求${noise > 0 ? `（已滤除 ${noise} 条泛词噪音）` : ''}`
            : `查重完成：未发现重复需求${noise > 0 ? `（已滤除 ${noise} 条泛词噪音）` : ''}`,
        );
      } else {
        showToast('err', String(res.error || '查重失败'));
      }
    } catch (e) {
      showToast('err', `查重异常：${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleLoadTriageHistory = async (sessionId: number) => {
    if (!adapter) return;
    setBusy(`load-triage-${sessionId}`);
    try {
      const res = await adapter.callTool('app_load_triage', { session_id: sessionId });
      if (res.dashboard) {
        const d = res.dashboard as DashboardState;
        syncFromDashboard(d, false);
        if (d.latestTriage?.user_idea) {
          setIdeaInput(d.latestTriage.user_idea);
        }
      }
    } catch (e) {
      showToast('err', `读取记录失败：${String(e)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleFillTemplate = () => {
    const seed = ideaInput.trim() || draftTitle.trim() || '（一句话说明遇到的具体痛点）';
    if (!draftTitle.trim() && ideaInput.trim()) {
      setDraftTitle(ideaInput.trim().slice(0, 40));
    }
    setDraftDescription(
      `背景：\n${seed}\n\n具体想法：\n1. 希望支持什么功能或改动\n2. 预期输入与展示效果\n\n使用场景：\n说明在什么策略、周期或实盘环节下会用到。`,
    );
  };

  const handleExecuteConfirmedWrite = async () => {
    if (!confirmModal || !adapter) return;
    setBusy('confirm-write');
    try {
      if (confirmModal.kind === 'support') {
        const res = await adapter.callTool('confirm_support_need', {
          need_id: confirmModal.need.id,
          action: confirmModal.action,
          confirmed: true,
          active_tab: activeTab,
        });
        if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
        if (res.ok) {
          const isSup = confirmModal.action === 'support';
          const returnedCount = (res.data as { support_count?: number } | undefined)?.support_count;
          setCloudSearch((prev) => {
            if (!prev) return null;
            return {
              ...prev,
              items: prev.items.map((it) =>
                it.id === confirmModal.need.id
                  ? {
                      ...it,
                      supported_by_me: isSup,
                      support_count:
                        typeof returnedCount === 'number'
                          ? returnedCount
                          : Math.max(0, it.support_count + (isSup ? 1 : -1)),
                    }
                  : it,
              ),
            };
          });
          showToast(
            'ok',
            isSup
              ? `已给 #${confirmModal.need.id} 点了 +1`
              : `已取消 #${confirmModal.need.id} 的 +1`,
          );
        } else {
          showToast('err', String(res.error || '操作失败'));
        }
      } else if (confirmModal.kind === 'create') {
        const res = await adapter.callTool('confirm_create_need', {
          title: confirmModal.title,
          category: confirmModal.category,
          description: confirmModal.description,
          confirmed: true,
        });
        if (res.dashboard) syncFromDashboard(res.dashboard as DashboardState, false);
        if (res.ok) {
          showToast('ok', String(res.notice || '已提交，等审核通过后就会公开显示'));
        } else {
          showToast('err', String(res.error || '提交失败'));
        }
      }
    } catch (e) {
      showToast('err', `执行异常：${String(e)}`);
    } finally {
      setBusy(null);
      setConfirmModal(null);
    }
  };

  const handleAskAI = async (promptText: string) => {
    if (!adapter) return;
    const res = await adapter.sendToChat(promptText);
    if (res.sent) {
      showToast('info', '已发到对话框，AI 处理完会自动更新到这里');
    } else if (res.copied) {
      showToast('info', '已复制指令，粘贴到你的对话框里发出去就行');
    } else if (res.fallbackText) {
      setPromptFallback(res.fallbackText);
    }
  };

  const handleAttachNeedContext = async (need: NeedItem) => {
    if (!adapter) return;
    const ok = await adapter.attachContext(
      `[需求广场 #${need.id}] ${need.title}\n板块：${need.category_label}｜支持数：${need.support_count} 个 +1\n链接：${need.url}\n摘要：${need.description || need.snippet || ''}`,
    );
    if (ok) showToast('ok', `已把需求 #${need.id} 附到下次对话，直接提问就行`);
  };

  const handleAttachOpportunityContext = async (card: OpportunityCard) => {
    if (!adapter) return;
    const ok = await adapter.attachContext(
      `[选题对照 · ${card.topic}] ${card.title}（缺口分 ${card.gap_score}）\n需求侧：${card.demand_summary}\n已有帖子：${card.supply_summary}\n参考思路：\n${card.suggested_outline.join('\n')}`,
    );
    if (ok) showToast('ok', `已把「${card.topic}」选题附到下次对话`);
  };

  const meta = dashboard?.windowMeta;
  const triage = dashboard?.latestTriage;
  const topNeed = useMemo(() => {
    const list = dashboard?.needs || [];
    if (list.length === 0) return null;
    return list.reduce((best, cur) => (cur.support_count > best.support_count ? cur : best), list[0]);
  }, [dashboard]);

  return (
    <div className="px-3.5 py-3.5 sm:px-5 sm:py-4 pb-6 max-w-5xl mx-auto text-[13px] leading-relaxed">
      {toolLoadingText && (
        <div
          className="rounded-xl border px-3 py-1.5 mb-2.5 flex items-center gap-2 text-[12px]"
          style={{ background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)' }}
        >
          <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
          <span>{toolLoadingText}</span>
        </div>
      )}
      {/* Header */}
      <header className="qc-card rounded-2xl px-4 py-3.5 mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0 flex-1">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0 border"
            style={{
              background: 'var(--qc-accent-soft)',
              borderColor: 'color-mix(in srgb, var(--qc-accent) 24%, transparent)',
              color: 'var(--qc-accent)',
            }}
          >
            <Compass className="w-4.5 h-4.5" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="font-semibold text-[15.5px] tracking-tight truncate">
                需求广场助手
              </h1>
              <span
                className="text-[10.5px] px-2 py-0.5 rounded-full font-semibold tracking-wide"
                style={{
                  background: adapter?.mode === 'web' ? 'var(--qc-warn-soft)' : 'var(--qc-accent-soft)',
                  color: adapter?.mode === 'web' ? 'var(--qc-warn)' : 'var(--qc-accent)',
                }}
              >
                {adapter?.mode === 'web' ? '网页版' : 'MCP'}
              </span>
            </div>
            <p className="text-[11.5px] truncate mt-0.5" style={{ color: 'var(--qc-text-subtle)' }}>
              逛热门需求 · 找没人写的好选题 · 提需求前先查重
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => handleRefreshWindow(1)}
            className="qc-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-[12px] font-medium cursor-pointer disabled:opacity-50"
            title="拉取前 30 条公开需求"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy === 'refresh-1' ? 'animate-spin' : ''}`} />
            刷新
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => handleRefreshWindow(3)}
            className="qc-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-[12px] font-medium cursor-pointer disabled:opacity-50"
            title="最多拉取 90 条公开需求"
          >
            {busy === 'refresh-3' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            拉 90 条
          </button>
          {adapter?.mode === 'mcp-app' && (
            <button
              type="button"
              disabled={busy !== null}
              onClick={handleOpenWeb}
              className="qc-btn-secondary inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-[12px] font-medium cursor-pointer disabled:opacity-50"
              title="在浏览器大屏打开同款网页版（共享同一份数据）"
            >
              <MonitorUp className="w-3.5 h-3.5" style={{ color: 'var(--qc-accent)' }} />
              <span className="hidden sm:inline">网页打开</span>
            </button>
          )}
          {adapter?.mode === 'web' && (
            <button
              type="button"
              aria-label="切换深浅色主题"
              onClick={toggleThemeWeb}
              className="qc-btn-secondary p-1.5 rounded-lg cursor-pointer"
              title="切换深浅色主题"
            >
              {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>
          )}
        </div>
      </header>

      {/* Warning banner if qc not found */}
      {dashboard && !dashboard.qcStatus.installed && (
        <div
          className="rounded-xl border px-3.5 py-2.5 mb-3 flex items-start gap-2.5"
          style={{ background: 'var(--qc-danger-soft)', borderColor: 'var(--qc-danger)', color: 'var(--qc-danger)' }}
        >
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <div className="text-[12px]">
            未检测到本机官方 `qc` 命令行工具（预期路径：`{dashboard.qcStatus.path}`）。请先前往
            <button
              type="button"
              onClick={() => adapter?.openLink('https://www.quantclass.cn/mcp')}
              className="underline font-medium mx-1 cursor-pointer"
            >
              quantclass.cn/mcp
            </button>
            安装并完成登录后刷新。
          </div>
        </div>
      )}

      {/* Toast */}
      {toast && (
        <div
          className="rounded-xl border px-3.5 py-2 mb-3 flex items-center justify-between gap-2 text-[12px]"
          style={{
            background:
              toast.type === 'ok'
                ? 'var(--qc-success-soft)'
                : toast.type === 'err'
                  ? 'var(--qc-danger-soft)'
                  : 'var(--qc-accent-soft)',
            borderColor:
              toast.type === 'ok'
                ? 'var(--qc-success)'
                : toast.type === 'err'
                  ? 'var(--qc-danger)'
                  : 'var(--qc-accent)',
            color:
              toast.type === 'ok'
                ? 'var(--qc-success)'
                : toast.type === 'err'
                  ? 'var(--qc-danger)'
                  : 'var(--qc-accent)',
          }}
        >
          <span>{toast.text}</span>
          <button type="button" onClick={() => setToast(null)} className="cursor-pointer opacity-75 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Compact Single-Line Status Strip (Scheme A) */}
      <div
        className="qc-card rounded-xl px-3.5 py-2 mb-3 flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 text-[12px]"
        style={{ color: 'var(--qc-text-muted)' }}
      >
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <button
            type="button"
            onClick={() => {
              setActiveTab('radar');
              setCatFilter(null);
            }}
            className="font-semibold tabular-nums cursor-pointer hover:underline"
            style={{ color: catFilter === null && activeTab === 'radar' ? 'var(--qc-accent)' : 'var(--qc-text)' }}
          >
            共 {meta?.sampledCount ?? 0} 条需求
          </button>
          <span className="opacity-30">·</span>
          {[
            { id: 1, label: 'A股', count: meta?.categoryCounts?.['1'] ?? 0 },
            { id: 2, label: 'B圈', count: meta?.categoryCounts?.['2'] ?? 0 },
            { id: 3, label: '其他', count: meta?.categoryCounts?.['3'] ?? 0 },
          ].map((c) => {
            const active = catFilter === c.id && activeTab === 'radar';
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => {
                  setActiveTab('radar');
                  setCatFilter(catFilter === c.id ? null : c.id);
                }}
                className="tabular-nums px-1.5 py-0.5 rounded-md cursor-pointer transition"
                style={{
                  background: active ? 'var(--qc-accent-soft)' : 'transparent',
                  color: active ? 'var(--qc-accent)' : 'var(--qc-text-muted)',
                  fontWeight: active ? 600 : 400,
                }}
              >
                {c.label} {c.count}
              </button>
            );
          })}
          {topNeed && (
            <>
              <span className="opacity-30">·</span>
              <span className="tabular-nums">
                最高 <strong style={{ color: 'var(--qc-text)' }}>{topNeed.support_count}</strong> 个 +1
              </span>
            </>
          )}
          <span className="opacity-30">·</span>
          <span className="tabular-nums">我点过 {meta?.supportedByMeCount ?? 0} 条</span>
        </div>

        <span className="text-[11px] tabular-nums shrink-0" style={{ color: 'var(--qc-text-subtle)' }}>
          {meta?.lastSyncedAt ? `更新于 ${meta.lastSyncedAt.slice(11, 16)}` : '尚未同步'}
        </span>
      </div>

      {/* Tabs */}
      <nav
        className="grid grid-cols-3 gap-1 p-1 rounded-xl border mb-3.5"
        style={{ background: 'var(--qc-surface-muted)', borderColor: 'var(--qc-border)' }}
      >
        {[
          { id: 'radar' as const, label: '热门需求', shortLabel: '热门', icon: Flame, badge: filteredNeeds.length },
          { id: 'opportunities' as const, label: '找选题', shortLabel: '找选题', icon: Compass, badge: dashboard?.opportunities?.length ?? 0 },
          { id: 'advisor' as const, label: '提需求', shortLabel: '提需求', icon: PenTool, badge: triage?.similar_needs?.length ?? 0 },
        ].map((tab) => {
          const active = activeTab === tab.id;
          const Icon = tab.icon;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className="min-w-0 flex items-center justify-center gap-1 py-2 px-1.5 sm:px-2.5 rounded-lg text-[11.5px] sm:text-[12.5px] font-medium transition cursor-pointer"
              style={
                active
                  ? { background: 'var(--qc-surface)', color: 'var(--qc-accent)', boxShadow: '0 1px 2px rgba(0,0,0,0.06)' }
                  : { color: 'var(--qc-text-muted)' }
              }
            >
              <Icon className="w-3.5 h-3.5 shrink-0 hidden sm:inline-block" />
              <span className="truncate sm:hidden">{tab.shortLabel}</span>
              <span className="truncate hidden sm:inline">{tab.label}</span>
              <span
                className="text-[10.5px] px-1.5 rounded-full tabular-nums shrink-0"
                style={{ background: active ? 'var(--qc-accent-soft)' : 'transparent' }}
              >
                {tab.badge}
              </span>
            </button>
          );
        })}
      </nav>

      {/* Loading skeleton */}
      {!dashboard ? (
        <div
          className="rounded-xl border p-8 flex flex-col items-center justify-center gap-2"
          style={{ background: 'var(--qc-surface)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }}
        >
          <Loader2 className="w-5 h-5 animate-spin" />
          <span>正在读取需求广场...</span>
        </div>
      ) : null}

      {/* TAB 1: Popular Needs */}
      {dashboard && activeTab === 'radar' && (
        <section className="space-y-3">
          <div className="qc-card rounded-xl p-3 space-y-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1.5 flex-1 min-w-[220px]">
                <div className="relative flex-1 min-w-0">
                  <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 opacity-45" />
                  <input
                    type="text"
                    value={searchText}
                    onChange={(e) => {
                      const val = e.target.value;
                      setSearchText(val);
                      if (!val.trim() || (cloudSearch && val.trim() !== cloudSearch.query)) {
                        setCloudSearch(null);
                      }
                    }}
                    onKeyDown={(e) => e.key === 'Enter' && handleCloudSearchNeeds()}
                    placeholder="筛当前列表，按回车搜全站（标题/内容/#编号）..."
                    className="qc-input w-full pl-8 pr-7 py-1.5 rounded-lg text-[12.5px]"
                  />
                  {searchText && (
                    <button
                      type="button"
                      aria-label="清空搜索"
                      onClick={() => {
                        setSearchText('');
                        setCloudSearch(null);
                      }}
                      className="absolute right-2 top-1/2 -translate-y-1/2 opacity-50 hover:opacity-100 cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                <button
                  type="button"
                  disabled={busy === 'cloud-search' || !searchText.trim()}
                  onClick={() => handleCloudSearchNeeds()}
                  className="qc-btn-secondary inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-[12px] font-medium shrink-0 cursor-pointer disabled:opacity-45"
                  title="调用官方 qc 去云端搜索全站公开需求"
                >
                  {busy === 'cloud-search' ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" style={{ color: 'var(--qc-accent)' }} />
                  ) : (
                    <Cloud className="w-3.5 h-3.5" style={{ color: 'var(--qc-accent)' }} />
                  )}
                  <span>搜全站</span>
                </button>
              </div>

              <div className="flex items-center gap-1 flex-wrap">
                {[
                  { val: null, label: '全部' },
                  { val: 1, label: 'A股' },
                  { val: 2, label: 'B圈' },
                  { val: 3, label: '其他' },
                ].map((opt) => (
                  <button
                    key={String(opt.val)}
                    type="button"
                    onClick={() => setCatFilter(opt.val)}
                    className="px-2.5 py-1 rounded-lg text-[11.5px] border cursor-pointer transition"
                    style={
                      catFilter === opt.val
                        ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                        : { background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                    }
                  >
                    {opt.label}
                  </button>
                ))}
              </div>

              <button
                type="button"
                onClick={() => setOnlyUnsupported((v) => !v)}
                className="px-2.5 py-1 rounded-lg text-[11.5px] border cursor-pointer transition"
                style={
                  onlyUnsupported
                    ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                    : { background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                }
              >
                只看未 +1
              </button>

              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as 'support_desc' | 'vip_first' | 'newest')}
                className="qc-input px-2.5 py-1 rounded-lg text-[12px]"
              >
                <option value="support_desc">按 +1 最多</option>
                {fieldCaps?.authorRole && <option value="vip_first">邢不行 / big bro 优先</option>}
                <option value="newest">按最新</option>
              </select>
            </div>

            {/* Row 2: Needs Plaza Core Filters (来源: 邢不行 / big bro / 版主 / 个人 + 奖励 + 成果) */}
            <div
              className="pt-2 border-t flex flex-wrap items-center justify-between gap-2 text-[11px]"
              style={{ borderColor: 'var(--qc-border)' }}
            >
              <div className="flex items-center gap-1.5 flex-wrap">
                {SOURCE_ROLE_OPTIONS.map((opt) => {
                  const enabled = opt.id === null || Boolean(fieldCaps?.authorRole);
                  const active = roleFilter === opt.id;
                  return (
                    <button
                      key={String(opt.id)}
                      type="button"
                      onClick={() => {
                        if (!enabled) {
                          showToast('info', '当前官方 qc 0.3.0 暂未返回「来源（邢不行 / big bro）」字段；严守规范不抓网页，待 qc 开放字段后自动点亮！');
                          return;
                        }
                        setRoleFilter(opt.id);
                      }}
                      title={enabled ? `按来源筛选：${opt.label}` : '待官方 qc CLI 开放来源字段后自动点亮'}
                      className={`px-2 py-0.5 rounded-md border transition cursor-pointer ${enabled ? '' : 'border-dashed opacity-75'}`}
                      style={
                        active
                          ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                          : opt.highlight
                          ? { background: 'var(--qc-warn-soft)', borderColor: 'var(--qc-border)', color: 'var(--qc-warn)', fontWeight: 600 }
                          : { background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                      }
                    >
                      {opt.label}
                    </button>
                  );
                })}

                <span className="opacity-30 px-0.5">|</span>

                {[
                  { key: 'hulu', label: '已获葫芦', active: huluFilter === true, cap: Boolean(fieldCaps?.hulu), toggle: () => setHuluFilter(huluFilter === true ? null : true) },
                  { key: 'no-res', label: '暂无成果', active: resultFilter === false, cap: Boolean(fieldCaps?.result), toggle: () => setResultFilter(resultFilter === false ? null : false) },
                  { key: 'has-res', label: '已有成果', active: resultFilter === true, cap: Boolean(fieldCaps?.result), toggle: () => setResultFilter(resultFilter === true ? null : true) },
                ].map((chip) => (
                  <button
                    key={chip.key}
                    type="button"
                    onClick={() => {
                      if (!chip.cap) {
                        showToast('info', `当前官方 qc 0.3.0 暂未返回「${chip.label}」状态；待 qc 升级透传该字段后自动点亮！`);
                        return;
                      }
                      chip.toggle();
                    }}
                    title={chip.cap ? `筛选：${chip.label}` : '待官方 qc CLI 开放葫芦/成果字段后自动点亮'}
                    className={`px-2 py-0.5 rounded-md border transition cursor-pointer ${chip.cap ? '' : 'border-dashed opacity-70'}`}
                    style={
                      chip.active
                        ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                        : { background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                    }
                  >
                    {chip.label}
                  </button>
                ))}
              </div>

              {!fieldCaps?.authorRole && !fieldCaps?.hulu && !fieldCaps?.result && (
                <span className="text-[10.5px] shrink-0" style={{ color: 'var(--qc-text-subtle)' }}>
                  待 qc CLI 开放来源/成果字段后自动点亮
                </span>
              )}
            </div>
          </div>

          {/* Scope indicator banner when searching locally vs showing full-site cloud results */}
          {isShowingCloudResults && cloudSearch && (
            <div
              className="rounded-xl border px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[12px]"
              style={{ background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)' }}
            >
              <span className="inline-flex items-center gap-1.5 flex-wrap">
                <Cloud className="w-3.5 h-3.5 shrink-0" />
                <span>
                  云端全站搜索「<strong>{cloudSearch.query}</strong>」：共命中 <strong>{cloudSearch.countLabel}</strong> 条公开需求
                  {cloudSearch.queriesUsed.length > 1 ? `（含同义词：${cloudSearch.queriesUsed.join(' / ')}）` : ''}
                  {cloudSearch.hasMore ? '，当前展示前 30 条' : ''}
                </span>
              </span>
              <button
                type="button"
                onClick={() => {
                  setCloudSearch(null);
                  setSearchText('');
                }}
                className="font-semibold underline cursor-pointer shrink-0"
              >
                返回热门列表 ({meta?.sampledCount ?? 0})
              </button>
            </div>
          )}

          {!isShowingCloudResults && searchText.trim() && filteredNeeds.length > 0 && (
            <div
              className="rounded-xl border px-3.5 py-1.5 flex flex-wrap items-center justify-between gap-2 text-[11.5px]"
              style={{ background: 'var(--qc-surface)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }}
            >
              <span>
                当前仅在本地已拉取的 <strong>{meta?.sampledCount ?? 0}</strong> 条热门窗口中筛出 {filteredNeeds.length} 条
              </span>
              <button
                type="button"
                disabled={busy === 'cloud-search'}
                onClick={() => handleCloudSearchNeeds()}
                className="font-semibold hover:underline cursor-pointer inline-flex items-center gap-1"
                style={{ color: 'var(--qc-accent)' }}
              >
                <Cloud className="w-3.5 h-3.5" />
                去云端搜全站「{searchText.trim()}」→
              </button>
            </div>
          )}

          <div className="space-y-2.5">
            {filteredNeeds.length === 0 ? (
              <div
                className="qc-card rounded-xl p-7 text-center space-y-2.5"
                style={{ color: 'var(--qc-text-muted)' }}
              >
                {searchText.trim() && !isShowingCloudResults ? (
                  <>
                    <div>
                      当前已拉取的 <strong>{meta?.sampledCount ?? 0}</strong> 条热门需求里没有「<strong>{searchText.trim()}</strong>」
                      <span className="block text-[11.5px] mt-0.5" style={{ color: 'var(--qc-text-subtle)' }}>
                        票数较低或较早发布的需求不在首页热门窗口内，可以去云端搜全站。
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={busy === 'cloud-search'}
                      onClick={() => handleCloudSearchNeeds()}
                      className="qc-btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-[12.5px] font-medium cursor-pointer disabled:opacity-50"
                    >
                      {busy === 'cloud-search' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Cloud className="w-3.5 h-3.5" />}
                      去云端搜全站「{searchText.trim()}」
                    </button>
                  </>
                ) : isShowingCloudResults && cloudSearch ? (
                  <>
                    <div>云端全站暂未搜到带「<strong>{cloudSearch.query}</strong>」的公开需求（或被当前板块筛选隐藏）。</div>
                    <div className="flex items-center justify-center gap-2 flex-wrap">
                      {catFilter !== null || onlyUnsupported ? (
                        <button
                          type="button"
                          onClick={() => {
                            setCatFilter(null);
                            setOnlyUnsupported(false);
                          }}
                          className="qc-btn-secondary px-3 py-1.5 rounded-lg text-[12px] font-medium cursor-pointer"
                        >
                          清除板块/未支持筛选
                        </button>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => {
                          setIdeaInput(cloudSearch.query);
                          setActiveTab('advisor');
                        }}
                        className="qc-btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-[12px] font-medium cursor-pointer"
                      >
                        <PenTool className="w-3.5 h-3.5" />
                        去「提需求」页写一条 →
                      </button>
                    </div>
                  </>
                ) : (
                  <div>当前筛选条件下没有匹配的需求，可切换板块或点右上角刷新。</div>
                )}
              </div>
            ) : (
              filteredNeeds.map((need, idx) => {
                const expanded = expandedNeedId === need.id;
                const fullDesc = detailMap[need.id] || need.description || need.snippet;
                const showTopRank = sortBy === 'support_desc' && !searchText && catFilter === null && !onlyUnsupported && idx < 3;
                return (
                  <article
                    key={need.id}
                    className="qc-card qc-card-interactive rounded-xl p-3.5"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 flex-wrap mb-1">
                          {showTopRank && (
                            <span
                              className="text-[10px] font-bold px-1.5 py-0.5 rounded tracking-wider tabular-nums"
                              style={{ background: 'var(--qc-warn-soft)', color: 'var(--qc-warn)' }}
                            >
                              TOP {idx + 1}
                            </span>
                          )}
                          <span className="font-mono text-[11px] px-1.5 py-0.5 rounded" style={{ background: 'var(--qc-surface-muted)', color: 'var(--qc-text-muted)' }}>
                            #{need.id}
                          </span>
                          <span className="text-[11px] px-2 py-0.5 rounded-full font-medium" style={{ background: 'var(--qc-accent-soft)', color: 'var(--qc-accent)' }}>
                            {need.category_label}
                          </span>
                          {need.author_role === 'xingbuxing' && (
                            <span className="text-[11px] px-2 py-0.5 rounded-full font-semibold" style={{ background: 'var(--qc-warn-soft)', color: 'var(--qc-warn)' }}>
                              👑 邢不行
                            </span>
                          )}
                          {need.author_role === 'bigbro' && (
                            <span className="text-[11px] px-2 py-0.5 rounded-full font-semibold" style={{ background: 'var(--qc-warn-soft)', color: 'var(--qc-warn)' }}>
                              🔥 big bro
                            </span>
                          )}
                          {need.author_role === 'moderator' && (
                            <span className="text-[11px] px-2 py-0.5 rounded-full font-medium" style={{ background: 'var(--qc-surface-muted)', color: 'var(--qc-text)' }}>
                              版主
                            </span>
                          )}
                          {need.has_hulu === true && (
                            <span className="text-[10.5px] px-1.5 py-0.5 rounded font-medium" style={{ background: 'var(--qc-warn-soft)', color: 'var(--qc-warn)' }}>
                              已获葫芦
                            </span>
                          )}
                          {need.has_result === false && (
                            <span className="text-[10.5px] px-1.5 py-0.5 rounded border font-medium" style={{ borderColor: 'var(--qc-success)', color: 'var(--qc-success)' }}>
                              暂无成果
                            </span>
                          )}
                          {need.has_result === true && (
                            <span className="text-[10.5px] px-1.5 py-0.5 rounded" style={{ background: 'var(--qc-surface-muted)', color: 'var(--qc-text-subtle)' }}>
                              已有成果
                            </span>
                          )}
                          {need.supported_by_me && (
                            <span className="text-[11px] px-2 py-0.5 rounded-full inline-flex items-center gap-1 font-medium" style={{ background: 'var(--qc-success-soft)', color: 'var(--qc-success)' }}>
                              <CheckCircle2 className="w-3 h-3" /> 已支持
                            </span>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleExpandNeed(need)}
                          className="text-left font-semibold text-[14px] leading-snug hover:underline cursor-pointer block"
                        >
                          {need.title}
                        </button>
                      </div>

                      <div className="shrink-0 flex flex-col items-end gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            setConfirmModal({
                              kind: 'support',
                              need,
                              action: need.supported_by_me ? 'unsupport' : 'support',
                            })
                          }
                          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-[12px] font-semibold tabular-nums cursor-pointer transition"
                          style={
                            need.supported_by_me
                              ? { background: 'var(--qc-success-soft)', borderColor: 'var(--qc-success)', color: 'var(--qc-success)' }
                              : { background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text)' }
                          }
                          title={need.supported_by_me ? '点击可取消 +1' : '给这条需求点 +1'}
                        >
                          <ThumbsUp className="w-3.5 h-3.5" />
                          <span>{need.support_count}</span>
                        </button>
                      </div>
                    </div>

                    <p
                      className={`mt-2 text-[12.5px] whitespace-pre-wrap leading-relaxed ${expanded ? '' : 'line-clamp-2'}`}
                      style={{ color: 'var(--qc-text-muted)' }}
                    >
                      {fullDesc || '（暂无摘要，点击标题拉取完整正文）'}
                    </p>

                    <div className="mt-2.5 pt-2 border-t flex flex-wrap items-center justify-between gap-2 text-[11.5px]" style={{ borderColor: 'var(--qc-border)' }}>
                      <div className="flex items-center gap-3 flex-wrap">
                        <button
                          type="button"
                          onClick={() => handleExpandNeed(need)}
                          className="cursor-pointer font-medium hover:underline"
                          style={{ color: 'var(--qc-accent)' }}
                        >
                          {expanded ? '收起' : '看全文'}
                        </button>
                        <button
                          type="button"
                          onClick={() => handleQuickTopicScan(need.title)}
                          className="cursor-pointer hover:underline inline-flex items-center gap-1"
                          style={{ color: 'var(--qc-text-muted)' }}
                        >
                          <Compass className="w-3 h-3" /> 查相关精华帖
                        </button>
                        {adapter?.canUpdateContext && (
                          <button
                            type="button"
                            onClick={() => handleAttachNeedContext(need)}
                            className="cursor-pointer hover:underline inline-flex items-center gap-1"
                            style={{ color: 'var(--qc-text-muted)' }}
                          >
                            <Paperclip className="w-3 h-3" /> 附给对话
                          </button>
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() => adapter?.openLink(need.url)}
                        className="inline-flex items-center gap-1 cursor-pointer hover:underline"
                        style={{ color: 'var(--qc-text-subtle)' }}
                      >
                        原网页 <ExternalLink className="w-3 h-3" />
                      </button>
                    </div>
                  </article>
                );
              })
            )}
          </div>
        </section>
      )}

      {/* TAB 2: Topic Gap Scanner */}
      {dashboard && activeTab === 'opportunities' && (
        <section className="space-y-3.5">
          <div className="qc-card rounded-xl p-3.5 space-y-2.5">
            <div className="text-[12.5px] font-medium">
              输入一个方向词，对照需求广场的 +1 票数与论坛标题精华帖，看看哪块问的人多、写得少：
            </div>
            <div className="flex gap-2 flex-wrap">
              <input
                type="text"
                value={topicInput}
                onChange={(e) => setTopicInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleQuickTopicScan()}
                placeholder="比如：反T、选币、ETF、滑点、资金费率、实盘..."
                className="qc-input flex-1 min-w-[180px] px-3 py-1.5 rounded-lg text-[13px]"
              />
              <button
                type="button"
                disabled={busy === 'topic-scan' || !topicInput.trim()}
                onClick={() => handleQuickTopicScan()}
                className="qc-btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-[12.5px] font-medium cursor-pointer disabled:opacity-50"
              >
                {busy === 'topic-scan' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Compass className="w-3.5 h-3.5" />}
                查一下
              </button>
              <button
                type="button"
                disabled={!topicInput.trim()}
                onClick={() =>
                  handleAskAI(
                    `帮我用 qc-needs-radar 的 scan_topic_gap_raw(topic="${topicInput.trim()}") 看看「${topicInput.trim()}」这个方向有哪些高票需求还没好帖子解决，整理 2~3 个靠谱的发帖或小工具思路，调 save_opportunity_report 存进看板。`,
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-[12.5px] font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition"
                style={{ borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', background: 'var(--qc-accent-soft)' }}
              >
                <Sparkles className="w-3.5 h-3.5" />
                让 AI 帮理思路
              </button>
            </div>
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-[11px]" style={{ color: 'var(--qc-text-subtle)' }}>常用词：</span>
              {PRESET_TOPICS.map((t) => {
                const isCurr = topicInput.trim() === t;
                return (
                  <button
                    key={t}
                    type="button"
                    disabled={busy !== null}
                    onClick={() => handleQuickTopicScan(t)}
                    className="text-[11.5px] px-2.5 py-0.5 rounded-full border cursor-pointer transition"
                    style={
                      isCurr
                        ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                        : { background: 'var(--qc-surface-muted)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                    }
                  >
                    {t}
                  </button>
                );
              })}
            </div>
          </div>

          {(dashboard.opportunities || []).length === 0 ? (
            <div
              className="qc-card rounded-xl p-8 text-center space-y-2"
              style={{ color: 'var(--qc-text-muted)' }}
            >
              <Compass className="w-6 h-6 mx-auto opacity-50" />
              <div>还没有选题记录，点上面的常用词（比如「反T」「滑点」）查一下看看。</div>
            </div>
          ) : (
            <div className="space-y-3">
              {dashboard.opportunities.map((card: OpportunityCard) => {
                const badge = scoreBadgeStyle(card.gap_score);
                const siblingMetrics = dashboard.opportunities.find(
                  (o) => o.topic === card.topic && typeof o.metrics?.demand_heat === 'number',
                )?.metrics;
                const heat = card.metrics?.demand_heat ?? siblingMetrics?.demand_heat;
                const scarcity = card.metrics?.supply_scarcity ?? siblingMetrics?.supply_scarcity;
                return (
                  <article
                    key={card.id}
                    className="qc-card qc-card-interactive rounded-xl p-4 space-y-3"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap mb-1">
                          <span className="text-[11px] px-2 py-0.5 rounded-full font-semibold" style={{ background: 'var(--qc-accent-soft)', color: 'var(--qc-accent)' }}>
                            {card.topic}
                          </span>
                          <span className="text-[11px] px-2 py-0.5 rounded-full font-medium" style={{ background: badge.bg, color: badge.color }}>
                            {badge.label}
                          </span>
                          <span className="text-[10.5px] px-1.5 py-0.5 rounded border" style={{ borderColor: 'var(--qc-border)', color: 'var(--qc-text-subtle)' }}>
                            {card.origin === 'ai' ? 'AI 整理' : '快速对照'}
                          </span>
                        </div>
                        <h3 className="font-semibold text-[14.5px] leading-snug">{card.title}</h3>
                      </div>
                      <div className="flex items-start gap-2 shrink-0">
                        <div
                          className="px-2.5 py-1.5 rounded-xl text-right border"
                          style={{ background: badge.bg, borderColor: 'color-mix(in srgb, currentColor 20%, transparent)', color: badge.color }}
                        >
                          <div className="text-[19px] font-bold tabular-nums leading-none">
                            {card.gap_score}
                          </div>
                          <div className="text-[10px] mt-0.5 opacity-85">缺口分</div>
                        </div>
                        {adapter?.canUpdateContext && (
                          <button
                            type="button"
                            onClick={() => handleAttachOpportunityContext(card)}
                            className="p-1.5 rounded-lg opacity-65 hover:opacity-100 cursor-pointer"
                            title="附到下次对话"
                            aria-label="附到下次对话"
                          >
                            <Paperclip className="w-3.5 h-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => handleDeleteOpportunity(card.id)}
                          className="p-1.5 rounded-lg opacity-55 hover:opacity-100 cursor-pointer"
                          title="删除这条记录"
                          aria-label="删除这条记录"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {typeof heat === 'number' && typeof scarcity === 'number' && (() => {
                      const effMetrics = card.metrics?.demand_heat !== undefined ? card.metrics : siblingMetrics;
                      return (
                        <div className="grid grid-cols-2 gap-3 px-3 py-2 rounded-lg border text-[11.5px]" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}>
                          <div className="space-y-1">
                            <div className="flex justify-between items-center gap-1 tabular-nums">
                              <span style={{ color: 'var(--qc-text-subtle)' }}>
                                需求热度{effMetrics?.needs_count_label ? `（${effMetrics.needs_count_label} 条）` : ''}
                              </span>
                              <span className="font-semibold" style={{ color: 'var(--qc-accent)' }}>{heat}</span>
                            </div>
                            <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'var(--qc-surface-muted)' }}>
                              <div className="h-full rounded-full" style={{ width: `${Math.min(100, Math.max(4, heat))}%`, background: 'var(--qc-accent)' }} />
                            </div>
                          </div>
                          <div className="space-y-1">
                            <div className="flex justify-between items-center gap-1 tabular-nums">
                              <span style={{ color: 'var(--qc-text-subtle)' }}>
                                精华稀缺度{effMetrics?.essence_count_label ? `（精华 ${effMetrics.essence_count_label} 篇）` : ''}
                              </span>
                              <span className="font-semibold" style={{ color: 'var(--qc-success)' }}>{scarcity}</span>
                            </div>
                            <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'var(--qc-surface-muted)' }}>
                              <div className="h-full rounded-full" style={{ width: `${Math.min(100, Math.max(4, scarcity))}%`, background: 'var(--qc-success)' }} />
                            </div>
                          </div>
                        </div>
                      );
                    })()}

                    <div className="grid sm:grid-cols-2 gap-2.5 text-[12px]">
                      <div className="rounded-lg p-2.5 border" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}>
                        <div className="font-semibold mb-1" style={{ color: 'var(--qc-accent)' }}>大家在问什么</div>
                        <p style={{ color: 'var(--qc-text-muted)' }}>{card.demand_summary}</p>
                      </div>
                      <div className="rounded-lg p-2.5 border" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}>
                        <div className="font-semibold mb-1" style={{ color: 'var(--qc-warn)' }}>论坛已有帖子</div>
                        <p style={{ color: 'var(--qc-text-muted)' }}>{card.supply_summary}</p>
                      </div>
                    </div>

                    {card.related_needs.length > 0 && (
                      <div>
                        <div className="text-[11.5px] font-semibold mb-1" style={{ color: 'var(--qc-text-subtle)' }}>相关需求</div>
                        <div className="flex flex-wrap gap-1.5">
                          {card.related_needs.map((n) => (
                            <button
                              key={n.id}
                              type="button"
                              onClick={() => n.url && adapter?.openLink(n.url)}
                              className="text-[11.5px] px-2 py-1 rounded-lg border inline-flex items-center gap-1 cursor-pointer hover:underline"
                              style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}
                            >
                              <span>#{n.id} {n.title.slice(0, 26)}</span>
                              {n.support_count !== undefined && (
                                <strong className="tabular-nums" style={{ color: 'var(--qc-accent)' }}>+{n.support_count}</strong>
                              )}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {card.related_threads.length > 0 && (
                      <div>
                        <div className="text-[11.5px] font-semibold mb-1" style={{ color: 'var(--qc-text-subtle)' }}>论坛已有高籽帖</div>
                        <ul className="space-y-1 text-[12px]">
                          {card.related_threads.slice(0, 4).map((t) => (
                            <li key={t.id} className="flex items-center justify-between gap-2">
                              <button
                                type="button"
                                onClick={() => adapter?.openLink(t.url)}
                                className="text-left truncate hover:underline cursor-pointer"
                              >
                                {t.is_essence ? '【精华】' : ''}{t.title}
                              </button>
                              <span className="shrink-0 tabular-nums text-[11px]" style={{ color: 'var(--qc-text-subtle)' }}>
                                {t.vote_count ?? 0} 籽
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {card.suggested_outline.length > 0 && (
                      <div className="rounded-lg p-2.5 border text-[12px]" style={{ background: 'var(--qc-surface-muted)', borderColor: 'var(--qc-border)' }}>
                        <div className="font-semibold mb-1">参考写作思路</div>
                        <ul className="space-y-0.5" style={{ color: 'var(--qc-text-muted)' }}>
                          {card.suggested_outline.map((line, i) => (
                            <li key={i}>{line}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* TAB 3: Need Advisor & Safe Submit */}
      {dashboard && activeTab === 'advisor' && (
        <section className="space-y-3.5">
          {/* Quick idea input + clickable history */}
          <div className="qc-card rounded-xl p-3.5 space-y-2.5">
            <div className="text-[12.5px] font-medium">
              发新需求前先查重，有一样的直接 +1 集中票数，没有再写新帖：
            </div>
            <div className="flex gap-2 flex-wrap">
              <input
                type="text"
                value={ideaInput}
                onChange={(e) => setIdeaInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleQuickTriage()}
                placeholder="写下你的具体想法，比如：低流动性合约挂单拆单减少滑点..."
                className="qc-input flex-1 min-w-[200px] px-3 py-1.5 rounded-lg text-[13px]"
              />
              <button
                type="button"
                disabled={busy === 'triage' || !ideaInput.trim()}
                onClick={handleQuickTriage}
                className="qc-btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-[12.5px] font-medium cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
              >
                {busy === 'triage' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                先查重
              </button>
              <button
                type="button"
                disabled={!ideaInput.trim()}
                onClick={() =>
                  handleAskAI(
                    `我想在需求广场提一个想法：「${ideaInput.trim()}」。帮我用 qc-needs-radar 先查一下有没有重复的，对比下区别，再调 present_need_advisor 整理好草稿放进面板（先别提交）。`,
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-[12.5px] font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed transition"
                style={{ borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', background: 'var(--qc-accent-soft)' }}
              >
                <Sparkles className="w-3.5 h-3.5" />
                让 AI 帮改写
              </button>
            </div>

            {(dashboard.triageHistory || []).length > 0 && (
              <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                <span className="text-[11px] inline-flex items-center gap-1" style={{ color: 'var(--qc-text-subtle)' }}>
                  <History className="w-3 h-3" /> 最近查过：
                </span>
                {dashboard.triageHistory.slice(0, 5).map((h) => {
                  const isCurrent = triage?.id === h.id;
                  return (
                    <button
                      key={h.id}
                      type="button"
                      disabled={busy !== null}
                      onClick={() => handleLoadTriageHistory(h.id)}
                      className="text-[11px] px-2 py-0.5 rounded-full border max-w-[190px] truncate cursor-pointer transition"
                      style={
                        isCurrent
                          ? { background: 'var(--qc-accent-soft)', borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', fontWeight: 600 }
                          : { background: 'var(--qc-surface-muted)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }
                      }
                      title={h.user_idea}
                    >
                      {h.user_idea}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div className="grid md:grid-cols-2 gap-3.5">
            {/* Left: Similar Candidates */}
            <div className="qc-card rounded-xl p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <h3 className="font-semibold text-[13.5px]">相似需求对照</h3>
                {triage && (() => {
                  const vm = verdictMeta(triage.verdict);
                  return (
                    <span
                      className="text-[11px] px-2 py-0.5 rounded-full font-medium"
                      style={{ background: vm.bg, color: vm.color }}
                    >
                      {vm.label}
                    </span>
                  );
                })()}
              </div>

              {triage?.comparison_notes && (
                <p className="text-[12px] rounded-lg p-2.5 border leading-relaxed" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text-muted)' }}>
                  {triage.comparison_notes}
                </p>
              )}

              {!triage || triage.similar_needs.length === 0 ? (
                <div className="text-[12px] py-8 text-center space-y-1" style={{ color: 'var(--qc-text-subtle)' }}>
                  <div>{triage ? '没有找到明显重合的既有需求。' : '在上方输入想法点「先查重」，自动比对同义词与历史需求。'}</div>
                  {triage && <div className="text-[11px]">可以直接在右侧补充背景和使用场景后提交。</div>}
                </div>
              ) : (
                <div className="space-y-2.5">
                  {triage.similar_needs.map((cand) => {
                    const isHigh = cand.match_level === 'high' || (cand.similarity_pct ?? 0) >= 58;
                    return (
                      <div
                        key={cand.id}
                        className="rounded-xl border p-3 space-y-2 transition"
                        style={{
                          background: 'var(--qc-bg)',
                          borderColor: isHigh ? 'color-mix(in srgb, var(--qc-warn) 45%, var(--qc-border))' : 'var(--qc-border)',
                        }}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 flex-wrap mb-1">
                              <span className="font-mono text-[10.5px] px-1.5 py-0.5 rounded" style={{ background: 'var(--qc-surface-muted)', color: 'var(--qc-text-muted)' }}>
                                #{cand.id}
                              </span>
                              {typeof cand.similarity_pct === 'number' && (
                                <span
                                  className="text-[10.5px] px-2 py-0.5 rounded-full font-semibold tabular-nums"
                                  style={
                                    isHigh
                                      ? { background: 'var(--qc-warn-soft)', color: 'var(--qc-warn)' }
                                      : { background: 'var(--qc-accent-soft)', color: 'var(--qc-accent)' }
                                  }
                                >
                                  重合度 {cand.similarity_pct}%
                                </span>
                              )}
                              {cand.category_label && (
                                <span className="text-[10.5px]" style={{ color: 'var(--qc-text-subtle)' }}>
                                  {cand.category_label}
                                </span>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={() => adapter?.openLink(cand.url)}
                              className="text-left font-semibold text-[13px] leading-snug hover:underline cursor-pointer block"
                            >
                              {cand.title}
                            </button>
                          </div>
                          <span className="shrink-0 text-[12px] font-bold tabular-nums px-2 py-0.5 rounded-md" style={{ background: 'var(--qc-surface)', color: 'var(--qc-accent)' }}>
                            +{cand.support_count}
                          </span>
                        </div>

                        {cand.matched_terms && cand.matched_terms.length > 0 && (
                          <div className="flex items-center gap-1 flex-wrap">
                            <span className="text-[11px]" style={{ color: 'var(--qc-text-subtle)' }}>共同词：</span>
                            {cand.matched_terms.map((term, i) => (
                              <span
                                key={i}
                                className="text-[10.5px] px-1.5 py-0.5 rounded font-medium"
                                style={{ background: 'var(--qc-surface)', border: '1px solid var(--qc-border)', color: 'var(--qc-text)' }}
                              >
                                {term}
                              </span>
                            ))}
                          </div>
                        )}

                        {cand.difference_note && (
                          <div className="text-[11.5px]" style={{ color: 'var(--qc-warn)' }}>
                            差异点：{cand.difference_note}
                          </div>
                        )}

                        <p className="text-[11.5px] line-clamp-3 leading-relaxed" style={{ color: 'var(--qc-text-muted)' }}>
                          {cand.evidence_excerpt || cand.snippet}
                        </p>

                        <div className="pt-1 flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => adapter?.openLink(cand.url)}
                            className="text-[11px] inline-flex items-center gap-1 hover:underline cursor-pointer"
                            style={{ color: 'var(--qc-text-subtle)' }}
                          >
                            查看原帖 <ExternalLink className="w-3 h-3" />
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setConfirmModal({
                                kind: 'support',
                                need: cand,
                                action: cand.supported_by_me ? 'unsupport' : 'support',
                              })
                            }
                            className="inline-flex items-center gap-1 text-[11.5px] px-2.5 py-1 rounded-lg border font-semibold cursor-pointer transition"
                            style={
                              cand.supported_by_me
                                ? { borderColor: 'var(--qc-success)', color: 'var(--qc-success)', background: 'var(--qc-success-soft)' }
                                : { borderColor: 'var(--qc-accent)', color: 'var(--qc-accent)', background: 'var(--qc-accent-soft)' }
                            }
                          >
                            <ThumbsUp className="w-3 h-3" />
                            {cand.supported_by_me ? '已 +1（可取消）' : '就是这个，+1'}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Right: Draft Editor & Confirmed Submit */}
            <div className="qc-card rounded-xl p-3.5 space-y-3">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <h3 className="font-semibold text-[13.5px]">新需求草稿</h3>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={handleFillTemplate}
                    className="text-[11px] inline-flex items-center gap-1 px-2 py-0.5 rounded border cursor-pointer hover:opacity-85"
                    style={{ borderColor: 'var(--qc-border)', background: 'var(--qc-bg)', color: 'var(--qc-text-muted)' }}
                  >
                    <FileText className="w-3 h-3" /> 填入模板
                  </button>
                  <span className="text-[11px] inline-flex items-center gap-1" style={{ color: 'var(--qc-text-subtle)' }}>
                    <ShieldCheck className="w-3.5 h-3.5" /> 提交前二次确认
                  </span>
                </div>
              </div>

              <div className="space-y-1">
                <label className="text-[11.5px] font-medium block" style={{ color: 'var(--qc-text-muted)' }}>标题</label>
                <input
                  type="text"
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  placeholder="一句话写清楚想解决什么问题"
                  className="qc-input w-full px-2.5 py-1.5 rounded-lg text-[12.5px]"
                />
              </div>

              <div className="space-y-1">
                <label className="text-[11.5px] font-medium block" style={{ color: 'var(--qc-text-muted)' }}>
                  所属板块（官方已核实分类）
                </label>
                <div className="grid grid-cols-3 gap-1.5">
                  {CATEGORY_OPTIONS.map((c) => {
                    const active = draftCategory === c.id;
                    return (
                      <button
                        key={c.id}
                        type="button"
                        onClick={() => setDraftCategory(c.id)}
                        className="px-2 py-1.5 rounded-lg border text-[11.5px] text-center cursor-pointer transition truncate"
                        style={
                          active
                            ? { borderColor: 'var(--qc-accent)', background: 'var(--qc-accent-soft)', color: 'var(--qc-accent)', fontWeight: 600 }
                            : { borderColor: 'var(--qc-border)', background: 'var(--qc-bg)', color: 'var(--qc-text-muted)' }
                        }
                      >
                        {c.short}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-1">
                <label className="text-[11.5px] font-medium block" style={{ color: 'var(--qc-text-muted)' }}>详细说明</label>
                <textarea
                  rows={7}
                  value={draftDescription}
                  onChange={(e) => setDraftDescription(e.target.value)}
                  placeholder="写清背景、具体想法和使用场景，更容易通过审核并获得坛友 +1"
                  className="qc-input w-full px-2.5 py-2 rounded-lg text-[12.5px] resize-y leading-relaxed"
                />
              </div>

              <button
                type="button"
                disabled={!draftTitle.trim() || !draftDescription.trim() || busy !== null}
                onClick={() =>
                  setConfirmModal({
                    kind: 'create',
                    title: draftTitle.trim(),
                    category: draftCategory,
                    description: draftDescription.trim(),
                  })
                }
                className="qc-btn-primary w-full inline-flex items-center justify-center gap-1.5 py-2 px-3 rounded-lg text-[12.5px] font-semibold cursor-pointer disabled:opacity-50"
              >
                <Send className="w-3.5 h-3.5" />
                预览并提交新需求
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Explicit Confirmation Modal for ALL Write Actions */}
      {confirmModal && (
        <div role="dialog" aria-modal="true" className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
          <div
            className="w-full max-w-md rounded-2xl border p-4 space-y-3 shadow-2xl"
            style={{ background: 'var(--qc-surface)', borderColor: 'var(--qc-border)' }}
          >
            <div className="flex items-center justify-between">
              <h3 className="font-semibold text-[14.5px] flex items-center gap-1.5">
                <ShieldCheck className="w-4.5 h-4.5" style={{ color: 'var(--qc-accent)' }} />
                {confirmModal.kind === 'support'
                  ? confirmModal.action === 'support'
                    ? '确认 +1'
                    : '取消 +1'
                  : '确认提交需求'}
              </h3>
              <button type="button" aria-label="关闭弹窗" onClick={() => setConfirmModal(null)} className="cursor-pointer opacity-70 hover:opacity-100">
                <X className="w-4 h-4" />
              </button>
            </div>

            {confirmModal.kind === 'support' ? (
              <div className="space-y-2 text-[12.5px]">
                <p style={{ color: 'var(--qc-text-muted)' }}>
                  确定通过 <code className="px-1 py-0.5 rounded font-mono text-[11.5px]" style={{ background: 'var(--qc-surface-muted)' }}>qc</code> 对这条需求
                  <strong>{confirmModal.action === 'support' ? '点 +1' : '取消 +1'}</strong>？
                </p>
                <div className="rounded-lg border p-2.5" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}>
                  <div className="font-semibold">#{confirmModal.need.id} {confirmModal.need.title}</div>
                  <div className="text-[11.5px] mt-1" style={{ color: 'var(--qc-text-subtle)' }}>
                    当前 {confirmModal.need.support_count} 个 +1（需求广场是 +1 支持，不是给帖子投籽）
                  </div>
                </div>
              </div>
            ) : (
              <div className="space-y-2 text-[12.5px]">
                <div className="rounded-lg border p-2.5 space-y-1.5" style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)' }}>
                  <div><strong>标题：</strong>{confirmModal.title}</div>
                  <div>
                    <strong>板块：</strong>
                    {CATEGORY_OPTIONS.find((c) => c.id === confirmModal.category)?.label}
                  </div>
                  <div>
                    <strong>内容：</strong>
                    <pre className="whitespace-pre-wrap font-sans mt-1 text-[12px] max-h-40 overflow-auto" style={{ color: 'var(--qc-text-muted)' }}>
                      {confirmModal.description}
                    </pre>
                  </div>
                </div>
                <p className="text-[11.5px]" style={{ color: 'var(--qc-warn)' }}>
                  提交后会先进入审核，审核通过后才会公开显示。
                </p>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setConfirmModal(null)}
                className="px-3 py-1.5 rounded-lg border text-[12.5px] cursor-pointer"
                style={{ borderColor: 'var(--qc-border)', background: 'var(--qc-bg)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={busy === 'confirm-write'}
                onClick={handleExecuteConfirmedWrite}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-[12.5px] font-semibold text-white cursor-pointer disabled:opacity-50"
                style={{ background: 'var(--qc-accent)' }}
              >
                {busy === 'confirm-write' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                确认
              </button>
            </div>
          </div>
        </div>
      )}
      {/* Prompt Copy Fallback Modal (for sandboxed global view without conversation) */}
      {promptFallback && (
        <div role="dialog" aria-modal="true" className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
          <div
            className="w-full max-w-md rounded-2xl border p-4 space-y-2.5 shadow-2xl"
            style={{ background: 'var(--qc-surface)', borderColor: 'var(--qc-border)' }}
          >
            <div className="flex items-center justify-between">
              <h3 className="font-semibold text-[14px]">复制指令到对话框</h3>
              <button type="button" aria-label="关闭弹窗" onClick={() => setPromptFallback(null)} className="cursor-pointer opacity-70">
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-[12px]" style={{ color: 'var(--qc-text-muted)' }}>
              当前视图没有绑定聊天会话，复制下面这段发给任意对话窗口即可：
            </p>
            <textarea
              readOnly
              rows={5}
              value={promptFallback}
              onFocus={(e) => e.currentTarget.select()}
              className="w-full p-2.5 rounded-lg border text-[12px] font-mono outline-none"
              style={{ background: 'var(--qc-bg)', borderColor: 'var(--qc-border)', color: 'var(--qc-text)' }}
            />
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setPromptFallback(null)}
                className="px-3.5 py-1.5 rounded-lg text-[12.5px] font-medium text-white cursor-pointer"
                style={{ background: 'var(--qc-accent)' }}
              >
                知道了
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
